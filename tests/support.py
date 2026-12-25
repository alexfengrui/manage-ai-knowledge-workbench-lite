"""Run the packaged CLI in isolated, synthetic workspaces."""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
CLI = SCRIPTS / "workbench.py"
RUNTIME = SCRIPTS / "runtime"
sys.dont_write_bytecode = True
sys.path.insert(0, str(RUNTIME))
PUBLIC = "---\nsensitivity: public\n---\n"
BODY = "A private paragraph about cobalt tulips."
TOKEN = "sk-" + "SyntheticBodyMarker" * 2


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def snapshot(*roots):
    return {
        path: (digest(path), path.stat().st_mtime_ns, path.stat().st_ino)
        for root in roots for path in root.rglob("*")
        if not path.is_symlink() and path.is_file()
    }


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="synthetic-private-root-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "Vault 笔记"
        self.root.mkdir()
        self.state = self.root / ".ai-workbench"
        self.config = self.state / "workbench.json"
        self.index = self.state / "source-index.jsonl"
        self.manifest = self.state / "manifests/install.json"
        self.knowledge = self.root / "AI-Knowledge"
        self.dashboard = self.root / "AI-Dashboard"
        self.html = self.dashboard / "index.html"
        self.data = self.dashboard / "data.json"

    def note(self, name="alpha.md", text=PUBLIC + "# Alpha"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{text}\n{BODY}\nBODY_ONLY_97421\n{TOKEN}\n{self.base}\n", encoding="utf-8")
        return path

    def sources(self):
        return {
            path: digest(path) for path in self.base.rglob("*.md")
            if not path.is_symlink() and self.knowledge not in path.parents
        }

    def outputs(self):
        return snapshot(self.knowledge, self.dashboard)

    def assert_private(self, *extra):
        for path in self.outputs():
            content = path.read_text(encoding="utf-8")
            for marker in (BODY, "BODY_ONLY_97421", TOKEN, self.base.name, *extra):
                self.assertNotIn(marker, content, f"{marker} appeared in {path.name}")

    def cli(self, command, code, *args, exit_code=0):
        before = self.sources()
        result = subprocess.run(
            [sys.executable, "-I", "-S", CLI, command, "--workspace", self.root, "--json", *args],
            cwd=self.base, capture_output=True, encoding="utf-8", timeout=20,
        )
        self.assertEqual(before, self.sources())
        self.assertEqual(result.returncode, exit_code, result.stderr or result.stdout)
        self.assertEqual(result.stderr, "")
        payload = json.loads(result.stdout)
        self.assertEqual(payload["code"], code, payload)
        for field in ("status", "message"):
            self.assertIsInstance(payload[field], str)
            self.assertTrue(payload[field])
        for field in ("artifacts", "next_actions", "needs_user_input"):
            self.assertIsInstance(payload[field], list)
        self.assertIsInstance(payload["data"], dict)
        self.assertEqual(bool(payload["needs_user_input"]), exit_code == 3)
        if exit_code == 0:
            self.assertEqual(payload["status"], "ok")
        if exit_code == 3:
            self.assertEqual(payload["status"], "needs_user_input")
        self.assert_private()
        return payload

    def build(self, *args, source=None, code="AUTO_RUN_READY", exit_code=0):
        return self.cli(
            "run", code, "--validated-host", "FixtureHost/1.2.3",
            "--source", source or self.root, *args, exit_code=exit_code,
        )
