"""A malformed finding is reported by title, not as a bare KeyError."""

import json
import subprocess
import sys
from pathlib import Path

SKILL_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = SKILL_ROOT / "scripts" / "render-standards.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_missing_key_names_the_finding(tmp_path):
    data = json.loads((FIXTURES / "pre-render.sample.json").read_text(encoding="utf-8"))
    title = data["findings"][0]["title"]
    del data["findings"][0]["why_it_matters"]
    src = tmp_path / "in.json"
    src.write_text(json.dumps(data), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(SCRIPT), "--input", str(src), "--out-dir", str(tmp_path),
         "--project-name", "x"],
        capture_output=True, text=True,
    )
    assert proc.returncode == 1
    assert title in proc.stderr and "missing required key `why_it_matters`" in proc.stderr
    assert "Traceback" not in proc.stderr
