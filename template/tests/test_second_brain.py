from __future__ import annotations

import hashlib
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial


REPOSITORY = Path(__file__).resolve().parents[1]
SCRIPTS = REPOSITORY / "scripts"
sys.path.insert(0, str(SCRIPTS))

from brainlib import (
    BrainError,
    authority_for,
    load_registry,
    split_frontmatter,
    stability_for,
)
from sync_sources import build_directory_snapshot, build_url_snapshot


class RegistryTests(unittest.TestCase):
    def test_longest_authority_prefix_wins(self) -> None:
        source = {
            "default_authority": "informative",
            "authority_rules": [
                {"prefix": "docs/", "authority": "anecdotal"},
                {"prefix": "docs/policies/", "authority": "normative"},
            ],
        }
        self.assertEqual(authority_for(source, "docs/policies/security.md"), "normative")
        self.assertEqual(authority_for(source, "docs/notes.md"), "anecdotal")

    def test_longest_stability_prefix_wins(self) -> None:
        source = {
            "default_stability": "evolving",
            "stability_rules": [
                {"prefix": "docs/", "stability": "stable"},
                {"prefix": "docs/archive/", "stability": "historical"},
            ],
        }
        self.assertEqual(stability_for(source, "docs/current.md"), "stable")
        self.assertEqual(stability_for(source, "docs/archive/old.md"), "historical")

    def test_duplicate_destinations_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            document = {
                "version": 2,
                "sources": [
                    {
                        "id": name,
                        "kind": "url",
                        "url": f"https://example.com/{name}",
                        "destination": "raw/shared",
                        "default_authority": "informative",
                    }
                    for name in ("one", "two")
                ],
            }
            (root / "sources.json").write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(BrainError, "duplicate source destination"):
                load_registry(root)

    def test_frontmatter_uses_a_yaml_parser(self) -> None:
        fields, body = split_frontmatter(
            "---\ntitle: 'Colon: preserved'\ntype: concept\n---\n# Body\n"
        )
        self.assertEqual(fields["title"], "Colon: preserved")
        self.assertEqual(body, "# Body\n")


class AdapterTests(unittest.TestCase):
    def test_directory_adapter_preserves_filtered_exports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            export = root / "export"
            stage = root / "stage"
            (export / "messages").mkdir(parents=True)
            stage.mkdir()
            (export / "messages" / "one.md").write_text("hello\n", encoding="utf-8")
            (export / "messages" / "skip.tmp").write_text("skip\n", encoding="utf-8")
            source = {
                "id": "chat-export",
                "kind": "directory",
                "root_env": "CHAT_EXPORT",
                "tracked_paths": ["messages"],
                "exclude": ["*.tmp"],
            }
            manifest = build_directory_snapshot(
                source, {"CHAT_EXPORT": str(export)}, stage
            )
            self.assertEqual(set(manifest["files"]), {"messages/one.md"})
            self.assertEqual(manifest["origin"], "env:CHAT_EXPORT")

    def test_url_adapter_preserves_response_and_transport_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            served = root / "served"
            stage = root / "stage"
            served.mkdir()
            stage.mkdir()
            (served / "article.md").write_text("# Article\n", encoding="utf-8")

            class QuietHandler(SimpleHTTPRequestHandler):
                def log_message(self, format: str, *args: object) -> None:
                    pass

            server = ThreadingHTTPServer(
                ("127.0.0.1", 0), partial(QuietHandler, directory=str(served))
            )
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                source = {
                    "id": "article",
                    "kind": "url",
                    "url": f"http://127.0.0.1:{server.server_port}/article.md",
                    "filename": "article.md",
                }
                manifest = build_url_snapshot(source, stage)
            finally:
                server.shutdown()
                thread.join()
                server.server_close()
            self.assertEqual((stage / "article.md").read_text(), "# Article\n")
            self.assertEqual(manifest["file_count"], 1)
            self.assertEqual(manifest["file_metadata"]["article.md"]["mime"], "text/markdown")


class WorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        base = Path(self.temporary.name)
        self.source = base / "source"
        self.brain = base / "brain"
        (self.source / "docs").mkdir(parents=True)
        (self.source / "standards").mkdir()
        (self.source / "docs" / "note.md").write_text("first\n", encoding="utf-8")
        (self.source / "standards" / "policy.md").write_text("rule\n", encoding="utf-8")
        self.git("init", "-q")
        self.git("config", "user.email", "tests@example.com")
        self.git("config", "user.name", "Second Brain Tests")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")

        shutil.copytree(SCRIPTS, self.brain / "scripts")
        (self.brain / "wiki").mkdir(parents=True)
        (self.brain / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
        (self.brain / "wiki" / "log.md").write_text("# Log\n", encoding="utf-8")
        (self.brain / "AGENTS.md").write_text("# Test brain\n", encoding="utf-8")
        (self.brain / "CLAUDE.md").write_text("Read AGENTS.md.\n", encoding="utf-8")
        registry = {
            "version": 2,
            "sources": [
                {
                    "id": "project",
                    "kind": "git",
                    "root_env": "TEST_SOURCE_REPO",
                    "ref": "HEAD",
                    "tracked_paths": ["docs", "standards"],
                    "destination": "raw/project",
                    "default_authority": "informative",
                    "authority_rules": [
                        {"prefix": "standards/", "authority": "normative"}
                    ],
                },
                {
                    "id": "private-notes",
                    "kind": "local",
                    "path": "raw/private-notes",
                    "optional": True,
                    "privacy": "local-only",
                    "default_authority": "anecdotal",
                },
            ],
        }
        (self.brain / "sources.json").write_text(
            json.dumps(registry), encoding="utf-8"
        )
        self.environment = os.environ.copy()
        self.environment["TEST_SOURCE_REPO"] = str(self.source)
        result = self.run_script("sync_sources.py")
        self.assertEqual(result.returncode, 0, result.stderr)

    def git(self, *arguments: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(self.source), *arguments],
            check=True,
            stdout=subprocess.PIPE,
            text=True,
        )
        return result.stdout.strip()

    def run_script(self, name: str, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.brain / "scripts" / name), *arguments],
            cwd=self.brain,
            env=self.environment,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def test_sync_is_idempotent_and_ignores_untracked_tree_commits(self) -> None:
        manifest_path = self.brain / "raw" / "project" / ".source-manifest.json"
        initial = manifest_path.read_text(encoding="utf-8")
        (self.source / "application.txt").write_text("code\n", encoding="utf-8")
        self.git("add", "application.txt")
        self.git("commit", "-qm", "unrelated code")
        checked = self.run_script("sync_sources.py", "--check")
        self.assertEqual(checked.returncode, 0, checked.stderr)
        synced = self.run_script("sync_sources.py")
        self.assertEqual(synced.returncode, 0, synced.stderr)
        self.assertEqual(manifest_path.read_text(encoding="utf-8"), initial)

    def test_changed_and_deleted_files_enter_the_queue(self) -> None:
        note = self.source / "docs" / "note.md"
        note.write_text("second\n", encoding="utf-8")
        self.git("add", str(note))
        self.git("commit", "-qm", "change note")
        stale = self.run_script("sync_sources.py", "--check")
        self.assertNotEqual(stale.returncode, 0)
        deleted_sync = self.run_script("sync_sources.py")
        self.assertEqual(deleted_sync.returncode, 0, deleted_sync.stderr)
        state = json.loads((self.brain / "state" / "ingestion.json").read_text())
        self.assertEqual(state["sources"]["project"]["files"]["docs/note.md"]["status"], "pending")

        note.unlink()
        self.git("add", "docs/note.md")
        self.git("commit", "-qm", "delete note")
        deleted_sync = self.run_script("sync_sources.py")
        self.assertEqual(deleted_sync.returncode, 0, deleted_sync.stderr)
        state = json.loads((self.brain / "state" / "ingestion.json").read_text())
        self.assertEqual(state["sources"]["project"]["files"]["docs/note.md"]["status"], "deleted")

    def test_hash_validity_does_not_depend_on_global_revision(self) -> None:
        policy = self.brain / "raw" / "project" / "standards" / "policy.md"
        digest = hashlib.sha256(policy.read_bytes()).hexdigest()
        revision = json.loads(
            (self.brain / "raw" / "project" / ".source-manifest.json").read_text()
        )["revision"]
        page = (
            "---\n"
            "title: Policy\n"
            "type: concept\n"
            "authority: normative\n"
            "sources:\n"
            "  - id: project\n"
            "    path: standards/policy.md\n"
            f"    revision: {revision}\n"
            f"    sha256: {digest}\n"
            "reviewed: 2026-09-13\n"
            "---\n\n# Policy\n"
        )
        (self.brain / "wiki" / "policy.md").write_text(page, encoding="utf-8")
        (self.brain / "wiki" / "index.md").write_text(
            "# Index\n\n- [[policy]]\n", encoding="utf-8"
        )
        (self.source / "docs" / "note.md").write_text("new docs\n", encoding="utf-8")
        self.git("add", "docs/note.md")
        self.git("commit", "-qm", "change other source")
        self.assertEqual(self.run_script("sync_sources.py").returncode, 0)
        lint = self.run_script("lint_wiki.py")
        self.assertEqual(lint.returncode, 0, lint.stderr)

    def test_missing_local_citation_fails_lint(self) -> None:
        page = (
            "---\n"
            "title: Private note\n"
            "type: lesson\n"
            "authority: informative\n"
            "sources:\n"
            "  - id: private-notes\n"
            "    path: absent.md\n"
            f"    sha256: {'0' * 64}\n"
            "reviewed: 2026-09-13\n"
            "---\n\n# Private note\n"
        )
        (self.brain / "wiki" / "private.md").write_text(page, encoding="utf-8")
        (self.brain / "wiki" / "index.md").write_text(
            "# Index\n\n- [[private]]\n", encoding="utf-8"
        )
        lint = self.run_script("lint_wiki.py")
        self.assertNotEqual(lint.returncode, 0)
        self.assertIn("missing local citation", lint.stderr)


if __name__ == "__main__":
    unittest.main()

