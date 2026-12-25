import json
import re

from support import BODY, PUBLIC, TOKEN, Workspace, read_json


class Privacy(Workspace):
    def test_only_allowed_metadata_and_visible_records(self):
        self.note(text="\ufeff---\nsensitivity: internal\ntags: [docs]\nignored: OMIT_THIS\n---\n# Visible")
        for level in ("private", "confidential", "restricted", "unspecified", ""):
            self.note(f"hidden_{level}.md", f"---\nsensitivity: {level}\n---\n# REDACTED\n[[hidden_link]]")
        self.note("missing.md", "# REDACTED")
        self.note("incomplete.md", "---\nsensitivity: public\ntitle: REDACTED")
        self.note("credential.md", PUBLIC + "# " + "sk-" + "FakeMetadataValue" * 2)
        ready = self.build()
        self.assertEqual(ready["data"]["excluded_sensitive_records"], 8)
        self.assert_private("hidden_", "REDACTED", "OMIT_THIS", "FakeMetadataValue")
        data = read_json(self.data)
        self.assertEqual([row["title"] for row in data["records"]], ["Visible"])
        self.assertEqual(data["privacy"], {
            "mode": "metadata-only", "body_embedded": False, "model_transport": "none",
            "absolute_source_paths_embedded": False, "content_access": "local-parse",
        })
        self.assertEqual(data["topics"], [{"label": "docs", "count": 1}])
        for marker in (BODY, TOKEN, "BODY_ONLY_97421", "OMIT_THIS"):
            self.assertNotIn(marker, self.index.read_text(encoding="utf-8"))
        self.note(text="---\nsensitivity: private\n---\n# Formerly visible")
        self.cli("update", "UPDATE_APPLIED")
        self.assertEqual(read_json(self.data)["records"], [])
        self.assert_private("Formerly visible", "alpha.md", "hidden_", "REDACTED", "FakeMetadataValue")

    def test_absolute_link_targets_and_metadata(self):
        self.note(text=PUBLIC + f"# Safe\n[internal]({self.base}/private.md)\n[[{self.root}/private]]")
        self.note("location.md", PUBLIC + f"# Location {self.root}/secret")
        self.note("tag.md", f"---\nsensitivity: internal\ntags: [{self.base}/folder]\n---")
        self.build()
        self.assertEqual([row["title"] for row in read_json(self.data)["records"]], ["Safe"])
        self.assertEqual(self.cli("validate", "VALIDATION_OK")["data"]["broken_links"], [])

    def test_offline_embedded_json_is_inert_and_round_trips(self):
        title = "<script>alert(1)</script>"
        tag = '<img onerror="alert(2)">'
        self.note(text=f"---\nsensitivity: public\ntitle: {title}\ntags: [{tag}]\n---")
        self.build()
        page = self.html.read_text(encoding="utf-8")
        self.assertNotIn("<img onerror", page)
        self.assertNotIn("<script>alert", page)
        self.assertEqual(page.count("<script"), 2)
        embedded = re.search(r'<script id="workbench-data" type="application/json">(.*?)</script>', page)
        self.assertIsNotNone(embedded)
        data = json.loads(embedded.group(1))
        self.assertEqual(data, read_json(self.data))
        self.assertEqual(data["records"][0]["title"], title)
        self.assertEqual(data["topics"][0]["label"], tag)
        self.assertIn('src="assets/app.js"', page)
        self.assertIn('href="assets/styles.css"', page)
        js = (self.dashboard / "assets/app.js").read_text(encoding="utf-8")
        self.assertNotRegex(js, r"innerHTML|outerHTML|document\.write|fetch\(|XMLHttpRequest")
        self.assertIn("title.textContent = record.title", js)
        for path in self.dashboard.rglob("*"):
            if path.is_file():
                self.assertNotRegex(path.read_text(encoding="utf-8"), r'''(?:src=|href=|url\()['"]?(?:https?:)?//''')

    def test_validator_relations_and_project_progress(self):
        project = "---\ntype: project\nsensitivity: public\nprogress_pct: 50\nprogress_basis: tasks\n"
        self.note(text=project + "milestone_progress: 1/2 complete\n---\n# Valid\n[[missing]] [[Twin]]")
        self.note("other.md", project + "---\n# Unknown")
        for folder in ("a", "b"):
            self.note(f"{folder}/Twin.md", PUBLIC + "# Duplicate")
        self.build()
        validation = self.cli("validate", "VALIDATION_OK")["data"]
        self.assertEqual(validation["broken_links"][0]["target"], "missing")
        self.assertEqual(validation["ambiguous_links"][0]["matches"], ["a/Twin.md", "b/Twin.md"])
        self.assertEqual(len(validation["duplicate_titles"]), 1)
        self.assertEqual(validation["invalid_progress"][0]["path"], "other.md")
        projects = {row["title"]: row["progress"] for row in read_json(self.data)["projects"]}
        self.assertEqual(projects["Valid"]["value"], 50)
        self.assertIsNone(projects["Unknown"]["value"])
