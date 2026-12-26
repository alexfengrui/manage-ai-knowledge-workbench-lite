"""Metadata-only link, provenance, sensitivity, and progress validation."""

from __future__ import annotations

from collections import Counter
import posixpath
from pathlib import PurePosixPath
from typing import Any

from .builder import visible_records


def _indexes(records: list[dict[str, Any]]) -> dict[str, dict[Any, list[tuple[str, str]]]]:
    by_rel: dict[tuple[str, str], list[tuple[str, str]]] = {}
    by_no_suffix: dict[tuple[str, str], list[tuple[str, str]]] = {}
    by_stem: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for record in records:
        if record.get("kind") != "markdown":
            continue
        source_id = str(record["source_id"])
        relative = str(record["path"])
        key = (source_id, relative)
        by_rel.setdefault((source_id, relative.casefold()), []).append(key)
        no_suffix = str(PurePosixPath(relative).with_suffix(""))
        by_no_suffix.setdefault((source_id, no_suffix.casefold()), []).append(key)
        by_stem.setdefault((source_id, PurePosixPath(relative).stem.casefold()), []).append(key)
    return {"by_rel": by_rel, "by_no_suffix": by_no_suffix, "by_stem": by_stem}


def _resolve_link(
    record: dict[str, Any], link: dict[str, str], indexes: dict[str, dict[Any, list[tuple[str, str]]]]
) -> list[tuple[str, str]]:
    source_id = str(record["source_id"])
    source_path = PurePosixPath(str(record["path"]))
    raw = str(link["target"]).replace("\\", "/")
    if link["kind"] == "wikilink" and "/" not in raw:
        stem = raw[:-3] if raw.lower().endswith(".md") else raw
        return sorted(indexes["by_stem"].get((source_id, stem.casefold()), []))

    # A qualified path must never fall back to an unrelated basename.
    paths = [str(source_path.parent / raw)]
    if link["kind"] == "wikilink" and not raw.startswith(("./", "../")):
        paths.insert(0, raw)
    index = indexes["by_rel" if raw.lower().endswith(".md") else "by_no_suffix"]
    for path in paths:
        key = (source_id, posixpath.normpath(path).casefold())
        if key in index:
            return sorted(index[key])
    return []


def validate_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    all_markdown_records = [record for record in records if record.get("kind") == "markdown"]
    # Detailed diagnostics are user-facing derived data. Never echo paths,
    # titles, tags, or link targets from records already classified sensitive.
    markdown_records = [record for record in all_markdown_records if not record.get("sensitive")]
    indexes = _indexes(markdown_records)
    broken_links: list[dict[str, str]] = []
    ambiguous_links: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    connected: set[tuple[str, str]] = set()

    for record in markdown_records:
        source_key = (str(record["source_id"]), str(record["path"]))
        for link in record.get("links", []):
            matches = _resolve_link(record, link, indexes)
            if not matches:
                broken_links.append(
                    {
                        "source_id": source_key[0],
                        "path": source_key[1],
                        "target": str(link["target"]),
                    }
                )
            elif len(matches) > 1:
                ambiguous_links.append(
                    {
                        "source_id": source_key[0],
                        "path": source_key[1],
                        "target": str(link["target"]),
                        "matches": [match[1] for match in matches],
                    }
                )
            else:
                target = matches[0]
                edges.append(
                    {
                        "source_id": source_key[0],
                        "from": source_key[1],
                        "to": target[1],
                    }
                )
                if source_key != target:
                    connected.update((source_key, target))

    titles: dict[str, list[dict[str, str]]] = {}
    for record in markdown_records:
        title = str(record.get("title", "")).strip()
        if title:
            titles.setdefault(title.casefold(), []).append(
                {"source_id": str(record["source_id"]), "path": str(record["path"]), "title": title}
            )
    duplicate_titles = [values for values in titles.values() if len(values) > 1]
    orphan_notes = [
        {"source_id": str(record["source_id"]), "path": str(record["path"])}
        for record in markdown_records
        if (str(record["source_id"]), str(record["path"])) not in connected
    ]
    missing_sensitivity = [
        {"source_id": str(record["source_id"]), "path": str(record["path"])}
        for record in markdown_records
        if not record.get("sensitivity")
    ]
    missing_sensitivity_total = sum(1 for record in all_markdown_records if not record.get("sensitivity"))
    missing_authority = [
        {"source_id": str(record["source_id"]), "path": str(record["path"])}
        for record in markdown_records
        if not record.get("properties", {}).get("authority")
    ]
    invalid_progress = [
        {"source_id": str(record["source_id"]), "path": str(record["path"])}
        for record in markdown_records
        if str(record.get("properties", {}).get("type", "")).lower() == "project"
        and record.get("progress", {}).get("status") != "known"
    ]
    parse_skipped = [
        {"source_id": str(record["source_id"]), "path": str(record["path"])}
        for record in markdown_records
        if record.get("parse_skipped")
    ]
    result = {
        "summary": {
            "files_total": len(records),
            "markdown_total": len(all_markdown_records),
            "sensitive_total": sum(1 for record in records if record.get("sensitive")),
            "details_redacted_sensitive": len(all_markdown_records) - len(markdown_records),
            "missing_sensitivity_total": missing_sensitivity_total,
            "edges_total": len(edges),
            "issues_total": (
                len(broken_links)
                + len(ambiguous_links)
                + len(duplicate_titles)
                + missing_sensitivity_total
                + len(missing_authority)
                + len(invalid_progress)
                + len(parse_skipped)
            ),
        },
        "broken_links": broken_links,
        "ambiguous_links": ambiguous_links,
        "duplicate_titles": duplicate_titles,
        "orphan_notes": orphan_notes,
        "missing_sensitivity": missing_sensitivity,
        "missing_authority": missing_authority,
        "invalid_progress": invalid_progress,
        "parse_skipped": parse_skipped,
        "edges": edges,
        "non_destructive": True,
    }
    return result


