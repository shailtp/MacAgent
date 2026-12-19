import os
import subprocess
from pathlib import Path

from macagent.shell.zsh import SCRIPT


def test_zsh_script_is_idempotent_and_preserves_arguments_cwd_exit_status(tmp_path: Path) -> None:
    startup = tmp_path / ".zshrc"
    startup.write_text("# user startup fixture\n")
    script = tmp_path / "macagent.zsh"
    script.write_text(SCRIPT)
    executable = tmp_path / "macagent"
    executable.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@"\nexit 7\n')
    executable.chmod(0o700)
    result = subprocess.run(  # noqa: S603 -- fixed zsh command using only disposable fixtures
        [
            "/bin/zsh",
            "-f",
            "-c",
            'source "$1"; source "$1"; ma "one two" "--flag"; result=$?; '
            'print -r -- "exit=$result"',
            "zsh",
            str(script),
        ],
        cwd=tmp_path,
        env={"PATH": str(tmp_path) + os.pathsep + "/usr/bin:/bin", "ZDOTDIR": str(tmp_path)},
        text=True,
        capture_output=True,
        check=False,
        timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [str(tmp_path.resolve()), "one two", "--flag", "exit=7"]
    assert startup.read_text() == "# user startup fixture\n"


def test_zsh_completion_registration_is_idempotent(tmp_path: Path) -> None:
    script = tmp_path / "integration.zsh"
    script.write_text(SCRIPT)
    result = subprocess.run(  # noqa: S603 -- fixed zsh fixture invocation
        [
            "/bin/zsh",
            "-f",
            "-c",
            "typeset -A bindings; function compdef() { bindings[$2]=$1; }; "
            'source "$1"; source "$1"; '
            'print -r -- "${bindings[macagent]} ${bindings[ma]} ${#bindings}"; '
            'function compadd() { print -r -- "$*"; }; CURRENT=2; _macagent',
            "zsh",
            str(script),
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
        env={"PATH": "/usr/bin:/bin", "ZDOTDIR": str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    assert lines[0] == "_macagent _macagent 2"
    assert "workflow" in lines[1].split()
