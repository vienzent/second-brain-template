#!/usr/bin/env python3
"""Check deterministic structural and provenance invariants of the wiki."""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any

from brainlib import (
    BrainError,
    MANAGED_KINDS,
    PAGE_AUTHORITIES,
    PAGE_TYPES,
    SHA256,
    authority_for,
    load_manifest,
    load_registry,
    normalized_reviewed,
    sha256_file,
    source_root,
    split_frontmatter,
)
from ingestion_state import load_state, reconcile_state


ROOT = Path(__file__).resolve().parents[1]
WIKI = ROOT / "wiki"
LINK = re.compile(r"!?\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")
RAW_LINK = re.compile(r"!?\[[^\]]*\]\((\.\./raw/[^)]+)\)")
SENSITIVE_NAME = re.compile(
    r"(?:creds?|credentials?|passwords?|passwds?|secrets?|tokens?|private[-_ ]key)", re.I
)
SECRET_PATTERNS = {
    "private key": re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "AWS access key": re.compile(rb"\bAKIA[0-9A-Z]{16}\b"),
    "GitHub token": re.compile(rb"\bgh[pousr]_[A-Za-z0-9]{36,255}\b"),
    "Slack token": re.compile(rb"\bxox(?:a|b|p|r|s)-[A-Za-z0-9-]{20,}\b"),
}


def tracked_files() -> list[str]:
    if not (ROOT / ".git").exists():
        return []
    result = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"],
        check=True,
        stdout=subprocess.PIPE,
    )
    return [value.decode("utf-8") for value in result.stdout.split(b"\0") if value]


def resolve_link(source: Path, target: str) -> Path:
    name = target.strip()
    candidate = Path(name)
    if candidate.suffix != ".md":
        candidate = candidate.with_suffix(".md")
    if "/" in name:
        return (WIKI / candidate).resolve()
    return (source.parent / candidate).resolve()