def broken_link_counts(validation: dict[str, Any]) -> list[dict[str, Any]]:
    counts = Counter((item["source_id"], item["path"]) for item in validation["broken_links"])
    return [
        {"source_id": source_id, "path": path, "count": count}
        for (source_id, path), count in sorted(counts.items())
    ]


def lint_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Project only relative source references, never targets or free-form metadata."""
    notes = sorted(
        (row for row in visible_records(records) if row["kind"] == "markdown"),
        key=lambda row: (row["source_id"], row["path"]),
    )
    validation = validate_records(notes)

    def reference(row: dict[str, Any]) -> dict[str, str]:
        return {"source_id": row["source_id"], "path": row["path"]}

    slugs: dict[str, list[dict[str, str]]] = {}
    for note in notes:
        if note.get("slug_digest"):
            slugs.setdefault(note["slug_digest"], []).append(reference(note))
    findings = {
        "broken_links": broken_link_counts(validation),
        "orphan_notes": validation["orphan_notes"],
        "duplicate_titles": [
            [reference(row) for row in group] for group in validation["duplicate_titles"]
        ],
        "duplicate_slugs": [group for group in slugs.values() if len(group) > 1],
        "missing_frontmatter_tags": [
            reference(note) for note in notes if not note.get("has_frontmatter_tags")
        ],
    }
    counts = {rule: len(items) for rule, items in findings.items()}
    counts["broken_links"] = len(validation["broken_links"])
    return {
        "summary": {"notes_checked": len(notes), "issues_total": sum(counts.values()), **counts},
        **findings,
    }


def markdown_report(result: dict[str, Any]) -> str:
    summary = result["summary"]
    lines = [
        "# Knowledge Quality Report",
        "",
        "> This report is derived from local metadata and links. It does not delete, merge, rename, or rewrite source views.",
        "",
        f"- Files: {summary['files_total']}",
        f"- Markdown notes: {summary['markdown_total']}",
        f"- Sensitive or unknown-sensitivity records: {summary['sensitive_total']}",
        f"- Resolved link edges: {summary['edges_total']}",
        f"- Validation issues: {summary['issues_total']}",
        "",
    ]
    sections = (
        ("Broken links", result["broken_links"]),
        ("Ambiguous links", result["ambiguous_links"]),
        ("Duplicate titles", result["duplicate_titles"]),
        ("Orphan notes", result["orphan_notes"]),
        ("Missing sensitivity", result["missing_sensitivity"]),
        ("Missing authority", result["missing_authority"]),
        ("Unknown project progress", result["invalid_progress"]),
        ("Parse skipped", result["parse_skipped"]),
    )
    for title, items in sections:
        lines.extend([f"## {title}", ""])
        if not items:
            lines.append("- None")
        else:
            for item in items:
                lines.append(f"- `{str(item)[:500]}`")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
