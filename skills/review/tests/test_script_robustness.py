"""batch-findings tolerates malformed verdict input."""

import importlib.util
import json
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load(filename, name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_non_object_verdict_file_counts_as_no_verdict(tmp_path):
    batch = _load("batch-findings.py", "batch_findings_robust")
    (tmp_path / "batch-0-output.json").write_text("[]", encoding="utf-8")
    (tmp_path / "batch-1-output.json").write_text(
        json.dumps({"verdicts": [{"finding_ref": {"content_hash": "h1"}}]}), encoding="utf-8"
    )
    assert batch._validated_hashes(tmp_path) == {"h1"}
