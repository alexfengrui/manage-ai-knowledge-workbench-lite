# Lite runtime contract

The host must be able to read and write authorized local paths, execute Python, return stdout/stderr/exit codes, continue a tool loop, and request user confirmation for gated actions.

Available commands are `doctor`, `init`, `run`, `scan`, `build`, `validate`, `lint`, `render`, `update`, `status`, and `uninstall`. Default uninstall removes only owned runtime state and preserves source notes plus derived knowledge/HTML. Removing derived outputs requires the separate `--remove-outputs --confirm-remove-outputs` gate. Commands for watching, background scheduling, semantic/model work, persistent serving, and stop are absent.

After initialization, `python3 scripts/workbench.py lint --workspace <workspace> --check --json` scans the configured sources in memory. Plain `lint` reports findings with exit 0. With `--check`, findings return `LINT_CHECK_FAILED` and exit 1. Operational errors return `LINT_FAILED` and exit 1. A file-limit gate returns 3. A successful scan returns `LINT_OK`.

Only visible Markdown notes participate. The report counts unresolved link occurrences by source note, isolated notes without a resolved connection to another note, case-insensitive duplicate title groups, duplicate slug groups and notes missing nonempty frontmatter tags. Slugs use frontmatter `slug` or the filename stem, with Unicode normalization, case folding and separator runs collapsed to hyphens. Inline tags remain searchable. The report identifies notes by source ID and relative path.

Inline Markdown destinations resolve relative to the note. Wikilinks use a unique basename or a qualified vault or relative path. The parser handles extensionless and `.md` targets, aliases, fragments and percent encoding. It skips external URLs, absolute paths, attachments and code examples. Ambiguous links remain a separate `validate` diagnostic.

Each command returns JSON containing `status`, `code`, `message`, `artifacts`, `next_actions`, `needs_user_input`, and `data`. Treat `needs_user_input` as a gate rather than a generic failure.
