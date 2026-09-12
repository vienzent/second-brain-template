#!/usr/bin/env python3
"""Resolve a registered second brain from an ID or working directory."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any


class ResolveError(RuntimeError):
    pass


def config_path(explicit: str | None = None) -> Path:
    value = explicit or os.environ.get("SECOND_BRAINS_CONFIG")
    if value:
        return Path(os.path.expandvars(value)).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "second-brain" / "brains.json"


def load_registry(path: Path) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ResolveError(f"cannot read brain registry {path}: {exc}") from exc
    if document.get("version") != 1 or not isinstance(document.get("brains"), list):
        raise ResolveError("brain registry must contain version 1 and a brains array")
    seen: set[str] = set()
    for brain in document["brains"]:
        if not isinstance(brain, dict) or not isinstance(brain.get("id"), str):
            raise ResolveError(f"invalid brain entry: {brain!r}")
        if brain["id"] in seen:
            raise ResolveError(f"duplicate brain ID: {brain['id']}")
        seen.add(brain["id"])
        if not isinstance(brain.get("path"), str) or not Path(brain["path"]).is_absolute():
            raise ResolveError(f"{brain['id']}: path must be absolute")
        roots = brain.get("source_roots", [])
        if not isinstance(roots, list) or not all(
            isinstance(root, str) and Path(root).is_absolute() for root in roots
        ):
            raise ResolveError(f"{brain['id']}: source_roots must be absolute paths")
    return document


def contains(parent: Path, child: Path) -> bool:
    return child == parent or parent in child.parents


def choose_by_path(brains: list[dict[str, Any]], cwd: Path) -> dict[str, Any] | None:
    matches: list[tuple[int, dict[str, Any]]] = []
    for brain in brains:
        candidates = [Path(brain["path"]).expanduser().resolve()]
        candidates.extend(Path(root).expanduser().resolve() for root in brain.get("source_roots", []))
        lengths = [len(candidate.parts) for candidate in candidates if contains(candidate, cwd)]
        if lengths:
            matches.append((max(lengths), brain))
    if not matches:
        return None
    depth = max(value for value, _ in matches)
    winners = [brain for value, brain in matches if value == depth]
    if len(winners) > 1:
        raise ResolveError(
            "working directory matches multiple brains: "
            + ", ".join(sorted(brain["id"] for brain in winners))
        )
    return winners[0]


def resolve(document: dict[str, Any], requested: str | None, cwd: Path) -> dict[str, Any]:
    brains = document["brains"]
    by_id = {brain["id"]: brain for brain in brains}
    if requested:
        if requested not in by_id:
            raise ResolveError(
                f"unknown brain {requested!r}; available: {', '.join(sorted(by_id)) or 'none'}"
            )
        return by_id[requested]
    path_match = choose_by_path(brains, cwd)
    if path_match:
        return path_match
    default = document.get("default")
    if default:
        if default not in by_id:
            raise ResolveError(f"registry default does not exist: {default}")
        return by_id[default]
    if len(brains) == 1:
        return brains[0]
    raise ResolveError(
        "brain selection is ambiguous; choose one of: "
        + (", ".join(sorted(by_id)) or "none registered")
    )


def validate_brain(brain: dict[str, Any]) -> Path:
    root = Path(brain["path"]).expanduser().resolve()
    required = [root / "AGENTS.md", root / "wiki" / "index.md", root / "sources.json"]
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise ResolveError(f"{brain['id']}: invalid brain; missing {', '.join(missing)}")
    return root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--id", help="explicit brain ID")
    parser.add_argument("--cwd", default=os.getcwd(), help="working directory used for discovery")
    parser.add_argument("--config", help="registry path override")
    parser.add_argument("--json", action="store_true", help="print the selected registry entry")
    args = parser.parse_args()
    try:
        document = load_registry(config_path(args.config))
        brain = resolve(document, args.id, Path(args.cwd).expanduser().resolve())
        root = validate_brain(brain)
        if args.json:
            output = dict(brain)
            output["path"] = str(root)
            print(json.dumps(output, sort_keys=True))
        else:
            print(root)
        return 0
    except ResolveError as exc:
        print(f"second-brain resolution error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