def validate_citation(
    page: Path,
    citation: Any,
    registry: dict[str, dict[str, Any]],
    manifests: dict[str, dict[str, Any]],
    problems: list[str],
) -> str | None:
    label = page.relative_to(ROOT)
    if not isinstance(citation, dict):
        problems.append(f"source citation must be a mapping in {label}")
        return None
    source_id = citation.get("id")
    source_path = citation.get("path")
    if not isinstance(source_id, str) or not isinstance(source_path, str):
        problems.append(f"incomplete source citation in {label}")
        return None
    candidate = PurePosixPath(source_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        problems.append(f"unsafe source citation in {label}: {source_id}:{source_path}")
        return None
    source = registry.get(source_id)
    if source is None:
        problems.append(f"unknown source id in {label}: {source_id}")
        return None

    authority = authority_for(source, source_path)
    if source["kind"] in MANAGED_KINDS:
        manifest = manifests.get(source_id)
        if manifest is None:
            return authority
        if source_path.endswith("/"):
            tree_key = source_path.rstrip("/")
            expected = manifest.get("trees", {}).get(tree_key)
            if not expected or citation.get("tree") != expected:
                problems.append(f"stale source tree in {label}: {source_id}:{source_path}")
        else:
            expected = manifest.get("files", {}).get(source_path)
            if not expected:
                problems.append(
                    f"source path is absent from snapshot in {label}: {source_id}:{source_path}"
                )
            elif citation.get("sha256") != expected:
                problems.append(f"stale source checksum in {label}: {source_id}:{source_path}")
        revision = citation.get("revision") or citation.get("commit")
        if revision is not None and not isinstance(revision, str):
            problems.append(f"invalid source revision in {label}: {source_id}:{source_path}")
    else:
        local_root = source_root(ROOT, source)
        cited = (local_root / source_path).resolve()
        if cited != local_root and local_root not in cited.parents:
            problems.append(f"unsafe local citation in {label}: {source_path}")
        elif SENSITIVE_NAME.search(cited.name):
            problems.append(f"sensitive local citation in {label}: {source_path}")
        elif not cited.is_file():
            problems.append(f"missing local citation in {label}: {source_id}:{source_path}")
        elif not isinstance(citation.get("sha256"), str) or not SHA256.fullmatch(
            citation["sha256"]
        ):
            problems.append(f"local citation requires sha256 in {label}: {source_id}:{source_path}")
        elif sha256_file(cited) != citation["sha256"]:
            problems.append(f"stale local checksum in {label}: {source_id}:{source_path}")
    return authority


def validate_page(
    page: Path,
    indexed_targets: set[Path],
    registry: dict[str, dict[str, Any]],
    manifests: dict[str, dict[str, Any]],
    problems: list[str],
) -> None:
    label = page.relative_to(ROOT)
    try:
        text = page.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(f"cannot read {label}: {exc}")
        return
    for target in LINK.findall(text):
        resolved = resolve_link(page, target)
        if WIKI.resolve() not in resolved.parents or not resolved.is_file():
            problems.append(f"broken wikilink in {label}: [[{target}]]")
    for relative in RAW_LINK.findall(text):
        target = (page.parent / relative).resolve()
        raw = (ROOT / "raw").resolve()
        if target != raw and raw not in target.parents:
            problems.append(f"unsafe raw link in {label}: {relative}")
        elif not target.exists():
            problems.append(f"broken raw link in {label}: {relative}")
    if page.name in {"index.md", "log.md"}:
        return
    if page.resolve() not in indexed_targets:
        problems.append(f"orphan wiki page: {label}")
    try:
        fields, body = split_frontmatter(text)
    except BrainError as exc:
        problems.append(f"{label}: {exc}")
        return
    if fields is None:
        problems.append(f"missing frontmatter: {label}")
        return
    for field in ("title", "type", "authority", "sources", "reviewed"):
        if field not in fields:
            problems.append(f"missing {field} in {label}")
    if not isinstance(fields.get("title"), str) or not fields.get("title", "").strip():
        problems.append(f"invalid title in {label}")
    if fields.get("type") not in PAGE_TYPES:
        problems.append(f"invalid type in {label}: {fields.get('type')!r}")
    page_authority = fields.get("authority")
    if page_authority not in PAGE_AUTHORITIES:
        problems.append(f"invalid authority in {label}: {page_authority!r}")
    if normalized_reviewed(fields.get("reviewed")) is None:
        problems.append(f"invalid reviewed date in {label}: {fields.get('reviewed')!r}")
    citations = fields.get("sources")
    if not isinstance(citations, list) or not citations:
        problems.append(f"no source citations in {label}")
        return
    cited_authorities = [
        authority
        for citation in citations
        if (
            authority := validate_citation(page, citation, registry, manifests, problems)
        )
    ]
    if page_authority == "normative" and any(
        authority != "normative" for authority in cited_authorities
    ):
        problems.append(f"normative page cites a non-normative source in {label}")
    if page_authority == "mixed":
        if "normative" not in cited_authorities or not any(
            authority != "normative" for authority in cited_authorities
        ):
            problems.append(f"mixed page lacks both authority classes: {label}")
        for heading in ("## Normative baseline", "## Informative evidence"):
            if heading not in body:
                problems.append(f"mixed page lacks {heading!r}: {label}")


def main() -> int:
    problems: list[str] = []
    required = [
        ROOT / "AGENTS.md",
        ROOT / "CLAUDE.md",
        ROOT / "sources.json",
        ROOT / "state" / "ingestion.json",
        WIKI / "index.md",
        WIKI / "log.md",
    ]
    for path in required:
        if not path.is_file():
            problems.append(f"missing required file: {path.relative_to(ROOT)}")
    try:
        _, registry = load_registry(ROOT)
    except BrainError as exc:
        problems.append(str(exc))
        registry = {}
    manifests: dict[str, dict[str, Any]] = {}
    for source_id, source in registry.items():
        if source["kind"] not in MANAGED_KINDS:
            continue
        try:
            manifests[source_id] = load_manifest(ROOT, source)
        except BrainError as exc:
            problems.append(str(exc))

    pages = sorted(WIKI.rglob("*.md")) if WIKI.is_dir() else []
    index_text = (
        (WIKI / "index.md").read_text(encoding="utf-8")
        if (WIKI / "index.md").is_file()
        else ""
    )
    indexed_targets = {
        resolve_link(WIKI / "index.md", target) for target in LINK.findall(index_text)
    }
    for page in pages:
        validate_page(page, indexed_targets, registry, manifests, problems)

    tracked = tracked_files()
    candidates = set(tracked)
    if WIKI.is_dir():
        candidates.update(
            path.relative_to(ROOT).as_posix() for path in WIKI.rglob("*") if path.is_file()
        )
    for source in registry.values():
        if source.get("privacy") != "committed" or source["kind"] not in MANAGED_KINDS:
            continue
        managed_root = source_root(ROOT, source)
        if managed_root.is_dir():
            candidates.update(
                path.relative_to(ROOT).as_posix()
                for path in managed_root.rglob("*")
                if path.is_file()
            )
    for name in sorted(candidates):
        path = ROOT / name
        for source in registry.values():
            if source.get("privacy") != "local-only":
                continue
            local_root = source_root(ROOT, source)
            if path.resolve() == local_root or local_root in path.resolve().parents:
                problems.append(f"local-only source is tracked: {name}")
        if name in tracked and (
            name.startswith(".obsidian/")
            or name.endswith("/.DS_Store")
            or name == ".DS_Store"
        ):
            problems.append(f"personal workspace state is tracked: {name}")
        if SENSITIVE_NAME.search(Path(name).name):
            problems.append(f"credential-like filename is tracked: {name}")
        if (name.startswith("raw/") or name.startswith("wiki/")) and path.is_file():
            data = path.read_bytes()
            for secret_name, pattern in SECRET_PATTERNS.items():
                if pattern.search(data):
                    problems.append(f"possible {secret_name} in tracked content: {name}")

    try:
        if (ROOT / "state" / "ingestion.json").is_file():
            if load_state(ROOT) != reconcile_state(ROOT, write=False):
                problems.append("ingestion state is stale; run scripts/ingestion_state.py reconcile")
    except BrainError as exc:
        problems.append(str(exc))

    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        print(f"wiki lint failed with {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print(f"wiki lint passed ({len(pages)} Markdown pages)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

