import json
import re

from support import BODY, PUBLIC, TOKEN, Workspace, read_json, snapshot
from workbench.markdown import parse_markdown
from workbench.validator import lint_records, validate_records


TAGGED = "---\nsensitivity: internal\ntags:\n  - blue\n---\n"


class Rules(Workspace):
    def record(self, path, text, source="one"):
        return {
            **parse_markdown(self.note(path, text)),
            "source_id": source, "kind": "markdown", "path": path, "sensitivity": "public",
        }

    def test_qualified_paths_aliases_queries_and_fragments(self):
        start = self.record("folder/Start.md", TAGGED + """
[[Other Note#Part|label]] [[docs/Other Note.md]] ![[../docs/Other Note]]
[label](../docs/Other%20Note.md?view=1#Part "caption")
[label](<../docs/Other Note.md>) [label](../docs/Other%20Note)
[[wrong/Other Note]] [label](Other%20Note.md) [label](../../docs/Other%20Note.md)
""")
        other = self.record("docs/Other Note.md", TAGGED)
        result = validate_records([start, other])
        self.assertEqual(len(result["edges"]), 6)
        self.assertEqual(len(result["broken_links"]), 3)
        self.assertEqual(result["orphan_notes"], [])
        self.assertEqual(start["tags"], ["blue"])

    def test_ignore_non_note_links_and_examples(self):
        row = self.record("A.md", TAGGED + r"""
[remote](https://example.invalid/a.md) [remote](//example.invalid/b)
[mail](mailto:example) [here](#part) [[#heading]] ![[asset.png]]
![image](missing.md) [asset](missing.pdf) [[/absolute/path]] [bad](http://[)
\[[escaped]] \[escaped](example.md) `[[example]]`
~~~md
# Fake title
[[ignored]] #ignored
~~~
```
[example](missing.md)
```
""")
        self.assertEqual(row["links"], [])
        self.assertEqual(row["title"], "A")
        self.assertEqual(row["tags"], ["blue"])

    def test_order_self_links_ambiguity_and_source_isolation(self):
        rows = [
            self.record("a/One.md", PUBLIC + "# Same\n[[./One]]"),
            self.record("b/ONE.md", PUBLIC + "# SAME\n[[One]]"),
            self.record("C.md", TAGGED + "[[One]]", source="two"),
        ]
        report = lint_records(rows)
        self.assertEqual(report, lint_records(rows[::-1]))
        self.assertEqual(report["summary"], {
            "notes_checked": 3, "issues_total": 8, "broken_links": 1,
            "orphan_notes": 3, "duplicate_titles": 1, "duplicate_slugs": 1,
            "missing_frontmatter_tags": 2,
        })
        self.assertEqual(report["broken_links"], [{"source_id": "two", "path": "C.md", "count": 1}])

    def test_frontmatter_tags_and_normalized_slugs(self):
        rows = [
            self.record("First.md", "\ufeff---\nsensitivity: public\nslug: Blue_Sky\ntags: []\n---\n#inline"),
            self.record("blue sky.md", TAGGED),
            self.record("Other.md", "---\nsensitivity: public\ntags: [' ']\n---"),
            self.record("Fourth.md", "---\nsensitivity: public\ntags: green\n---"),
        ]
        report = lint_records(rows)
        self.assertEqual([r["path"] for r in report["missing_frontmatter_tags"]], ["First.md", "Other.md"])
        self.assertEqual([r["path"] for r in report["duplicate_slugs"][0]], ["First.md", "blue sky.md"])
        self.assertNotIn("Blue_Sky", json.dumps(rows))


class LintCLI(Workspace):
    def test_clean_then_dirty_read_only_and_deterministic(self):
        self.cli("init", "INITIALIZED")
        self.assertEqual(self.cli("lint", "LINT_OK", "--check")["data"]["summary"]["notes_checked"], 0)
        self.note("a.md", TAGGED + "[[b]]")
        self.note("b.md", TAGGED)
        self.build()
        self.cli("lint", "LINT_OK", "--check", "--config", self.config)
        self.note("b.md", PUBLIC + "# OMIT_TITLE\n[[OMIT_TARGET]] [label](OMIT_TARGET.md)")
        self.note("hidden.md", "---\nsensitivity: private\n---\n[[OMIT_TARGET]]")
        self.note("unknown.md", "# OMIT_TITLE")
        self.note("secret.md", PUBLIC + "# " + TOKEN)
        before = snapshot(self.root)
        plain = self.cli("lint", "LINT_OK")
        checked = self.cli("lint", "LINT_CHECK_FAILED", "--check", exit_code=1)
        self.assertEqual(plain["data"], checked["data"])
        self.assertEqual(plain, self.cli("lint", "LINT_OK"))
        self.assertEqual(checked["data"]["summary"]["issues_total"], 3)
        self.assertEqual(checked["data"]["summary"]["notes_checked"], 2)
        self.assertEqual(checked["data"]["broken_links"][0]["count"], 2)
        self.assertEqual(before, snapshot(self.root))
        for marker in (BODY, TOKEN, str(self.base), "hidden", "unknown", "secret", "OMIT_"):
            self.assertNotIn(marker, json.dumps([plain, checked]))

    def test_operational_errors_and_limit(self):
        failed = self.cli("lint", "LINT_FAILED", "--check", exit_code=1)
        self.assertNotIn(str(self.base), json.dumps(failed))
        self.cli("init", "INITIALIZED")
        self.note("a.md")
        self.note("b.md")
        config = read_json(self.config)
        config["scan"] = {"max_files": 1}
        self.config.write_text(json.dumps(config), encoding="utf-8")
        self.cli("lint", "SCAN_FILE_LIMIT", exit_code=3)

    def test_dashboard_health_escaping_and_refresh(self):
        status = '</script><svg onload="alert(3)">'
        self.note("a&b.md", f"---\nsensitivity: public\nstatus: {status}\ntags: [blue]\n---\n"
                  "[[OMIT_TARGET]] [text](OMIT_TARGET.md)")
        self.note("hidden.md", "---\nsensitivity: private\nstatus: HIDDEN\n---\n[[hidden]]")
        self.build()
        data = read_json(self.data)
        self.assertEqual(data["records"][0]["status"], status)
        self.assertEqual(data["broken_links"], self.cli("lint", "LINT_OK")["data"]["broken_links"])
        self.assertEqual(data["broken_links"], [{"source_id": "source-1", "path": "a&b.md", "count": 2}])
        page = self.html.read_text(encoding="utf-8")
        for marker in (status, "OMIT_TARGET", "HIDDEN", "hidden.md"):
            self.assertNotIn(marker, page)
        embedded = re.search(r'<script id="workbench-data" type="application/json">(.*?)</script>', page)
        self.assertEqual(json.loads(embedded[1]), data)
        for control in ("tag-filter", "status-filter", "broken-links", "result-count"):
            self.assertIn(f'id="{control}"', page)
        self.assertIn("connect-src 'none'", page)
        self.note("OMIT_TARGET.md", TAGGED)
        self.cli("update", "UPDATE_APPLIED")
        self.assertEqual(read_json(self.data)["broken_links"], [])
