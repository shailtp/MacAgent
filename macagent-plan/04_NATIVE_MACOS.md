# Milestone 4 — native macOS specialization

## Objective
Make the product more useful than generic command generation through structured macOS tools.

## Features
- Spotlight search (`mdfind`): bounded queries, safe query construction, result limits; explain incomplete indexing. Bounded fallback scan only within approved roots.
- Duplicate detection: group by size then stream content hashes; verify before proposing moves; skip symlinks and inaccessible files. Never auto-delete.
- Downloads organizer: preview deterministic extension/type rules, handle collisions, preserve metadata, use journaled moves.
- Finder/application integration: launch/reveal through `open` or NSWorkspace; use fixed argument templates. Optional PyObjC for native APIs.
- Shortcuts: list and run explicitly selected shortcuts; classify execution as potentially side-effecting and require approval. No arbitrary generated AppleScript; only reviewed fixed templates with validated arguments.
- Network diagnostics: interface, DNS configuration and route inspection; external connectivity probes require disclosure/consent. No network reconfiguration in v1.
- Homebrew: inventory and outdated package checks; network checks opt-in. Package install/uninstall deferred or separately gated as high-risk.
- Battery and performance reports: use available native metrics; do not claim per-app energy attribution without supporting data.

## Acceptance
- Demo workflows: find screenshots, identify port owner, explain memory pressure, locate duplicate files, preview Downloads organization, reveal a file in Finder.
- TCC denial and missing Spotlight index produce graceful fallback or actionable instructions; never request blanket Full Disk Access as a default.
- Test Unicode paths, spaces, collisions, cloud placeholders, external volumes and unavailable applications. Avoid triggering cloud downloads without consent.
- Verify native behavior on real macOS and record supported OS versions.
