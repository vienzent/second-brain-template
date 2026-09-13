#!/usr/bin/env python3
"""Create, validate, commit, and register a knowledge-domain second brain."""

from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from typing import Any
import venv


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "template"
ID_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]*")
ENV_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class CreateError(RuntimeError):
    pass


def run(
    arguments: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    capture: bool = False,
) -> str:
    result = subprocess.run(
        arguments,
        cwd=cwd,
        env=env,
        check=False,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )
    if result.returncode:
        detail = result.stderr.strip() if capture and result.stderr else ""
        raise CreateError(f"command failed ({' '.join(arguments)}): {detail}")
    return result.stdout.strip() if capture and result.stdout else ""


def git(repo: Path, *arguments: str, optional: bool = False) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *arguments],
        check=False,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    if result.returncode:
        if optional:
            return ""
        raise CreateError(
            f"git {' '.join(arguments)} failed in {repo}: {result.stderr.strip()}"
        )
    return result.stdout.strip()


def registry_path() -> Path:
    explicit = os.environ.get("SECOND_BRAINS_CONFIG")
    if explicit:
        return Path(os.path.expandvars(explicit)).expanduser()
    base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "second-brain" / "brains.json"


def load_registry(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"version": 1, "brains": []}
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CreateError(f"cannot read brain registry {path}: {exc}") from exc
    if document.get("version") != 1 or not isinstance(document.get("brains"), list):
        raise CreateError(f"invalid brain registry: {path}")
    return document


def write_json(path: Path, document: Any, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)
    if mode is not None:
        path.chmod(mode)


def ask(value: str | None, prompt: str, default: str | None, non_interactive: bool) -> str:
    if value:
        return value
    if non_interactive:
        if default is not None:
            return default
        raise CreateError(f"missing required option: {prompt}")
    suffix = f" [{default}]" if default else ""
    entered = input(f"{prompt}{suffix}: ").strip()
    if entered:
        return entered
    if default is not None:
        return default
    raise CreateError(f"a value is required for {prompt}")


def validate_source(source: Path) -> None:
    if not source.is_dir():
        raise CreateError(f"source repository does not exist: {source}")
    top = Path(git(source, "rev-parse", "--show-toplevel")).resolve()
    if top != source:
        raise CreateError(f"source must be the Git top level: {top}")
    git(source, "rev-parse", "--verify", "HEAD^{commit}")


def tracked_path_exists(source: Path, ref: str, path: str) -> bool:
    return bool(git(source, "cat-file", "-t", f"{ref}:{path}", optional=True))


def choose_tracked_paths(source: Path, ref: str, requested: list[str]) -> list[str]:
    paths = requested or [
        candidate
        for candidate in ("docs", "standards")
        if tracked_path_exists(source, ref, candidate)
    ]
    if not paths:
        raise CreateError(
            "no default docs or standards directory exists; provide --tracked-path"
        )
    invalid = [path for path in paths if not tracked_path_exists(source, ref, path)]
    if invalid:
        raise CreateError(f"tracked paths are absent from {ref}: {', '.join(invalid)}")
    return list(dict.fromkeys(paths))


def ensure_separate(target: Path, source: Path) -> None:
    if target == source or target in source.parents or source in target.parents:
        raise CreateError("the brain and source application must be separate repositories")
    if target == ROOT or target in ROOT.parents or ROOT in target.parents:
        raise CreateError("target must not overlap the template repository")
    if target.exists() and any(target.iterdir()):
        raise CreateError(f"target directory is not empty: {target}")


def collect_source_roots(
    source: Path,
    requested: list[str],
    target: Path,
    registry: dict[str, Any],
) -> list[Path]:
    roots: list[Path] = []
    for value in [str(source), *requested]:
        root = Path(value).expanduser().resolve()
        if not root.is_dir():
            raise CreateError(f"source root does not exist: {root}")
        ensure_separate(target, root)
        if root not in roots:
            roots.append(root)

    owners: dict[Path, str] = {}
    for brain in registry["brains"]:
        if not isinstance(brain, dict):
            continue
        owner = str(brain.get("id", "unknown"))
        registered_roots = brain.get("source_roots", [])
        if not isinstance(registered_roots, list):
            raise CreateError(f"invalid source_roots for registered brain: {owner}")
        for value in registered_roots:
            if isinstance(value, str):
                owners[Path(value).expanduser().resolve()] = owner
    conflicts = [(root, owners[root]) for root in roots if root in owners]
    if conflicts:
        details = ", ".join(f"{root} ({owner})" for root, owner in conflicts)
        raise CreateError(f"source root is already registered to another brain: {details}")
    return roots


