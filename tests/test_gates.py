import json
from unittest.mock import patch

from support import Workspace, read_json, snapshot
from workbench import doctor


class Gates(Workspace):
    def test_invalid_host_rejected_before_workspace_creation(self):
        self.root.rmdir()
        for host in ("darwin/25.5", "Linux/6", "Windows/10", "Host 1", "user@example.invalid"):
            with self.subTest(host=host):
                result = self.cli("run", "AUTO_RUN_FAILED", "--validated-host", host, exit_code=1)
                self.assertEqual(result["data"]["cause_code"], "VALIDATED_HOST_INVALID")
                self.assertEqual(result["data"]["failed_at"], "DISCOVER")
                self.assertFalse(self.root.exists())

    def test_prerequisites_pause_without_installation(self):
        self.assertTrue(doctor.python_runtime_info((3, 10, 0))["supported"])
        old = doctor.python_runtime_info((3, 9, 9))
        with patch.object(doctor, "python_runtime_info", return_value=old):
            result, code = doctor.diagnose(workspace=self.root, sources=[self.root])
        self.assertEqual(code, 3)
        self.assertEqual(result["code"], "PYTHON_UNSUPPORTED")
        self.assertFalse(result["data"]["installation_performed"])
        with patch.object(doctor, "probe_writable", return_value=(False, "denied")):
            result, code = doctor.diagnose(workspace=self.root, sources=[self.root])
        self.assertEqual(code, 3)
        self.assertEqual(result["code"], "WORKSPACE_NOT_WRITABLE")
        self.assertEqual(list(self.root.iterdir()), [])

    def test_vault_selection_and_resume(self):
        self.cli("init", "OBSIDIAN_VAULT_REQUIRED", "--mode", "obsidian", exit_code=3)
        for folder in ("one", "two"):
            (self.root / folder / ".obsidian").mkdir(parents=True)
        gate = self.build(code="AUTO_RUN_PAUSED", exit_code=3)
        self.assertEqual(gate["data"]["cause_code"], "MULTIPLE_VAULTS")
        self.assertFalse(self.state.exists())
        self.assertTrue(self.build("--resume", source=self.root / "one")["data"]["resumed"])
        gate = self.build(source=self.root / "two", code="AUTO_RUN_PAUSED", exit_code=3)
        self.assertEqual(gate["data"]["cause_code"], "SOURCE_SCOPE_CHANGE_REQUIRED")
        self.assertEqual(read_json(self.config)["sources"][0]["root"], str(self.root / "one"))

    def test_unknown_output_conflict(self):
        self.knowledge.mkdir()
        (self.knowledge / "original.md").write_text("Pre-existing note", encoding="utf-8")
        before = snapshot(self.root)
        gate = self.build(code="AUTO_RUN_PAUSED", exit_code=3)
        self.assertEqual(gate["data"]["cause_code"], "OUTPUT_CONFLICT")
        self.assertEqual(snapshot(self.root), before)
        self.assertFalse(self.state.exists())

    def test_output_removal_requires_both_flags_and_preserves_unknown_files(self):
        self.note()
        self.build()
        unknown = self.knowledge / "user.md"
        unknown.write_text("Keep this note", encoding="utf-8")
        before = snapshot(self.root)
        gate = self.cli("uninstall", "REMOVE_OUTPUTS_CONFIRMATION_REQUIRED", "--remove-outputs", exit_code=3)
        self.assertCountEqual(gate["needs_user_input"][0]["paths"], [str(self.knowledge), str(self.dashboard)])
        self.assertEqual(snapshot(self.root), before)
        self.cli("uninstall", "UNINSTALLED", "--remove-outputs", "--confirm-remove-outputs")
        self.assertFalse(self.dashboard.exists())
        self.assertEqual(set(self.outputs()), {self.knowledge / "user.md"})
        self.assertEqual(unknown.read_text(encoding="utf-8"), "Keep this note")

    def test_unverified_ownership_blocks_uninstall(self):
        self.build()
        manifest = read_json(self.manifest)
        manifest["product"] = "unrelated"
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        before = snapshot(self.root)
        self.cli("uninstall", "UNINSTALL_OWNERSHIP_MISMATCH", exit_code=1)
        self.assertEqual(snapshot(self.root), before)

    def test_source_symlinks_are_excluded(self):
        external = self.base / "external"
        external.mkdir()
        other = external / "outside.md"
        other.write_text("---\nsensitivity: public\n---\n# ExternalOnly", encoding="utf-8")
        (self.root / "link.md").symlink_to(other)
        (self.root / "linked").symlink_to(external, target_is_directory=True)
        self.note()
        self.build()
        self.assertEqual(read_json(self.data)["summary"]["files_total"], 1)
        self.assertNotIn("ExternalOnly", self.index.read_text(encoding="utf-8"))
        self.assert_private("ExternalOnly", "outside.md", "link.md")

    def test_nested_output_symlink_blocks_writes(self):
        self.build()
        self.note()
        outside = self.base / "elsewhere"
        outside.mkdir()
        assets = self.dashboard / "assets"
        assets.rename(self.dashboard / "preserved")
        assets.symlink_to(outside, target_is_directory=True)
        before = snapshot(self.base)
        self.cli("update", "UPDATE_FAILED", exit_code=1)
        self.cli("render", "RENDER_FAILED", exit_code=1)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(snapshot(self.base), before)

    def test_symlinked_state_file_blocks_write(self):
        self.build()
        note = self.note()
        state = self.state / "state.json"
        state.unlink()
        state.symlink_to(note)
        self.cli("scan", "SCAN_FAILED", exit_code=1)
        self.build(code="AUTO_RUN_FAILED", exit_code=1)

    def test_config_cannot_redirect_outputs(self):
        for path in (self.root / "source.json", self.root / ".." / "outside.json"):
            self.cli("init", "UNSAFE_CONFIG_PATH", "--config", path, exit_code=1)
            self.assertFalse(path.exists())
        self.build()
        config = read_json(self.config)
        config["paths"]["knowledge"] = str(self.root)
        self.config.write_text(json.dumps(config), encoding="utf-8")
        before = snapshot(self.root)
        self.cli("build", "BUILD_FAILED", exit_code=1)
        self.cli("uninstall", "UNINSTALL_MANIFEST_INVALID", exit_code=1)
        self.assertEqual(snapshot(self.root), before)

    def test_manifest_cannot_remove_source_directories(self):
        self.build()
        empty = self.root / "empty"
        empty.mkdir()
        manifest = read_json(self.manifest)
        manifest["generated_dirs"].append(".ai-workbench/../empty")
        self.manifest.write_text(json.dumps(manifest), encoding="utf-8")
        self.cli("uninstall", "UNINSTALLED")
        self.assertTrue(empty.is_dir())
