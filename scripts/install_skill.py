#!/usr/bin/env python3
"""Install the generic second-brain skill for Claude Code and/or Codex."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "skill" / "second-brain"
MARKER = ".second-brain-template-managed"
MARKER_VALUE = "managed-by=second-brain-template\n"


class InstallError(RuntimeError):
    pass


def registry_path() -> Path:
    explicit = os.environ.get("SECOND_BRAINS_CONFIG")
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "second-brain" / "brains.json"


def destinations(agent: str) -> list[tuple[str, Path]]:
    values: list[tuple[str, Path]] = []
    if agent in {"claude", "both"}:
        root = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
        values.append(("Claude Code", root.expanduser() / "skills" / "second-brain"))
    if agent in {"codex", "both"}:
        root = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex"))
        values.append(("Codex", root.expanduser() / "skills" / "second-brain"))
    return values


def install_one(label: str, target: Path, force: bool, dry_run: bool) -> None:
    target_present = target.exists() or target.is_symlink()
    if target_present and not (target / MARKER).is_file() and not force:
        raise InstallError(f"{label}: unmanaged target exists: {target}; use --force")
    action = "update" if target_present else "install"
    if dry_run:
        print(f"{label}: would {action} {target}")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".second-brain-install-", dir=target.parent))
    backup = target.parent / f".{target.name}.backup.{os.getpid()}"
    try:
        shutil.copytree(SOURCE, stage, dirs_exist_ok=True)
        (stage / MARKER).write_text(MARKER_VALUE, encoding="utf-8")
        if target_present:
            if backup.exists():
                raise InstallError(f"backup already exists: {backup}")
            target.replace(backup)
        try:
            stage.replace(target)
        except Exception:
            if backup.exists():
                backup.replace(target)
            raise
        if backup.exists():
            shutil.rmtree(backup)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    completed_action = "updated" if action == "update" else "installed"
    print(f"{label}: {completed_action} {target}")


def ensure_registry(dry_run: bool) -> None:
    path = registry_path()
    if path.exists():
        print(f"registry: kept {path}")
        return
    if dry_run:
        print(f"registry: would create {path}")
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 1, "brains": []}, indent=2) + "\n", encoding="utf-8"
    )
    path.chmod(0o600)
    print(f"registry: created {path}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--agent", choices=["claude", "codex", "both"], default="both"
    )
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if not (SOURCE / "SKILL.md").is_file():
            raise InstallError(f"skill source is missing: {SOURCE}")
        for label, target in destinations(args.agent):
            install_one(label, target, args.force, args.dry_run)
        ensure_registry(args.dry_run)
        if not args.dry_run:
            print("Restart the agent to load the skill.")
        return 0
    except (InstallError, OSError) as exc:
        print(f"install error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
