"""Unreadable input must be reported on stderr, never silently dropped."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_ROOT / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_external_calls_warns_on_unreadable_file(tmp_path, capsys):
    # A directory cannot be opened as a file: OSError on every platform.
    bad = tmp_path / "a.py"
    bad.mkdir()
    assert _load("find_external_calls").scan_file(bad) == []
    assert "could not scan" in capsys.readouterr().err


def test_platform_conditionals_warns_on_unreadable_file(tmp_path, capsys):
    assert _load("find_platform_conditionals").scan_file(tmp_path) == []
    assert "could not scan" in capsys.readouterr().err


def test_count_lines_warns_on_unreadable_file(tmp_path, capsys):
    mod = _load("count_source_lines")
    assert mod.count_lines(tmp_path) == 0
    assert "skipped" in capsys.readouterr().err


def test_render_names_finding_missing_a_key(tmp_path):
    data = json.loads((FIXTURES / "pre-render.sample.json").read_text(encoding="utf-8"))
    del data["findings"][0]["evidence"]
    src = tmp_path / "in.json"
    src.write_text(json.dumps(data), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / "render-c4-reverse-engineer.py"),
         "--input", str(src), "--out-dir", str(tmp_path), "--project-name", "x"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1
    assert "missing required key `evidence`" in proc.stderr
    assert "Traceback" not in proc.stderr