def validate_identity_value(label: str, value: str | None) -> None:
    if value is not None and (not value.strip() or "\n" in value or "\r" in value):
        raise CreateError(f"{label} must be a non-empty single-line value")


def preflight_git_identity(
    user_name: str | None, user_email: str | None, no_commit: bool
) -> None:
    validate_identity_value("Git user name", user_name)
    validate_identity_value("Git user email", user_email)
    if (user_name is None) != (user_email is None):
        raise CreateError("--git-user-name and --git-user-email must be provided together")
    if no_commit:
        return

    with tempfile.TemporaryDirectory(prefix="second-brain-git-identity-") as temporary:
        repository = Path(temporary)
        git(repository, "init", "-q")
        if user_name is not None and user_email is not None:
            git(repository, "config", "user.name", user_name)
            git(repository, "config", "user.email", user_email)
        author = git(repository, "var", "GIT_AUTHOR_IDENT", optional=True)
        committer = git(repository, "var", "GIT_COMMITTER_IDENT", optional=True)
        if not author or not committer:
            raise CreateError(
                "Git identity is unavailable; configure it globally, provide "
                "--git-user-name and --git-user-email, or use --no-commit"
            )


def configure_git_identity(
    target: Path, user_name: str | None, user_email: str | None
) -> None:
    if user_name is not None and user_email is not None:
        git(target, "config", "user.name", user_name)
        git(target, "config", "user.email", user_email)


