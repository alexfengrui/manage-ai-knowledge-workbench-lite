import json
import os
from unittest.mock import patch

from support import PUBLIC, Workspace, read_json, snapshot
from workbench import updater


class Lifecycle(Workspace):
    def test_obsidian_incremental_lifecycle(self):
        (self.root / ".obsidian").mkdir()
        self.note(".obsidian/ignored.md")
        self.note(".git/ignored.md")
        self.note("node_modules/ignored.md")
        first = self.note(text=PUBLIC + "# Alpha\n[[Beta]] #inline")
        old = self.note("Beta.md", PUBLIC + "# Beta")
        self.note("nested/keep.md", PUBLIC + "# Keep")
        ready = self.build()
        self.assertIn(str(self.html), ready["artifacts"])
        self.assertIn(str(self.knowledge), ready["artifacts"])
        self.assertEqual(set(self.root.iterdir()), {
            self.state, self.knowledge, self.dashboard, self.root / ".obsidian",
            self.root / ".git", self.root / "node_modules", self.root / "nested", first, old,
        })
        report = ready["data"]
        self.assertEqual(report["validated_host"], "FixtureHost/1.2.3")
        self.assertEqual(report["changes"]["changed_total"], 3)
        self.assertTrue(report["service_verified"])
        self.assertFalse(report["service_persisted"])
        self.assertEqual(report["update_mode"], "manual")
        self.assertEqual(report["privacy_mode"], "metadata-only")
        self.assertEqual(report["model_transport"], "none")
        self.assertFalse(report["dashboard_body_embedded"])
        self.assertEqual(report["report_contract"]["source_roots"], [str(self.root)])
        self.assertFalse(report["report_contract"]["derived_directories_are_inputs"])
        self.assertEqual(len(list(self.knowledge.rglob("*.md"))), 8)
        self.assertTrue(self.manifest.is_file())
        self.assertEqual(read_json(self.data)["topics"], [{"count": 1, "label": "inline"}])
        self.assertEqual(len(self.index.read_text(encoding="utf-8").splitlines()), 3)

        before = snapshot(self.root)
        status = self.cli("status", "STATUS_OK")["data"]
        self.assertEqual(status["config"]["mode"], "obsidian")
        self.assertEqual(status["state"]["stage"], "READY")
        self.assertEqual(status["service"]["status"], "stopped")
        self.assertFalse(status["watch"]["persistent"])
        self.assertFalse(status["background"]["installed"])
        doctor = self.cli("doctor", "DOCTOR_OK", "--source", self.root)["data"]
        self.assertEqual(doctor["obsidian"]["vault_count"], 1)
        self.assertFalse(doctor["installation_performed"])
        self.assertEqual(doctor["server"]["host"], "127.0.0.1")
        self.assertEqual(before, snapshot(self.root))
        validation = self.cli("validate", "VALIDATION_OK")["data"]
        self.assertEqual(validation["summary"]["edges_total"], 1)
        self.assertEqual(validation["edges"][0]["to"], "Beta.md")
        self.assertTrue(validation["non_destructive"])

        old.unlink()
        self.note("new.md", PUBLIC + "# New")
        self.note(text=PUBLIC + "# Edited\n[link](new.md)")
        before = snapshot(self.root)
        gate = self.cli("update", "UPDATE_BATCH_LIMIT", "--max-batch", "2", exit_code=3)
        self.assertEqual(gate["needs_user_input"][0]["detected"], 3)
        self.assertEqual(before, snapshot(self.root))
        update = self.cli("update", "UPDATE_APPLIED")["data"]
        self.assertEqual(update["changes"], gate["data"]["changes"])
        self.assertEqual(update["changes"]["unchanged"], 1)
        for kind, name in (("modified", first.name), ("deleted", old.name), ("added", "new.md")):
            self.assertEqual(update["changes"][kind], [{"source_id": "source-1", "path": name}])
        self.assertEqual(update["model_calls"], 0)
        self.assertEqual(update["semantic_tasks_queued"], 0)
        self.assertTrue(update["dashboard_validated"])
        data = read_json(self.data)
        self.assertEqual({row["title"] for row in data["records"]}, {"Edited", "New", "Keep"})
        self.assertEqual(data["relations"][0]["to"], "new.md")
        self.assertNotIn("Beta.md", self.html.read_text(encoding="utf-8"))

        outputs = self.outputs()
        index = self.index.read_bytes()
        os.utime(first, (100, 100))
        for _ in range(2):
            unchanged = self.cli("update", "UPDATE_NO_CHANGES")["data"]
            self.assertEqual(unchanged["changes"]["changed_total"], 0)
            self.assertEqual(unchanged["generated_files_rewritten"], 0)
            self.assertEqual(outputs, self.outputs())
            self.assertEqual(index, self.index.read_bytes())
        self.cli("status", "STATUS_OK")
        uninstall = self.cli("uninstall", "UNINSTALLED")
        self.assertCountEqual(uninstall["data"]["preserved"], [str(self.knowledge), str(self.dashboard)])
        self.assertFalse(self.state.exists())
        self.cli("status", "NOT_INITIALIZED", exit_code=1)
        self.assertEqual(outputs, self.outputs())
        self.cli("uninstall", "NOT_INSTALLED")

    def test_plain_missing_workspace_and_safe_uninstall(self):
        self.root.rmdir()
        self.build()
        status = self.cli("status", "STATUS_OK")["data"]
        self.assertEqual(status["config"]["mode"], "markdown")
        self.assertEqual(read_json(self.data)["records"], [])
        outputs = self.outputs()
        self.cli("uninstall", "UNINSTALLED")
        self.cli("status", "NOT_INITIALIZED", exit_code=1)
        self.assertEqual(outputs, self.outputs())

    def test_individual_commands_and_custom_config(self):
        self.note()
        args = ("--config", self.state / "custom.json")
        self.cli("init", "INITIALIZED", *args)
        before = snapshot(self.root)
        self.cli("init", "ALREADY_INITIALIZED", *args)
        self.assertEqual(before, snapshot(self.root))
        for command in ("update", "validate", "render"):
            self.cli(command, "INDEX_NOT_FOUND", *args, exit_code=1)
        self.cli("scan", "SCAN_OK", *args)
        self.cli("build", "BUILD_OK", *args)
        self.cli("validate", "VALIDATION_OK", *args)
        checks = self.cli("render", "RENDER_OK", *args)["data"]
        self.assertEqual(checks["remote_markers"], [])
        self.assertEqual(checks["absolute_source_paths"], [])
        self.assertTrue(checks["passed"])
        self.cli("uninstall", "UNINSTALLED", *args)

    def test_move_detection_and_scan_budget(self):
        note = self.note()
        self.build()
        note.rename(self.root / "renamed.md")
        changes = self.cli("update", "UPDATE_APPLIED")["data"]["changes"]
        self.assertEqual(changes["changed_total"], 1)
        self.assertEqual(changes["moved"][0]["from"], "alpha.md")
        self.assertEqual(changes["moved"][0]["to"], "renamed.md")
        config = read_json(self.config)
        config["scan"]["max_files"] = 1
        self.config.write_text(json.dumps(config), encoding="utf-8")
        self.note("extra.md")
        before = snapshot(self.root)
        self.cli("scan", "SCAN_FILE_LIMIT", exit_code=3)
        self.cli("update", "UPDATE_SCAN_FILE_LIMIT", exit_code=3)
        self.assertEqual(before, snapshot(self.root))

    def test_failed_update_can_be_retried(self):
        self.build()
        self.note()
        baseline = self.index.read_bytes()
        with patch.object(updater, "render_dashboard", side_effect=OSError("synthetic failure")):
            result, code = updater.incremental_update(workspace=self.root, requested_config=None)
        self.assertEqual(code, 1)
        self.assertEqual(result["code"], "UPDATE_FAILED")
        self.assertEqual(self.index.read_bytes(), baseline)
        self.cli("update", "UPDATE_APPLIED")
        self.assertEqual(read_json(self.data)["records"][0]["title"], "Alpha")
