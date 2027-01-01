import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_git_output_with_non_utf8_bytes_does_not_crash(tmp_path):
    # A repo file with a cp1252 en-dash (0x97) is not valid UTF-8. The review
    # runs under a UTF-8 locale (the sandbox), where reading git output in text
    # mode must not raise UnicodeDecodeError. PYTHONUTF8=1 forces that locale.
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "CLAUDE.md").write_bytes(b"rule one \x97 rule two\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "CLAUDE.md"], check=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t",
         "commit", "-qm", "add rules"],
        check=True,
    )
    code = (
        "from orchestrator import scope; "
        f"out = scope._git({str(tmp_path)!r}, 'show', 'HEAD:CLAUDE.md'); "
        "assert out.startswith('rule one'), out"
    )
    env = dict(os.environ, PYTHONUTF8="1")
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO_ROOT, env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    assert result.returncode == 0, result.stderr[-800:]