def copy_template(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in TEMPLATE.iterdir():
        destination = target / item.name
        if item.is_dir():
            shutil.copytree(item, destination)
        else:
            shutil.copy2(item, destination)


def configure_brain(
    target: Path,
    brain_id: str,
    display_name: str,
    source: Path,
    source_id: str,
    source_env: str,
    source_ref: str,
    tracked_paths: list[str],
    normative_prefixes: list[str],
    historical_prefixes: list[str],
) -> None:
    sources_path = target / "sources.json"
    document = json.loads(sources_path.read_text(encoding="utf-8"))
    authority_rules = [
        {"prefix": prefix.rstrip("/") + "/", "authority": "normative"}
        for prefix in normative_prefixes
    ]
    stability_rules = [
        {"prefix": prefix.rstrip("/") + "/", "stability": "stable"}
        for prefix in normative_prefixes
    ]
    stability_rules.extend(
        {"prefix": prefix.rstrip("/") + "/", "stability": "historical"}
        for prefix in historical_prefixes
    )
    managed = {
        "id": source_id,
        "kind": "git",
        "root_env": source_env,
        "ref": source_ref,
        "remote": "origin",
        "fetch": False,
        "require_clean": True,
        "tracked_paths": tracked_paths,
        "destination": f"raw/{source_id}",
        "privacy": "committed",
        "default_authority": "informative",
        "default_stability": "evolving",
        "authority_rules": authority_rules,
        "stability_rules": stability_rules,
    }
    document["sources"].insert(0, managed)
    write_json(sources_path, document)

    local = target / ".second-brain" / "sources.env"
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(f"{source_env}={shlex.quote(str(source))}\n", encoding="utf-8")
    local.chmod(0o600)

    index = target / "wiki" / "index.md"
    index.write_text(
        index.read_text(encoding="utf-8").replace(
            "# Knowledge Map", f"# {display_name} Knowledge Map", 1
        ),
        encoding="utf-8",
    )
    log = target / "wiki" / "log.md"
    log.write_text(
        log.read_text(encoding="utf-8").replace("[INITIALIZED_DATE]", date.today().isoformat()),
        encoding="utf-8",
    )


def python_environment(target: Path, skip_venv: bool) -> Path:
    if skip_venv:
        return Path(sys.executable)
    environment = target / ".venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    run([str(interpreter), "-m", "pip", "install", "-r", "requirements.txt"], cwd=target)
    return interpreter


def validate_generated(target: Path, interpreter: Path, source_env: str, source: Path) -> None:
    environment = os.environ.copy()
    environment[source_env] = str(source)
    run([str(interpreter), "scripts/sync_sources.py"], cwd=target, env=environment)
    run(
        [str(interpreter), "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=target,
        env=environment,
    )
    run(
        [str(interpreter), "scripts/ingestion_state.py", "reconcile", "--check"],
        cwd=target,
        env=environment,
    )
    run([str(interpreter), "scripts/lint_wiki.py"], cwd=target, env=environment)


def register_brain(
    path: Path,
    document: dict[str, Any],
    brain_id: str,
    target: Path,
    source_roots: list[Path],
) -> None:
    document["brains"].append(
        {
            "id": brain_id,
            "path": str(target),
            "source_roots": [str(root) for root in source_roots],
        }
    )
    if not document.get("default"):
        document["default"] = brain_id
    write_json(path, document, mode=0o600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", nargs="?", help="new brain directory")
    parser.add_argument("--id", dest="brain_id", help="registry ID and default source ID")
    parser.add_argument("--name", help="human-readable project name")
    parser.add_argument("--source-repo", help="source application's Git repository")
    parser.add_argument(
        "--source-root",
        action="append",
        default=[],
        help="additional repository or workspace root used only for brain discovery",
    )
    parser.add_argument("--source-id", help="source ID; defaults to the brain ID")
    parser.add_argument("--source-env", help="source path variable stored outside Git")
    parser.add_argument("--source-ref", default="HEAD", help="committed Git ref to snapshot")
    parser.add_argument("--tracked-path", action="append", default=[])
    parser.add_argument("--normative-prefix", action="append", default=[])
    parser.add_argument("--historical-prefix", action="append", default=[])
    parser.add_argument("--non-interactive", action="store_true")
    parser.add_argument("--skip-venv", action="store_true", help="use the current Python")
    parser.add_argument("--no-commit", action="store_true", help="leave the generated Git tree uncommitted")
    parser.add_argument("--git-user-name", help="local Git user.name for the generated brain")
    parser.add_argument("--git-user-email", help="local Git user.email for the generated brain")
    args = parser.parse_args()
    try:
        target_text = ask(args.target, "Target directory", None, args.non_interactive)
        target = Path(target_text).expanduser().resolve()
        default_id = target.name.removesuffix("-brain").lower().replace("_", "-")
        brain_id = ask(args.brain_id, "Brain ID", default_id, args.non_interactive)
        if not ID_PATTERN.fullmatch(brain_id):
            raise CreateError("brain ID must use lowercase letters, digits, and hyphens")
        display_name = ask(args.name, "Project name", brain_id.replace("-", " ").title(), args.non_interactive)
        if "\n" in display_name or "\r" in display_name:
            raise CreateError("project name must be one line")
        source_text = ask(args.source_repo, "Source Git repository", None, args.non_interactive)
        source = Path(source_text).expanduser().resolve()
        validate_source(source)
        ensure_separate(target, source)
        tracked_paths = choose_tracked_paths(source, args.source_ref, args.tracked_path)
        source_id = args.source_id or brain_id
        if not ID_PATTERN.fullmatch(source_id):
            raise CreateError("source ID must use lowercase letters, digits, and hyphens")
        source_env = args.source_env or re.sub(r"[^A-Z0-9]", "_", source_id.upper()) + "_REPO"
        if not ENV_PATTERN.fullmatch(source_env):
            raise CreateError("source environment name must be a shell variable name")
        normative = args.normative_prefix or (["standards"] if "standards" in tracked_paths else [])

        registry = registry_path()
        registry_document = load_registry(registry)
        if any(
            isinstance(brain, dict) and brain.get("id") == brain_id
            for brain in registry_document["brains"]
        ):
            raise CreateError(f"brain ID is already registered: {brain_id}")
        source_roots = collect_source_roots(
            source, args.source_root, target, registry_document
        )
        preflight_git_identity(
            args.git_user_name, args.git_user_email, args.no_commit
        )

        copy_template(target)
        configure_brain(
            target,
            brain_id,
            display_name,
            source,
            source_id,
            source_env,
            args.source_ref,
            tracked_paths,
            normative,
            args.historical_prefix,
        )
        run(["git", "init", "-q", "-b", "main"], cwd=target)
        configure_git_identity(target, args.git_user_name, args.git_user_email)
        interpreter = python_environment(target, args.skip_venv)
        validate_generated(target, interpreter, source_env, source)
        if not args.no_commit:
            run(["git", "add", "."], cwd=target)
            run(["git", "commit", "-qm", "chore: initialize second brain"], cwd=target)
        register_brain(registry, registry_document, brain_id, target, source_roots)
        print(f"created second brain: {target}")
        print(f"registered as: {brain_id} ({registry})")
        return 0
    except (CreateError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"create error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
