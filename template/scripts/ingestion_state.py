#!/usr/bin/env python3
"""Track which source versions still need second-brain ingestion."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from typing import Any

from brainlib import (
    BrainError,
    MANAGED_KINDS,
    atomic_json,
    load_manifest,
    load_registry,
    wiki_citations,
)


ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = Path("state/ingestion.json")
STATUSES = {"pending", "ingested", "ignored", "failed", "deleted", "resolved"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_state(root: Path) -> dict[str, Any]:
    path = root / STATE_PATH
    if not path.is_file():
        return {"schema": 1, "sources": {}}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BrainError(f"cannot read {path}: {exc}") from exc
    if document.get("schema") != 1 or not isinstance(document.get("sources"), dict):
        raise BrainError(f"invalid ingestion state: {path}")
    return document


def citation_pages(
    citations: dict[tuple[str, str], list[tuple[str, str]]],
    source_id: str,
    source_path: str,
) -> list[str]:
    pages: set[str] = set()
    for (cited_id, cited_path), references in citations.items():
        if cited_id != source_id:
            continue
        if cited_path == source_path:
            pages.update(page for page, _ in references)
        elif cited_path.endswith("/") and source_path.startswith(cited_path):
            pages.update(page for page, _ in references)
    return sorted(pages)


def reconcile_state(root: Path, write: bool = False) -> dict[str, Any]:
    _, registry = load_registry(root)
    previous = load_state(root)
    citations = wiki_citations(root)
    updated: dict[str, Any] = {"schema": 1, "sources": {}}

    for source_id, source in registry.items():
        if source["kind"] not in MANAGED_KINDS:
            continue
        manifest = load_manifest(root, source)
        current_files = manifest.get("files", {})
        if not isinstance(current_files, dict):
            raise BrainError(f"{source_id}: manifest files must be an object")
        old_source = previous.get("sources", {}).get(source_id, {})
        old_files = old_source.get("files", {}) if isinstance(old_source, dict) else {}
        entries: dict[str, Any] = {}

        for source_path in sorted(set(current_files) | set(old_files)):
            current_hash = current_files.get(source_path)
            old = old_files.get(source_path, {})
            if not isinstance(old, dict):
                old = {}
            pages = citation_pages(citations, source_id, source_path)
            exact_refs = citations.get((source_id, source_path), [])
            cited_current = any(fingerprint == current_hash for _, fingerprint in exact_refs)

            if current_hash is None:
                status = "resolved" if old.get("status") == "resolved" else "deleted"
                entry = {
                    "current_sha256": None,
                    "previous_sha256": old.get("current_sha256") or old.get("previous_sha256"),
                    "ingested_sha256": old.get("ingested_sha256"),
                    "status": status,
                    "affected_pages": pages or old.get("affected_pages", []),
                }
            else:
                same = old.get("current_sha256") == current_hash
                if cited_current:
                    status = "ingested"
                    ingested_hash = current_hash
                elif same and old.get("status") in STATUSES - {"deleted", "resolved"}:
                    status = old["status"]
                    ingested_hash = old.get("ingested_sha256")
                else:
                    status = "pending"
                    ingested_hash = old.get("ingested_sha256")
                entry = {
                    "current_sha256": current_hash,
                    "ingested_sha256": ingested_hash,
                    "status": status,
                    "affected_pages": pages,
                }
            if old.get("note") and (
                current_hash is None or old.get("current_sha256") == current_hash
            ):
                entry["note"] = old["note"]
            comparable_old = {key: value for key, value in old.items() if key != "updated_at"}
            if entry != comparable_old:
                entry["updated_at"] = now()
            elif old.get("updated_at"):
                entry["updated_at"] = old["updated_at"]
            entries[source_path] = entry

        updated["sources"][source_id] = {
            "revision": manifest.get("revision"),
            "files": entries,
        }

    if write:
        path = root / STATE_PATH
        previous_encoded = json.dumps(previous, indent=2, sort_keys=True) + "\n"
        updated_encoded = json.dumps(updated, indent=2, sort_keys=True) + "\n"
        if previous_encoded != updated_encoded:
            atomic_json(path, updated)
    return updated


def iter_entries(
    state: dict[str, Any],
    source_filter: str | None,
    status_filter: str | None,
    prefix_filter: str | None = None,
):
    for source_id, source in sorted(state["sources"].items()):
        if source_filter and source_id != source_filter:
            continue
        for path, entry in sorted(source.get("files", {}).items()):
            if status_filter and entry.get("status") != status_filter:
                continue
            if prefix_filter and not path.startswith(prefix_filter):
                continue
            yield source_id, path, entry


def mark(
    root: Path,
    source_id: str,
    paths: list[str],
    status: str,
    note: str | None,
) -> None:
    state = reconcile_state(root, write=False)
    if source_id not in state["sources"]:
        raise BrainError(f"unknown managed source: {source_id}")
    entries = state["sources"][source_id]["files"]
    unknown = [path for path in paths if path not in entries]
    if unknown:
        raise BrainError(f"unknown source paths: {', '.join(unknown)}")
    for path in paths:
        entry = entries[path]
        if status == "ingested":
            if entry.get("current_sha256") is None:
                raise BrainError(f"cannot mark deleted path ingested: {path}")
            entry["ingested_sha256"] = entry["current_sha256"]
        elif status == "resolved" and entry.get("current_sha256") is not None:
            raise BrainError(f"resolved is only valid for a deleted path: {path}")
        entry["status"] = status
        entry["updated_at"] = now()
        if note:
            entry["note"] = note
    atomic_json(root / STATE_PATH, state)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    reconcile_parser = subparsers.add_parser("reconcile", help="refresh state from manifests and citations")
    reconcile_parser.add_argument("--check", action="store_true", help="do not write; fail if state differs")
    subparsers.add_parser("summary", help="count files by source and ingestion status")
    list_parser = subparsers.add_parser("list", help="list source files by ingestion status")
    list_parser.add_argument("--source")
    list_parser.add_argument("--status", choices=sorted(STATUSES))
    list_parser.add_argument("--prefix", help="limit results to source paths with this prefix")
    mark_parser = subparsers.add_parser("mark", help="mark one or more source paths")
    mark_parser.add_argument("source")
    mark_parser.add_argument("paths", nargs="+")
    mark_parser.add_argument(
        "--status", required=True, choices=["ingested", "ignored", "failed", "resolved"]
    )
    mark_parser.add_argument("--note")
    args = parser.parse_args()
    try:
        if args.command == "reconcile":
            previous = load_state(ROOT)
            current = reconcile_state(ROOT, write=not args.check)
            if args.check and current != previous:
                print("ingestion state is stale", file=sys.stderr)
                return 1
            return 0
        if args.command == "list":
            state = reconcile_state(ROOT, write=False)
            count = 0
            for source_id, path, entry in iter_entries(
                state, args.source, args.status, args.prefix
            ):
                pages = ",".join(entry.get("affected_pages", [])) or "-"
                print(f"{entry['status']}\t{source_id}\t{path}\t{pages}")
                count += 1
            print(f"{count} source file(s)", file=sys.stderr)
            return 0
        if args.command == "summary":
            state = reconcile_state(ROOT, write=False)
            counts: dict[tuple[str, str], int] = {}
            for source_id, _, entry in iter_entries(state, None, None):
                key = (source_id, str(entry["status"]))
                counts[key] = counts.get(key, 0) + 1
            for (source_id, status), count in sorted(counts.items()):
                print(f"{source_id}\t{status}\t{count}")
            return 0
        mark(ROOT, args.source, args.paths, args.status, args.note)
        return 0
    except BrainError as exc:
        print(f"ingestion state error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

