"""Regression tests for pipeline.py run-report, issue and saved-state handling."""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
from orchestrator import backend, pipeline  # noqa: E402


def _state(git_repo):
    return pipeline.RunState(
        options=pipeline.Options(project_root=str(git_repo), parallel=1, timeout_s=30),
        scope=pipeline.scope_mod.ReviewScope(
            project_root=str(git_repo),
            project_name="p",
            default_branch="origin/main",
            language="python",
            build_system="make",
            test_framework="pytest",
        ),
    )


def test_denial_issue_names_tool_not_its_input(git_repo):
    state = _state(git_repo)
    result = backend.AgentResult(
        error="x",
        permission_denials=[
            {"tool_name": "Bash", "tool_input": {"command": "cat ~/.ssh/SECRET-CONTENT"}}
        ],
    )
    pipeline._record_agent_failure(state, "lens/a", result)
    denied = [i for i in state.issues if i["kind"] == "permission_denied"]
    assert denied[0]["message"] == "lens/a: denied tool Bash"
    assert "SECRET" not in json.dumps(state.issues)


def test_harvested_agent_is_remembered_and_degrades_the_step(git_repo):
    state = _state(git_repo)
    stop = backend.AgentResult(
        error="budget", error_category="budget", cost_usd=1.0, session_id="s"
    )
    pipeline._run_with_retry(
        state, "review", "impl/a", "deep", lambda: stop,
        harvest=lambda sid: backend.AgentResult(output={"ok": 1}),
    )
    assert state.harvested == ["impl/a"]
    pipeline._record_fan_out_step(
        state, "review", "lens agents", 2, [], partial=state.harvested
    )
    step = state.steps[-1]
    assert step["status"] == "degraded"
    assert "impl/a" in step["detail"] and "2/2" in step["detail"]


def test_clean_fan_out_step_is_still_ok(git_repo):
    state = _state(git_repo)
    pipeline._record_fan_out_step(state, "review", "lens agents", 2, [])
    assert state.steps[-1]["status"] == "ok"


def test_saved_selection_with_non_object_json_is_ignored(git_repo):
    state = _state(git_repo)
    sel = git_repo / "sel.json"
    sel.write_text("[1, 2]", encoding="utf-8")
    assert pipeline._load_saved_selection(state, sel) is None
    assert not sel.exists()


def test_saved_selection_skips_malformed_cost_entry(git_repo, monkeypatch):
    state = _state(git_repo)
    monkeypatch.setattr(pipeline, "_head_sha", lambda root: "abc")
    sel = git_repo / "sel.json"
    good = {"stage": "select", "label": "l", "model": "m", "cost_usd": 0.1}
    sel.write_text(
        json.dumps({"head": "abc", "costs": [{"stage": "only-stage"}, good]}),
        encoding="utf-8",
    )
    pipeline._load_saved_selection(state, sel)
    assert [c.label for c in state.costs] == ["l"]


def test_saved_selection_loss_is_reported_as_issue(git_repo, monkeypatch):
    state = _state(git_repo)
    monkeypatch.setattr(pipeline, "_head_sha", lambda root: "abc")
    sel = git_repo / "sel.json"
    sel.write_text(json.dumps({"head": "abc", "costs": [{"stage": "x"}, "junk"]}), encoding="utf-8")
    pipeline._load_saved_selection(state, sel)
    assert "2 malformed" in state.issues[-1]["message"]
    sel.write_text("{not json", encoding="utf-8")
    assert pipeline._load_saved_selection(state, sel) is None
    assert "unreadable" in state.issues[-1]["message"]


def test_rerender_tolerates_non_object_run_report(git_repo, monkeypatch):
    tmp_dir = git_repo / pipeline.TMP_DIR_NAME
    (tmp_dir / "20-findings").mkdir(parents=True)
    (tmp_dir / pipeline.RUN_REPORT_FILENAME).write_text("[]", encoding="utf-8")
    state = _state(git_repo)
    monkeypatch.setattr(pipeline, "_load_scope", lambda d: (state.scope, "categorical"))
    monkeypatch.setattr(pipeline, "load_stage_dir", lambda d: ({}, []))
    seen = {}
    monkeypatch.setattr(pipeline, "_render", lambda st: seen.setdefault("steps", st.steps))
    monkeypatch.setattr(pipeline, "_print_run_report", lambda st: None)
    assert pipeline.run_rerender(state.options) == 0
    assert seen["steps"][0]["step"] == "run-report"
    assert seen["steps"][0]["status"] == "degraded"
