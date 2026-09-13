from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load_resolver():
    path = ROOT / "skill" / "second-brain" / "scripts" / "resolve_brain.py"
    spec = importlib.util.spec_from_file_location("resolve_brain", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


resolver = load_resolver()


class ResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.brains = []
        for name in ("alpha", "beta"):
            brain = self.root / f"{name}-brain"
            source = self.root / f"{name}-source"
            (brain / "wiki").mkdir(parents=True)
            source.mkdir()
            (brain / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
            (brain / "wiki" / "index.md").write_text("# Index\n", encoding="utf-8")
            (brain / "sources.json").write_text('{"version": 2, "sources": []}\n')
            self.brains.append(
                {"id": name, "path": str(brain), "source_roots": [str(source)]}
            )

    def test_explicit_and_working_directory_resolution(self) -> None:
        document = {"version": 1, "brains": self.brains}
        selected = resolver.resolve(document, "beta", self.root)
        self.assertEqual(selected["id"], "beta")
        selected = resolver.resolve(
            document, None, Path(self.brains[0]["source_roots"][0]) / "nested"
        )
        self.assertEqual(selected["id"], "alpha")

    def test_default_and_ambiguity(self) -> None:
        document = {"version": 1, "default": "beta", "brains": self.brains}
        self.assertEqual(resolver.resolve(document, None, self.root)["id"], "beta")
        del document["default"]
        with self.assertRaisesRegex(resolver.ResolveError, "ambiguous"):
            resolver.resolve(document, None, self.root)

    def test_selected_brain_is_validated(self) -> None:
        self.assertEqual(
            resolver.validate_brain(self.brains[0]), Path(self.brains[0]["path"])
        )
        Path(self.brains[0]["path"], "AGENTS.md").unlink()
        with self.assertRaisesRegex(resolver.ResolveError, "missing"):
            resolver.validate_brain(self.brains[0])


class DistributionTests(unittest.TestCase):
    def run_script(
        self, script: str, *arguments: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *arguments],
            cwd=ROOT,
            env=env,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def create_source(self, base: Path, name: str) -> Path:
        source = base / name
        (source / "docs").mkdir(parents=True)
        (source / "standards").mkdir()
        (source / "docs" / "overview.md").write_text(
            f"{name} overview\n", encoding="utf-8"
        )
        (source / "standards" / "policy.md").write_text(
            f"{name} policy\n", encoding="utf-8"
        )
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=source, check=True)
        subprocess.run(
            ["git", "config", "user.email", "tests@example.com"],
            cwd=source,
            check=True,
        )
        subprocess.run(
            ["git", "config", "user.name", "Template Tests"],
            cwd=source,
            check=True,
        )
        subprocess.run(["git", "add", "."], cwd=source, check=True)
        subprocess.run(["git", "commit", "-qm", "initial"], cwd=source, check=True)
        return source

    def isolated_environment(self, base: Path) -> dict[str, str]:
        environment = os.environ.copy()
        environment["GIT_CONFIG_GLOBAL"] = os.devnull
        environment["GIT_CONFIG_SYSTEM"] = os.devnull
        environment["SECOND_BRAINS_CONFIG"] = str(base / "config" / "brains.json")
        for name in (
            "GIT_AUTHOR_NAME",
            "GIT_AUTHOR_EMAIL",
            "GIT_COMMITTER_NAME",
            "GIT_COMMITTER_EMAIL",
        ):
            environment.pop(name, None)
        return environment

    def test_skill_installer_is_isolated_and_managed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            environment = os.environ.copy()
            environment["CLAUDE_CONFIG_DIR"] = str(base / "claude")
            environment["CODEX_HOME"] = str(base / "codex")
            environment["SECOND_BRAINS_CONFIG"] = str(base / "config" / "brains.json")
            installed = self.run_script("install_skill.py", "--agent", "both", env=environment)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            for root in (base / "claude", base / "codex"):
                skill = root / "skills" / "second-brain"
                self.assertTrue((skill / "SKILL.md").is_file())
                self.assertTrue((skill / ".second-brain-template-managed").is_file())
            registry = json.loads((base / "config" / "brains.json").read_text())
            self.assertEqual(registry, {"version": 1, "brains": []})
            updated = self.run_script("install_skill.py", "--agent", "both", env=environment)
            self.assertEqual(updated.returncode, 0, updated.stderr)

    def test_skill_installer_refuses_unmanaged_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            target = base / "claude" / "skills" / "second-brain"
            target.mkdir(parents=True)
            (target / "keep.txt").write_text("mine\n", encoding="utf-8")
            environment = os.environ.copy()
            environment["CLAUDE_CONFIG_DIR"] = str(base / "claude")
            environment["SECOND_BRAINS_CONFIG"] = str(base / "brains.json")
            result = self.run_script("install_skill.py", "--agent", "claude", env=environment)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((target / "keep.txt").is_file())

    def test_create_brain_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.create_source(base, "application")
            service_b = self.create_source(base, "service-b")
            service_c = self.create_source(base, "service-c")
            target = base / "application-brain"
            environment = self.isolated_environment(base)
            result = self.run_script(
                "create_brain.py",
                str(target),
                "--id",
                "application",
                "--name",
                "Application",
                "--source-repo",
                str(source),
                "--source-root",
                str(service_b),
                "--source-root",
                str(service_c),
                "--source-root",
                str(service_b),
                "--git-user-name",
                "Brain Tests",
                "--git-user-email",
                "brain-tests@example.com",
                "--non-interactive",
                "--skip-venv",
                env=environment,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                subprocess.run(
                    ["git", "status", "--porcelain"],
                    cwd=target,
                    check=True,
                    stdout=subprocess.PIPE,
                    text=True,
                ).stdout,
                "",
            )
            self.assertEqual(
                subprocess.run(
                    ["git", "log", "-1", "--pretty=%s"],
                    cwd=target,
                    check=True,
                    stdout=subprocess.PIPE,
                    text=True,
                ).stdout.strip(),
                "chore: initialize second brain",
            )
            self.assertEqual(
                subprocess.run(
                    ["git", "config", "--get", "user.name"],
                    cwd=target,
                    check=True,
                    stdout=subprocess.PIPE,
                    text=True,
                ).stdout.strip(),
                "Brain Tests",
            )
            self.assertEqual(
                subprocess.run(
                    ["git", "config", "--get", "user.email"],
                    cwd=target,
                    check=True,
                    stdout=subprocess.PIPE,
                    text=True,
                ).stdout.strip(),
                "brain-tests@example.com",
            )
            self.assertTrue((target / "docs" / "companion-tools.md").is_file())
            tracked = subprocess.run(
                ["git", "ls-files"],
                cwd=target,
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            ).stdout.splitlines()
            self.assertFalse(any(path.startswith(".second-brain/") for path in tracked))
            state = json.loads((target / "state" / "ingestion.json").read_text())
            statuses = {
                entry["status"]
                for entry in state["sources"]["application"]["files"].values()
            }
            self.assertEqual(statuses, {"pending"})
            registry = json.loads((base / "config" / "brains.json").read_text())
            self.assertEqual(
                registry["brains"][0]["source_roots"],
                [str(source), str(service_b), str(service_c)],
            )
            for root in (source, service_b, service_c):
                selected = resolver.resolve(registry, None, root / "nested")
                self.assertEqual(selected["path"], str(target))
            declared = json.loads((target / "sources.json").read_text())
            self.assertEqual(
                [item["id"] for item in declared["sources"]],
                ["application", "local-notes"],
            )
            self.assertFalse((target / "raw" / "service-b").exists())
            self.assertFalse((target / "raw" / "service-c").exists())

    def test_create_brain_requires_identity_before_creating_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.create_source(base, "application")
            target = base / "application-brain"
            environment = self.isolated_environment(base)
            result = self.run_script(
                "create_brain.py",
                str(target),
                "--id",
                "application",
                "--source-repo",
                str(source),
                "--non-interactive",
                "--skip-venv",
                env=environment,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Git identity is unavailable", result.stderr)
            self.assertIn("--git-user-name", result.stderr)
            self.assertIn("--no-commit", result.stderr)
            self.assertFalse(target.exists())

    def test_create_brain_rejects_partial_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.create_source(base, "application")
            target = base / "application-brain"
            result = self.run_script(
                "create_brain.py",
                str(target),
                "--id",
                "application",
                "--source-repo",
                str(source),
                "--git-user-name",
                "Brain Tests",
                "--non-interactive",
                "--skip-venv",
                env=self.isolated_environment(base),
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("must be provided together", result.stderr)
            self.assertFalse(target.exists())

    def test_create_brain_without_commit_does_not_require_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.create_source(base, "application")
            target = base / "application-brain"
            environment = self.isolated_environment(base)
            result = self.run_script(
                "create_brain.py",
                str(target),
                "--id",
                "application",
                "--source-repo",
                str(source),
                "--non-interactive",
                "--skip-venv",
                "--no-commit",
                env=environment,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((target / ".git").is_dir())
            log = subprocess.run(
                ["git", "log", "-1"],
                cwd=target,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self.assertNotEqual(log.returncode, 0)
            registry = json.loads(
                Path(environment["SECOND_BRAINS_CONFIG"]).read_text(encoding="utf-8")
            )
            self.assertEqual(registry["brains"][0]["path"], str(target))

    def test_create_brain_rejects_root_owned_by_another_brain(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            source = self.create_source(base, "application")
            shared = self.create_source(base, "shared")
            target = base / "application-brain"
            environment = self.isolated_environment(base)
            registry_path = Path(environment["SECOND_BRAINS_CONFIG"])
            registry_path.parent.mkdir(parents=True)
            registry_path.write_text(
                json.dumps(
                    {
                        "version": 1,
                        "brains": [
                            {
                                "id": "existing",
                                "path": str(base / "existing-brain"),
                                "source_roots": [str(shared)],
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            result = self.run_script(
                "create_brain.py",
                str(target),
                "--id",
                "application",
                "--source-repo",
                str(source),
                "--source-root",
                str(shared),
                "--non-interactive",
                "--skip-venv",
                "--no-commit",
                env=environment,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("already registered to another brain", result.stderr)
            self.assertFalse(target.exists())

    def test_companion_tool_documentation_is_linked(self) -> None:
        gist = "https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f"
        root_readme = (ROOT / "README.md").read_text(encoding="utf-8")
        generated_readme = (ROOT / "template" / "README.md").read_text(
            encoding="utf-8"
        )
        guide = ROOT / "template" / "docs" / "companion-tools.md"
        self.assertTrue(guide.is_file())
        self.assertIn(gist, root_readme)
        self.assertIn("template/docs/companion-tools.md", root_readme)
        self.assertIn(gist, generated_readme)
        self.assertIn("docs/companion-tools.md", generated_readme)
        self.assertIn(gist, guide.read_text(encoding="utf-8"))
        generated_ignore = (ROOT / "template" / ".gitignore").read_text(
            encoding="utf-8"
        )
        self.assertIn("/.qmd/", generated_ignore)

    def test_tracked_distribution_contains_no_domain_name(self) -> None:
        forbidden = "".join(("arch", "imedes")).encode()
        for path in ROOT.rglob("*"):
            if (
                not path.is_file()
                or ".git" in path.parts
                or "dist" in path.parts
                or "__pycache__" in path.parts
                or path.suffix in {".pyc", ".pyo"}
            ):
                continue
            self.assertNotIn(forbidden, path.read_bytes().lower(), str(path))


if __name__ == "__main__":
    unittest.main()
