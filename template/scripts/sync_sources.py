#!/usr/bin/env python3
"""Create reproducible snapshots of configured second-brain sources."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fnmatch
import json
import mimetypes
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from brainlib import (
    BrainError,
    MANAGED_KINDS,
    MANIFEST_NAME,
    atomic_json,
    load_registry,
    sha256_bytes,
    sha256_file,
    source_root,
)


ROOT = Path(__file__).resolve().parents[1]
ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


class SyncError(BrainError):
    pass


def config_path() -> Path:
    explicit = os.environ.get("SECOND_BRAIN_SOURCE_CONFIG")
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser()
    local = ROOT / ".second-brain" / "sources.env"
    if local.is_file():
        return local
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "second-brain" / "sources.env"


def read_config() -> dict[str, str]:
    path = config_path()
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = ASSIGNMENT.match(stripped)
        if not match:
            raise SyncError(f"{path}:{number}: invalid configuration assignment")
        key, encoded = match.groups()
        try:
            parsed = shlex.split(encoded, comments=True, posix=True)
        except ValueError as exc:
            raise SyncError(f"{path}:{number}: {exc}") from exc
        if len(parsed) > 1:
            raise SyncError(f"{path}:{number}: configuration value must be quoted")
        values[key] = parsed[0] if parsed else ""
    return values


def resolve_env(name: str, config: dict[str, str]) -> Path:
    value = os.environ.get(name) or config.get(name, "")
    if not value:
        raise SyncError(
            f"{name} is not configured; set it in the environment or {config_path()}"
        )
    expanded = os.path.expandvars(value).replace("$HOME", str(Path.home()))
    return Path(expanded).expanduser().resolve()


def run_git(repo: Path, *args: str, text: bool = True, optional: bool = False) -> str | bytes:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=text,
    )
    if result.returncode:
        if optional:
            return "" if text else b""
        stderr = result.stderr.strip() if text else result.stderr.decode().strip()
        raise SyncError(f"git {' '.join(args)} failed in {repo}: {stderr}")
    return result.stdout.strip() if text else result.stdout


def included(name: str, source: dict[str, Any]) -> bool:
    includes = source.get("include", [])
    excludes = source.get("exclude", [])
    if includes and not any(fnmatch.fnmatch(name, pattern) for pattern in includes):
        return False
    return not any(fnmatch.fnmatch(name, pattern) for pattern in excludes)


def git_entries(repo: Path, revision: str, paths: list[str]) -> list[tuple[str, str, str]]:
    raw = bytes(
        run_git(repo, "ls-tree", "-r", "-z", revision, "--", *paths, text=False)
    )
    entries: list[tuple[str, str, str]] = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        metadata, encoded_name = record.split(b"\t", 1)
        mode, object_type, object_id = metadata.decode("ascii").split()
        name = encoded_name.decode("utf-8")
        if object_type != "blob" or mode not in {"100644", "100755"}:
            raise SyncError(
                f"source snapshots do not permit Git mode {mode} {object_type}: {name}"
            )
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts:
            raise SyncError(f"unsafe source path: {name}")
        entries.append((name, mode, object_id))
    return entries


def file_inventory(stage: Path) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    files: dict[str, str] = {}
    metadata: dict[str, dict[str, Any]] = {}
    for path in sorted(stage.rglob("*")):
        if path.is_symlink():
            raise SyncError(f"snapshot contains a symlink: {path.relative_to(stage)}")
        if not path.is_file() or path == stage / MANIFEST_NAME:
            continue
        name = path.relative_to(stage).as_posix()
        files[name] = sha256_file(path)
        metadata[name] = {
            "bytes": path.stat().st_size,
            "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
        }
    return files, metadata


def tree_digest(files: dict[str, str], prefix: str) -> str:
    normalized = prefix.rstrip("/")
    values = [
        f"{name}\0{digest}\n"
        for name, digest in sorted(files.items())
        if name == normalized or name.startswith(f"{normalized}/")
    ]
    return sha256_bytes("".join(values).encode("utf-8"))


def build_git_snapshot(
    source: dict[str, Any], config: dict[str, str], stage: Path, fetch: bool
) -> dict[str, Any]:
    source_id = str(source["id"])
    repo = resolve_env(str(source["root_env"]), config)
    if not repo.is_dir():
        raise SyncError(f"{source_id}: source repository does not exist: {repo}")
    top = Path(str(run_git(repo, "rev-parse", "--show-toplevel"))).resolve()
    if top != repo:
        raise SyncError(f"{source_id}: configured root must be the Git top level: {top}")

    remote_name = str(source.get("remote", "origin"))
    if fetch and source.get("fetch", False):
        run_git(repo, "fetch", "--prune", remote_name)
    ref = str(source.get("ref", "HEAD"))
    revision = str(run_git(repo, "rev-parse", "--verify", f"{ref}^{{commit}}"))
    paths = [str(path) for path in source["tracked_paths"]]
    if source.get("require_clean", ref == "HEAD"):
        dirty = str(
            run_git(
                repo, "status", "--porcelain=v1", "--untracked-files=all", "--", *paths
            )
        )
        if dirty:
            lines = "\n".join(f"  {line}" for line in dirty.splitlines())
            raise SyncError(f"{source_id}: source paths have uncommitted changes:\n{lines}")

    remote_url = str(
        run_git(repo, "config", "--get", f"remote.{remote_name}.url", optional=True)
    )
    entries = [
        item for item in git_entries(repo, revision, paths) if included(item[0], source)
    ]
    for name, mode, object_id in entries:
        if name == MANIFEST_NAME:
            raise SyncError(f"{source_id}: source may not own {MANIFEST_NAME}")
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes(run_git(repo, "cat-file", "blob", object_id, text=False)))
        target.chmod(0o755 if mode == "100755" else 0o644)
    files, metadata = file_inventory(stage)
    trees = {}
    for path in paths:
        object_id = str(
            run_git(repo, "rev-parse", f"{revision}:{path}", optional=True)
        )
        trees[path] = object_id or tree_digest(files, path)
    return {
        "schema": 2,
        "source": source_id,
        "kind": "git",
        "origin": remote_url or str(source.get("origin", f"env:{source['root_env']}")),
        "ref": ref,
        "revision": revision,
        "tracked_paths": paths,
        "trees": trees,
        "file_count": len(files),
        "files": files,
        "file_metadata": metadata,
    }


def _copy_directory_item(root: Path, relative: Path, stage: Path, source: dict[str, Any]) -> None:
    item = (root / relative).resolve()
    if item != root and root not in item.parents:
        raise SyncError(f"{source['id']}: unsafe directory path: {relative}")
    if not item.exists():
        raise SyncError(f"{source['id']}: tracked path does not exist: {relative}")
    candidates = [item] if item.is_file() else sorted(item.rglob("*"))
    for candidate in candidates:
        if candidate.is_symlink():
            raise SyncError(f"{source['id']}: source symlink is not allowed: {candidate}")
        if not candidate.is_file():
            continue
        name = candidate.relative_to(root).as_posix()
        if name == MANIFEST_NAME:
            raise SyncError(f"{source['id']}: source may not own {MANIFEST_NAME}")
        if not included(name, source):
            continue
        target = stage / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(candidate, target)


def build_directory_snapshot(
    source: dict[str, Any], config: dict[str, str], stage: Path
) -> dict[str, Any]:
    source_id = str(source["id"])
    directory = resolve_env(str(source["root_env"]), config)
    if not directory.is_dir():
        raise SyncError(f"{source_id}: source directory does not exist: {directory}")
    paths = [str(path) for path in source["tracked_paths"]]
    for path in paths:
        _copy_directory_item(directory, Path(path), stage, source)
    files, metadata = file_inventory(stage)
    trees = {path: tree_digest(files, path) for path in paths}
    revision = sha256_bytes(
        "".join(f"{name}\0{digest}\n" for name, digest in sorted(files.items())).encode()
    )
    return {
        "schema": 2,
        "source": source_id,
        "kind": "directory",
        "origin": str(source.get("origin", f"env:{source['root_env']}")),
        "revision": revision,
        "tracked_paths": paths,
        "trees": trees,
        "file_count": len(files),
        "files": files,
        "file_metadata": metadata,
    }


def build_url_snapshot(source: dict[str, Any], stage: Path) -> dict[str, Any]:
    source_id = str(source["id"])
    url = str(source["url"])
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SyncError(f"{source_id}: only http and https URLs are supported")
    filename = str(source.get("filename") or Path(parsed.path).name or "document")
    candidate = Path(filename)
    if (
        candidate.is_absolute()
        or ".." in candidate.parts
        or len(candidate.parts) != 1
        or filename == MANIFEST_NAME
    ):
        raise SyncError(f"{source_id}: filename must be a simple relative name")
    limit = int(source.get("max_bytes", 25 * 1024 * 1024))
    request = Request(url, headers={"User-Agent": "second-brain-source-sync/2"})
    try:
        with urlopen(request, timeout=int(source.get("timeout_seconds", 30))) as response:
            body = response.read(limit + 1)
            if len(body) > limit:
                raise SyncError(f"{source_id}: response exceeds max_bytes={limit}")
            content_type = response.headers.get_content_type()
            etag = response.headers.get("ETag")
            last_modified = response.headers.get("Last-Modified")
            final_url = response.geturl()
    except (HTTPError, URLError, TimeoutError) as exc:
        raise SyncError(f"{source_id}: URL acquisition failed: {exc}") from exc
    (stage / filename).write_bytes(body)
    files, metadata = file_inventory(stage)
    metadata[filename]["mime"] = content_type
    return {
        "schema": 2,
        "source": source_id,
        "kind": "url",
        "origin": final_url,
        "revision": sha256_bytes(body),
        "etag": etag,
        "last_modified": last_modified,
        "file_count": 1,
        "files": files,
        "file_metadata": metadata,
    }


def build_snapshot(
    source: dict[str, Any], config: dict[str, str], stage: Path, fetch: bool
) -> dict[str, Any]:
    kind = source["kind"]
    if kind == "git":
        return build_git_snapshot(source, config, stage, fetch)
    if kind == "directory":
        return build_directory_snapshot(source, config, stage)
    if kind == "url":
        return build_url_snapshot(source, stage)
    raise SyncError(f"{source['id']}: local sources are not synchronized")


def snapshot_problems(destination: Path, expected: dict[str, Any]) -> tuple[list[str], dict[str, Any]]:
    manifest_path = destination / MANIFEST_NAME
    if not manifest_path.is_file():
        return [f"missing snapshot manifest: {manifest_path}"], {}
    try:
        actual = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"invalid snapshot manifest: {exc}"], {}
    problems: list[str] = []
    stable_keys = {
        "schema",
        "source",
        "kind",
        "origin",
        "ref",
        "tracked_paths",
        "trees",
        "file_count",
        "files",
        "file_metadata",
        "etag",
        "last_modified",
    }
    for key in stable_keys:
        if key in actual or key in expected:
            if actual.get(key) != expected.get(key):
                problems.append(f"manifest {key} is stale")
    try:
        files, metadata = file_inventory(destination)
    except SyncError as exc:
        problems.append(str(exc))
        files, metadata = {}, {}
    if actual.get("files") != files:
        problems.append("snapshot files differ from the recorded hashes")
    recorded_metadata = actual.get("file_metadata", {})
    if not isinstance(recorded_metadata, dict) or any(
        recorded_metadata.get(name, {}).get("bytes") != values["bytes"]
        for name, values in metadata.items()
    ):
        problems.append("snapshot file metadata differs from the manifest")
    return problems, actual


def upstream_status(source: dict[str, Any], config: dict[str, str]) -> bool:
    if source["kind"] != "git":
        return True
    upstream_ref = source.get("upstream_ref")
    if not upstream_ref:
        print(f"{source['id']}: upstream check skipped (no upstream_ref configured)")
        return True
    repo = resolve_env(str(source["root_env"]), config)
    remote_name = str(source.get("remote", "origin"))
    remote_url = str(run_git(repo, "config", "--get", f"remote.{remote_name}.url"))
    result = subprocess.run(
        ["git", "ls-remote", remote_url, str(upstream_ref)],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if result.returncode:
        raise SyncError(f"{source['id']}: upstream check failed: {result.stderr.strip()}")
    line = result.stdout.strip().splitlines()
    if not line:
        raise SyncError(f"{source['id']}: upstream ref not found: {upstream_ref}")
    remote_revision = line[0].split()[0]
    local_revision = str(
        run_git(repo, "rev-parse", "--verify", f"{source.get('ref', 'HEAD')}^{{commit}}")
    )
    if remote_revision != local_revision:
        print(
            f"{source['id']}: upstream differs (local {local_revision}, remote {remote_revision})",
            file=sys.stderr,
        )
        return False
    print(f"{source['id']}: upstream current at {local_revision}")
    return True


def sync_source(
    source: dict[str, Any], config: dict[str, str], check_only: bool, fetch: bool
) -> bool:
    destination = source_root(ROOT, source)
    raw_root = ROOT / "raw"
    raw_root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".sync-{source['id']}-", dir=raw_root))
    try:
        manifest = build_snapshot(source, config, stage, fetch)
        problems, recorded = snapshot_problems(destination, manifest)
        if check_only:
            if problems:
                for problem in problems:
                    print(f"{source['id']}: {problem}", file=sys.stderr)
                return False
            print(
                f"{source['id']}: local snapshot current at "
                f"{recorded.get('revision', 'unknown')}"
            )
            return True
        if not problems:
            print(
                f"{source['id']}: unchanged at snapshot "
                f"{recorded.get('revision', 'unknown')}"
            )
            return True

        manifest["acquired_at"] = datetime.now(timezone.utc).isoformat()
        atomic_json(stage / MANIFEST_NAME, manifest)
        backup = raw_root / f".backup-{source['id']}-{os.getpid()}"
        if backup.exists():
            raise SyncError(f"refusing to replace existing backup: {backup}")
        if destination.exists():
            os.replace(destination, backup)
        try:
            os.replace(stage, destination)
        except Exception:
            if backup.exists():
                os.replace(backup, destination)
            raise
        if backup.exists():
            shutil.rmtree(backup)
        print(f"{source['id']}: synced {manifest['file_count']} files at {manifest['revision']}")
        return True
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", nargs="*", help="source IDs; defaults to all managed sources")
    parser.add_argument("--check", action="store_true", help="check local snapshot without writing")
    parser.add_argument(
        "--upstream-check",
        action="store_true",
        help="also compare configured Git refs with their remote refs",
    )
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="allow sources configured with fetch=true to update remote refs",
    )
    args = parser.parse_args()
    try:
        if args.check and args.fetch:
            raise SyncError("--check and --fetch cannot be used together")
        _, sources = load_registry(ROOT)
        managed = {key: value for key, value in sources.items() if value["kind"] in MANAGED_KINDS}
        unknown = set(args.sources) - set(managed)
        if unknown:
            raise SyncError(f"unknown managed source IDs: {', '.join(sorted(unknown))}")
        selected = [
            value for key, value in managed.items() if not args.sources or key in args.sources
        ]
        config = read_config()
        ok = True
        for source in selected:
            ok = sync_source(source, config, args.check, args.fetch) and ok
            if args.upstream_check:
                ok = upstream_status(source, config) and ok
        if ok and not args.check:
            from ingestion_state import reconcile_state

            reconcile_state(ROOT, write=True)
        return 0 if ok else 1
    except (BrainError, OSError, ValueError) as exc:
        print(f"sync error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
