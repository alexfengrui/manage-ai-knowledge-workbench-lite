import argparse
from http.client import HTTPConnection
import json
import threading
import unittest
from unittest.mock import patch

from support import RUNTIME, Workspace, digest, read_json
from workbench import __version__, orchestrator
from workbench.lite_cli import build_parser
from workbench.server import create_server


class Package(unittest.TestCase):
    def test_runtime_manifest(self):
        manifest = read_json(RUNTIME / "runtime-manifest.json")
        self.assertEqual(manifest["package_version"], "1.0.3")
        self.assertEqual(manifest["runtime_version"], __version__)
        self.assertEqual(manifest["variant"], "lite")
        modules = RUNTIME / "workbench"
        actual = {p.relative_to(modules).as_posix(): digest(p) for p in modules.rglob("*.py")}
        self.assertEqual(actual, manifest["files"])

    def test_only_lite_commands_registered(self):
        parser = build_parser()
        commands = next(a.choices for a in parser._actions if isinstance(a, argparse._SubParsersAction))
        self.assertEqual(set(commands), {
            "doctor", "init", "run", "scan", "build", "validate", "render", "update",
            "status", "uninstall", "lint",
        })
        options = commands["update"]._option_string_actions
        self.assertNotIn("--validated-host", options)
        self.assertNotIn("--source", options)


class Loopback(Workspace):
    def test_ephemeral_server_closes_on_success_and_failure(self):
        self.build()
        config = read_json(self.config)
        for success in (True, False):
            if not success:
                self.data.unlink()
            server = create_server(dashboard=self.dashboard, host="127.0.0.1", port=0, instance_id="test")
            self.addCleanup(server.server_close)
            with patch.object(orchestrator, "create_server", return_value=server) as create:
                with patch.object(orchestrator.uuid, "uuid4", return_value="test"):
                    result, code = orchestrator.verify_loopback(config)
            create.assert_called_once_with(
                dashboard=self.dashboard, host="127.0.0.1", port=0, instance_id="test",
            )
            self.assertEqual(server.fileno(), -1)
            self.assertEqual(code, 0 if success else 1)
            self.assertEqual(result["code"], "LOOPBACK_VERIFIED" if success else "LOOPBACK_VERIFY_FAILED")

    def test_read_only_routes(self):
        with self.assertRaises(ValueError):
            create_server(dashboard=self.dashboard, host="0.0.0.0", port=0, instance_id="test")
        self.note()
        self.build()
        with create_server(dashboard=self.dashboard, host="127.0.0.1", port=0, instance_id="test") as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,))
            thread.start()
            try:
                for method, route, expected in (
                    ("GET", "/", 200), ("GET", "/api/data", 200),
                    ("GET", "/alpha.md", 404), ("POST", "/api/data", 405),
                ):
                    connection = HTTPConnection(*server.server_address, timeout=2)
                    try:
                        connection.request(method, route)
                        reply = connection.getresponse()
                        self.assertEqual(reply.status, expected)
                        self.assertEqual(reply.getheader("Cache-Control"), "no-store")
                        content = reply.read()
                        if expected == 200 and route == "/api/data":
                            self.assertEqual(json.loads(content), read_json(self.data))
                        elif expected == 200:
                            self.assertEqual(content, self.html.read_bytes())
                    finally:
                        connection.close()
            finally:
                server.shutdown()
                thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
