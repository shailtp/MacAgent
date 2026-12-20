# Release procedure for v0.1.0

The MIT license was selected by the project owner. Release assets are staged locally.
Publication and the release tag require the maintainer's approval after the release gates pass.

1. Run all locked development checks and the offline evaluation. Confirm the macOS CI workflow.
2. Run `uv audit --locked` with network access and review findings, including build
   dependencies and optional Trash dependencies. Resolve critical findings before release.
3. Build with `uv build`. Verify the wheel in a clean environment against the runtime lock.
   Confirm clean uninstall and retained data as described in the quickstart.
4. Verify the exact staged artifacts against `dist/SHA256SUMS`. The formula references
   these specific archives. If an artifact is rebuilt, update and recheck its formula checksum.
5. After explicit publication authorization, commit the source, annotate the `v0.1.0`
   tag at the reviewed commit, and upload the staged source archive, wheel and checksum
   file to the corresponding GitHub release.
6. Copy `Formula/macagent.rb` into the maintainer's Homebrew tap
   (`shailtp/homebrew-macagent`) and verify installation and uninstall on an appropriate Mac.
   The versioned release URLs must resolve to the exact staged artifacts.

The tap formula targets Python 3.13, with separately hashed macOS arm64 and Intel
pydantic-core wheels. It stages all 18 default runtime dependency wheels from the lock
and installs them offline with uv, plus the release wheel. This avoids source builds
of the Rust extension. Trash remains an optional separate installation path.
The installed CLI has no post-install hook or model/credential setup.

Homebrew's normal formula layout and resource checks are described in its
[language-specific formula documentation](https://docs.brew.sh/Language-Specific-Formulae).
