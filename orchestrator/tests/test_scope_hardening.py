"""Regression tests for scope.py standards gathering and units.py PR packing."""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
from orchestrator import scope, units  # noqa: E402


def test_symlinked_claude_md_is_not_inlined(git_repo, tmp_path, monkeypatch):
    monkeypatch.setattr(scope, "_external_standards", lambda root: "")
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("TOP-SECRET-CONTENT")
    try:
        (git_repo / "CLAUDE.md").symlink_to(secret)
    except OSError:
        pytest.skip("symlinks not permitted here")
    assert "TOP-SECRET" not in scope.gather_standards(str(git_repo))


def test_non_utf8_claude_md_degrades_to_empty(git_repo, monkeypatch):
    monkeypatch.setattr(scope, "_external_standards", lambda root: "")
    (git_repo / "AGENTS.md").write_bytes(b"\xff\xfe\x00bad")
    assert scope.gather_standards(str(git_repo)) == ""


def test_external_links_only_relative_targets_rewritten(git_repo, tmp_path, monkeypatch):
    home = tmp_path / "home"
    standards = home / "source" / "standards"
    standards.mkdir(parents=True)
    (standards / "CLAUDE.md").write_text(
        "[a](common/a.md) [b](https://x.org/p) [c](#top) [d](/abs/p)\n"
    )
    monkeypatch.setattr(scope.Path, "home", classmethod(lambda cls: home))
    subprocess.run(
        ["git", "remote", "add", "origin", "git@github.com:jewzaam/repo.git"],
        cwd=git_repo, check=True, capture_output=True,
    )
    real_run = scope.subprocess.run

    def fake_run(argv, **kwargs):
        if argv[:2] == ["gh", "api"]:
            return subprocess.CompletedProcess(argv, 0, stdout="jewzaam\n", stderr="")
        return real_run(argv, **kwargs)

    monkeypatch.setattr(scope.subprocess, "run", fake_run)
    text = scope._external_standards(str(git_repo))
    assert "[a](~/source/standards/common/a.md)" in text
    assert "[b](https://x.org/p)" in text
    assert "[c](#top)" in text
    assert "[d](/abs/p)" in text


@pytest.mark.parametrize("body", ["[1]", "null", '{"scripts": null}'])
def test_probe_tolerates_non_object_package_json(tmp_path, body):
    (tmp_path / "package.json").write_text(body)
    assert scope.probe_project(str(tmp_path))[3] == "unknown"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def _func(name, n, v=0):
    # v scales every line so a changed copy shares no line with the old one.
    body = "".join(f"    x{i} = {i + 100000 * v}\n" for i in range(n - 2))
    return f"def {name}():\n    first = {v}\n" + body


def test_pr_unit_does_not_span_a_large_unchanged_gap(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    base_text = "".join(_func(n, k) for n, k in (("a", 400), ("mid", 900), ("b", 400), ("c", 400)))
    new_text = (
        _func("a", 400, 1) + _func("mid", 900) + _func("b", 400, 1) + _func("c", 400, 1)
    )
    (repo / "svc.py").write_text(base_text)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")
    base = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    # a, b and c change entirely; mid (900 unchanged lines) sits between a and
    # b. a+b fit the limit by changed lines but not by the span they cover.
    (repo / "svc.py").write_text(new_text)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "change")
    plan = units.plan(str(repo), merge_base=base, limit=1000)
    spans = [
        p for u in plan.function_units for p in u["scope"]["paths"] if p.startswith("svc.py:")
    ]
    assert spans, plan.function_units
    for span in spans:
        a, b = map(int, span.split(":")[1].split("-"))
        assert b - a + 1 <= 1000, spans
