# Milestone 1 real-device smoke test

**Run on December 7, 2026** on an Apple Silicon Mac. The host reported macOS `27.2.1`, build `26B131`, and `arm64` via `sw_vers` and `uname -m`. The checks ran in the workspace's existing execution sandbox with Python 3.12 and the current user's permissions.

The package wheel was built offline with the available setuptools, then installed without dependencies into a temporary directory. Wheel metadata contained the `macagent` console entry point. The `doctor` and `diagnose` report functions were invoked from an unrelated temporary working directory using the installed wheel. Both returned `partial`. The Typer console entry point itself could not be exercised because Typer was unavailable locally.

| Check | Real-device result |
| --- | --- |
| System version and architecture | Passed |
| VM page counts | Passed |
| Physical memory | `permission_denied` from `sysctl` |
| Process snapshot | `permission_denied` when launching `ps` |
| Root filesystem | Passed |
| Battery | Passed |
| Visible TCP listeners | Passed |
| Local network state | `unavailable` because `scutil` could not access macOS network state |
| Local Homebrew inventory | Passed |
| Doctor prerequisites and provider detection | All nine native executables detected. Ollama detected on disk. |

The smoke test did not use elevated privileges or contact a model or external network. It recorded check outcomes instead of package lists, PIDs, or listeners. A second run of the native snapshot using the locally available Pydantic 2.14.3 produced a nine-check partial report.

Intel is covered by fixtures only. Native success for the three restricted probes remains unverified in an unrestricted terminal. No release support range has been assigned to older macOS versions.
