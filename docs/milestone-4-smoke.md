# Milestone 4 real-device smoke test

On December 17, 2026, the host reported macOS `27.2.1` (build `26B131`) and `arm64`. The CLI ran using the dependency-complete Python 3.13 environment installed by the user for Milestone 3. This establishes observed behavior on that configuration. Intel and older macOS versions were not exercised in this run.

| Feature | Result |
| --- | --- |
| Spotlight and fallback | Real `mdfind` returned unavailable in the sandbox. The bounded fallback located a Unicode filename in a temporary fixture directory. |
| Duplicate detection | Two files with equal content produced one verified SHA-256 group. |
| Organizer | Preview proposed two moves without creating the destination directory or changing the files. Fixture tests verified metadata preservation and conflict-safe journaled moves. |
| Port lookup | Native `lsof` returned one visible owner for TCP port 11434. Personal process details were omitted from this record. |
| Network | Interface enumeration succeeded. DNS and default-route evidence were unavailable. No external connectivity probe ran. |
| Performance | The system-wide free-memory query returned a percentage. The kernel pressure level query was unavailable. |
| Homebrew | Local inventory and installed Ruby preflight succeeded. Homebrew reported version 7.0.21. Outdated checks were mocked and no network request ran. |
| Finder and app launch | Validated dry-run previews for a temporary file and a locally installed app. Approved native commands exercised by fixtures with a mock executor. Visible Finder selection and actual application launch remain unverified. |
| Shortcuts | Native help reported identifier listing and run support. The list and approved execution were tested with mocked responses. No personal shortcuts were run. |

External volumes are refused within the existing same-volume policy. The tests cover unavailable applications, prohibited symlinks, recognizable cloud placeholders, permission denial, changed shortcut identities, and collision-safe moves. More macOS versions, actual Spotlight indexing, live GUI/Shortcuts effects, and opt-in network checks remain to be validated in an appropriate interactive session.
