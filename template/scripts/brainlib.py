#!/usr/bin/env python3
"""Shared registry, manifest, and wiki helpers for the second brain."""

from __future__ import annotations

from datetime import date
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
from typing import Any

import yaml


MANIFEST_NAME = ".source-manifest.json"
MANAGED_KINDS = {"git", "directory", "url"}
SOURCE_KINDS = MANAGED_KINDS | {"local"}
AUTHORITIES = {"normative", "informative", "anecdotal"}
STABILITIES = {"stable", "evolving", "ephemeral", "historical"}
PAGE_AUTHORITIES = {"normative", "informative", "mixed"}
PAGE_TYPES = {"concept", "decision", "project", "runbook", "lesson"}
SOURCE_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
SHA256 = re.compile(r"[0-9a-f]{64}")


class BrainError(RuntimeError):
    """A deterministic second-brain validation failure."""


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def atomic_json(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def _safe_below(root: Path, value: str, label: str) -> Path:
    candidate = (root / value).resolve()
    if candidate == root or root not in candidate.parents:
        raise BrainError(f"{label} must be a non-root path inside the repository: {value!r}")
    return candidate


def load_registry(root: Path) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    path = root / "sources.json"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BrainError(f"cannot read {path}: {exc}") from exc
    if document.get("version") != 2 or not isinstance(document.get("sources"), list):
        raise BrainError("sources.json must contain version 2 and a sources array")

    by_id: dict[str, dict[str, Any]] = {}
    locations: dict[Path, str] = {}
    for source in document["sources"]:
        if not isinstance(source, dict):
            raise BrainError("each source must be an object")
        source_id = source.get("id")
        kind = source.get("kind")
        if not isinstance(source_id, str) or not SOURCE_ID.fullmatch(source_id):
            raise BrainError(f"invalid source id: {source_id!r}")
        if source_id in by_id:
            raise BrainError(f"duplicate source id: {source_id}")
        if kind not in SOURCE_KINDS:
            raise BrainError(f"{source_id}: kind must be one of {sorted(SOURCE_KINDS)}")
        default_authority = source.get("default_authority")
        if default_authority not in AUTHORITIES:
            raise BrainError(
                f"{source_id}: default_authority must be one of {sorted(AUTHORITIES)}"
            )
        default_stability = source.get("default_stability", "evolving")
        if default_stability not in STABILITIES:
            raise BrainError(
                f"{source_id}: default_stability must be one of {sorted(STABILITIES)}"
            )
        privacy = source.get("privacy", "committed")
        if privacy not in {"committed", "local-only"}:
            raise BrainError(f"{source_id}: privacy must be committed or local-only")

        rules = source.get("authority_rules", [])
        if not isinstance(rules, list):
            raise BrainError(f"{source_id}: authority_rules must be an array")
        for rule in rules:
            if (
                not isinstance(rule, dict)
                or not isinstance(rule.get("prefix"), str)
                or rule.get("authority") not in AUTHORITIES
            ):
                raise BrainError(f"{source_id}: invalid authority rule: {rule!r}")
            prefix = PurePosixPath(rule["prefix"])
            if prefix.is_absolute() or ".." in prefix.parts:
                raise BrainError(f"{source_id}: unsafe authority prefix {rule['prefix']!r}")
        stability_rules = source.get("stability_rules", [])
        if not isinstance(stability_rules, list):
            raise BrainError(f"{source_id}: stability_rules must be an array")
        for rule in stability_rules:
            if (
                not isinstance(rule, dict)
                or not isinstance(rule.get("prefix"), str)
                or rule.get("stability") not in STABILITIES
            ):
                raise BrainError(f"{source_id}: invalid stability rule: {rule!r}")
            prefix = PurePosixPath(rule["prefix"])
            if prefix.is_absolute() or ".." in prefix.parts:
                raise BrainError(f"{source_id}: unsafe stability prefix {rule['prefix']!r}")
        for field in ("include", "exclude"):
            patterns = source.get(field, [])
            if not isinstance(patterns, list) or not all(
                isinstance(pattern, str) and pattern for pattern in patterns
            ):
                raise BrainError(f"{source_id}: {field} must be a string array")

        if kind in MANAGED_KINDS:
            destination = source.get("destination")
            if not isinstance(destination, str) or not destination.startswith("raw/"):
                raise BrainError(f"{source_id}: destination must be below raw/")
            destination_path = _safe_below(root, destination, f"{source_id} destination")
            if destination_path in locations:
                raise BrainError(
                    f"duplicate source destination {destination!r}: "
                    f"{locations[destination_path]} and {source_id}"
                )
            locations[destination_path] = source_id
            if kind in {"git", "directory"}:
                tracked = source.get("tracked_paths")
                if (
                    not isinstance(source.get("root_env"), str)
                    or not source["root_env"]
                    or not isinstance(tracked, list)
                    or not tracked
                    or not all(isinstance(item, str) and item for item in tracked)
                ):
                    raise BrainError(
                        f"{source_id}: {kind} sources require root_env and tracked_paths"
                    )
                for item in tracked:
                    candidate = PurePosixPath(item)
                    if candidate.is_absolute() or ".." in candidate.parts:
                        raise BrainError(f"{source_id}: unsafe tracked path {item!r}")
            if kind == "url" and not isinstance(source.get("url"), str):
                raise BrainError(f"{source_id}: url sources require url")
        else:
            local_path = source.get("path")
            if not isinstance(local_path, str) or not local_path.startswith("raw/"):
                raise BrainError(f"{source_id}: local path must be below raw/")
            local_root = _safe_below(root, local_path, f"{source_id} path")
            if local_root in locations:
                raise BrainError(
                    f"duplicate source destination {local_path!r}: "
                    f"{locations[local_root]} and {source_id}"
                )
            locations[local_root] = source_id

        by_id[source_id] = source
    return document, by_id


def source_root(root: Path, source: dict[str, Any]) -> Path:
    relative = source.get("destination") if source["kind"] in MANAGED_KINDS else source.get("path")
    return _safe_below(root, str(relative), f"{source['id']} source root")


def manifest_path(root: Path, source: dict[str, Any]) -> Path:
    return source_root(root, source) / MANIFEST_NAME


def load_manifest(root: Path, source: dict[str, Any]) -> dict[str, Any]:
    path = manifest_path(root, source)
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BrainError(f"cannot read source manifest {path}: {exc}") from exc
    if manifest.get("schema") != 2 or manifest.get("source") != source["id"]:
        raise BrainError(f"invalid source manifest: {path}")
    return manifest


def authority_for(source: dict[str, Any], source_path: str) -> str:
    """Return the authority from the longest matching configured prefix."""
    matches = [
        rule
        for rule in source.get("authority_rules", [])
        if source_path.startswith(rule["prefix"])
    ]
    if not matches:
        return str(source["default_authority"])
    return str(max(matches, key=lambda item: len(item["prefix"]))["authority"])


def stability_for(source: dict[str, Any], source_path: str) -> str:
    matches = [
        rule
        for rule in source.get("stability_rules", [])
        if source_path.startswith(rule["prefix"])
    ]
    if not matches:
        return str(source.get("default_stability", "evolving"))
    return str(max(matches, key=lambda item: len(item["prefix"]))["stability"])


def split_frontmatter(text: str) -> tuple[dict[str, Any] | None, str]:
    if not text.startswith("---\n"):
        return None, text
    marker = text.find("\n---\n", 4)
    if marker < 0:
        return None, text
    encoded = text[4:marker]
    try:
        value = yaml.safe_load(encoded)
    except yaml.YAMLError as exc:
        raise BrainError(f"invalid YAML frontmatter: {exc}") from exc
    if not isinstance(value, dict):
        raise BrainError("frontmatter must be a mapping")
    return value, text[marker + 5 :]


def normalized_reviewed(value: Any) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return None
    return None


def wiki_citations(root: Path) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """Map (source id, path) to (wiki page, cited hash/tree) references."""
    result: dict[tuple[str, str], list[tuple[str, str]]] = {}
    wiki = root / "wiki"
    if not wiki.is_dir():
        return result
    for page in sorted(wiki.rglob("*.md")):
        if page.name in {"index.md", "log.md"}:
            continue
        try:
            fields, _ = split_frontmatter(page.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, BrainError):
            continue
        if not fields or not isinstance(fields.get("sources"), list):
            continue
        for citation in fields["sources"]:
            if not isinstance(citation, dict):
                continue
            source_id = citation.get("id")
            source_path = citation.get("path")
            fingerprint = citation.get("sha256") or citation.get("tree")
            if all(isinstance(item, str) for item in (source_id, source_path, fingerprint)):
                key = (str(source_id), str(source_path))
                result.setdefault(key, []).append(
                    (page.relative_to(root).as_posix(), str(fingerprint))
                )
    return result

