"""Regression tests for backend.py env scrubbing, tracing and stdin encoding."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
from orchestrator import backend  # noqa: E402


_REAL_POPEN = subprocess.Popen


class _Proc:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self._out, self.returncode, self._err, self.pid = stdout, returncode, stderr, 1

    def communicate(self, input=None, timeout=None):
        return self._out, self._err

    def wait(self):
        return self.returncode


def _capture(monkeypatch, proc):
    seen = {}

    def fake_popen(argv, **kwargs):
        seen["argv"], seen["kwargs"] = argv, kwargs
        return proc

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(backend, "_kill_tree", lambda pid: None)
    monkeypatch.setattr(backend, "_codex_thread_cost", lambda *a: None)
    return seen


def _run(**kw):
    args = dict(schema=None, model="deep", allowed_tools=[], cwd=".")
    args.update(kw)
    return backend.run_agent("p", **args)


class TestStdinEncoding:
    def test_prompt_outside_cp1252_reaches_the_child(self, monkeypatch):
        seen = _capture(monkeypatch, _Proc(json.dumps({"result": "x"})))
        _run()
        kwargs = dict(seen["kwargs"])
        assert kwargs.get("encoding") == "utf-8"
        # Real pipe with the same kwargs: U+2192 is not encodable in cp1252.
        prompt = "arrow → and snowman ☃"
        child = _REAL_POPEN(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
            **{k: v for k, v in kwargs.items() if k in ("stdin", "stdout", "stderr", "text", "encoding", "errors")},
        )
        out, _ = child.communicate(input=prompt, timeout=30)
        assert out == prompt


class TestCodexEnvScrub:
    def test_claude_session_vars_do_not_reach_codex(self, monkeypatch):
        monkeypatch.setenv("CLAUDE_CODE_MESSAGING_TOKEN", "secret")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "parent")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/cfg")
        monkeypatch.setenv("CLAUDE_CODE_ENABLE_TELEMETRY", "1")
        env, home = backend._codex_env()
        try:
            assert "CLAUDE_CODE_MESSAGING_TOKEN" not in env
            assert "CLAUDE_CODE_SESSION_ID" not in env
            assert env["CLAUDE_CONFIG_DIR"] == "/cfg"
            assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
        finally:
            import shutil

            shutil.rmtree(home, ignore_errors=True)


class TestTelemetryFileRobust:
    def test_non_utf8_file_is_skipped(self, monkeypatch, tmp_path):
        bad = tmp_path / "bad.env"
        bad.write_bytes(b"OTEL_X=\xff\xfe\n")
        monkeypatch.setenv(backend._OTEL_ENV_FILE_OVERRIDE, str(bad))
        monkeypatch.setattr(backend, "_OTEL_ENV_FILES", ())
        assert backend._telemetry_env_from_file() == {}

    def test_bom_does_not_hide_first_key(self, monkeypatch, tmp_path):
        f = tmp_path / "bom.env"
        f.write_bytes(b"\xef\xbb\xbfOTEL_EXPORTER_OTLP_ENDPOINT=http://c:4318\n")
        monkeypatch.setenv(backend._OTEL_ENV_FILE_OVERRIDE, str(f))
        assert backend._telemetry_env_from_file()["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://c:4318"


class TestTraceRedaction:
    def test_result_error_and_denials_are_redacted(self, monkeypatch, tmp_path):
        guidance = 'focus on "auth"\nand more'
        result = {
            "is_error": True,
            "result": f"echoed: {guidance}",
            "permission_denials": [{"tool_input": {"command": guidance}}],
        }
        _capture(monkeypatch, _Proc(json.dumps(result), returncode=1))
        trace = tmp_path / "trace.jsonl"
        _run(trace_file=trace, redact=guidance, label="a")
        text = trace.read_text(encoding="utf-8")
        assert "focus on" not in text
        assert "[guidance redacted from trace]" in text


class TestCodexSetupFailure:
    def test_setup_oserror_returns_traced_spawn_error(self, monkeypatch, tmp_path):
        _capture(monkeypatch, _Proc())

        def boom():
            raise OSError("disk full")

        monkeypatch.setattr(backend, "_codex_env", boom)
        trace = tmp_path / "trace.jsonl"
        res = _run(harness="codex", trace_file=trace, label="c")
        assert res.error_category == "spawn"
        assert "disk full" in res.error
        assert json.loads(trace.read_text(encoding="utf-8"))["label"] == "c"

    @pytest.mark.skipif(not hasattr(__import__("os"), "getuid"), reason="POSIX modes")
    def test_codex_log_is_owner_only(self, monkeypatch, tmp_path):
        log = tmp_path / "logs" / "l.log"

        def fake_popen(argv, **kwargs):
            kwargs["stdout"].write("")
            return _Proc("")

        monkeypatch.setattr(subprocess, "Popen", fake_popen)
        monkeypatch.setattr(backend, "_codex_thread_cost", lambda *a: None)
        _run(harness="codex", debug_file=log)
        assert log.stat().st_mode & 0o077 == 0
