"""Tests for scripts/post-review.py (no network; gh is stubbed)."""

import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "post-review.py"
spec = importlib.util.spec_from_file_location("post_review", SCRIPT)
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)

DIFF = """diff --git a/a.py b/a.py
--- a/a.py
+++ b/a.py
@@ -1,3 +1,4 @@
 one
-two
+TWO
+extra
 three
diff --git a/b.py b/b.py
--- a/b.py
+++ b/b.py
@@ -10,1 +10,2 @@
 ten
+eleven
"""

MD = """# Report

### I0: Important thing

body of I0

#### detail
more

### I1: Other

body I1

### C0: Crit

body C0
"""


def finding(fid, sev, path="a.py", line="2", h=None):
    return {"id": fid, "severity": sev, "content_hash": h or f"h{fid}",
            "locations": [{"path": path, "line": line, "role": "primary"}]}


class TestParseDiff:
    def test_hunks_deletions_files(self):
        d = pr.parse_diff(DIFF)
        assert d["a.py"] == {1, 2, 3, 4}  # deleted 'two' does not take a new-side number
        assert d["b.py"] == {10, 11}


class TestLineRange:
    @pytest.mark.parametrize("s,exp", [("12", (12, 12)), ("12-15", (12, 15)),
                                        ("12–15", (12, 15)), ("junk", None), (None, None)])
    def test_cases(self, s, exp):
        assert pr.line_range(s) == exp


class TestBlockFor:
    def test_block_includes_deeper_headings(self):
        b = pr.block_for(MD, "I0")
        assert b.startswith("### I0: Important thing") and "#### detail" in b and "I1" not in b

    def test_last_block(self):
        assert pr.block_for(MD, "C0").endswith("body C0")

    def test_missing(self):
        assert pr.block_for(MD, "I9") is None


class TestBuildReview:
    def build(self, findings, **kw):
        doc = {"findings": findings, **kw.pop("doc", {})}
        return pr.build_review(doc, pr.parse_diff(DIFF), MD, **kw)

    def test_min_filter(self):
        r = self.build([finding("C0", "critical"), finding("I0", "important"), finding("S0", "suggestion")],
                       min_sev="critical")
        assert r["posted"] == 1 and len(r["payload"]["comments"]) == 1
        r = self.build([finding("I0", "important"), finding("S0", "suggestion")])  # default: important
        assert r["posted"] == 1

    def test_min_suggestion(self):
        md = MD + "\n##### S0: Nit\n\nbody S0\n"
        doc = {"findings": [finding("I0", "important"), finding("S0", "suggestion", line="3"),
                            finding("N0", "needs-review")]}
        r = pr.build_review(doc, pr.parse_diff(DIFF), md, min_sev="suggestion")
        assert r["posted"] == 2 and [c["body"].splitlines()[0] for c in r["payload"]["comments"]] == [
            "### I0: Important thing", "##### S0: Nit"]

    def test_anchoring(self):
        r = self.build([finding("I0", "important", line="2-4"),
                        finding("I1", "important", line="99-4"),
                        finding("C0", "critical", line="50")])
        c = r["payload"]["comments"]
        assert c[0]["start_line"] == 2 and c[0]["line"] == 4 and c[0]["start_side"] == "RIGHT"
        assert c[1]["line"] == 4 and "start_line" not in c[1]
        assert len(c) == 2 and "### C0: Crit" in r["payload"]["body"]  # unanchorable -> body
        assert c[0]["body"].startswith("### I0:") and "<!--" not in c[0]["body"] + r["payload"]["body"]

    def test_header(self):
        r = self.build([finding("I0", "important")], doc={"schema_version": "1.2.3", "run_id": "r9"}, sha="abcdef123")
        b = r["payload"]["body"]
        assert b.startswith("Review generated with [jewzaam-reviews](https://github.com/jewzaam/jewzaam-reviews) v1.2.3 (run r9)")
        assert "Commit: abcdef1" in b
        assert b.splitlines()[2].startswith("Severity: C = Critical, I = Important, S = Suggestion (")
        bare = self.build([finding("I0", "important")])["payload"]["body"].splitlines()[0]
        assert bare.endswith("jewzaam-reviews)")
        assert "Assisted-by" not in self.build([finding("I0", "important")])["payload"]["body"]
        for harness in ("codex", "claude", "opencode"):
            body = self.build([finding("I0", "important")], doc={"run_report": {"harness": harness}})["payload"]["body"]
            assert body.endswith(f"\n\nAssisted-by: {harness}")

    def test_producer_header(self):
        b = self.build([finding("I0", "important")],
                       doc={"producer": {"name": "review-sdp"}, "schema_version": "1.2.3",
                            "run_id": "r9"})["payload"]["body"]
        assert b.startswith("Review generated with review-sdp (run r9)")
        assert "1.2.3" not in b.splitlines()[0]  # plugin version is not the producer's

        b = self.build([finding("I0", "important")],
                       doc={"producer": {"name": "review-sdp", "version": "0.4.0"}})["payload"]["body"]
        assert b.startswith("Review generated with review-sdp v0.4.0")

    def test_producer_header_on_behalf_of(self):
        b = self.build([finding("I0", "important")],
                       doc={"producer": {"name": "review-sdp"}}, on_behalf_of="someone")["payload"]["body"]
        assert b.startswith("Automated review on behalf of @someone using review-sdp")

    def test_automated_header(self):
        b = self.build([finding("I0", "important")], doc={"schema_version": "1.2.3"},
                       automated_for="me")["payload"]["body"]
        assert b.startswith("Automated review on behalf of @me, posted without human review, using "
                            "[jewzaam-reviews](https://github.com/jewzaam/jewzaam-reviews) v1.2.3")

    def test_automated_header_keeps_run_tag(self):
        # The run tag is what dedup looks for; --automated must not drop it.
        b = self.build([finding("I0", "important")], doc={"run_id": "abc123"}, automated_for="me")["payload"]["body"]
        assert b.splitlines()[0].endswith("(run abc123)")

    def test_on_behalf_of_header(self):
        b = self.build([finding("I0", "important")], doc={"schema_version": "1.2.3"}, on_behalf_of="someone")["payload"]["body"]
        assert b.startswith("Automated review on behalf of @someone using [jewzaam-reviews](https://github.com/jewzaam/jewzaam-reviews) v1.2.3")

    def test_pending_vs_submit(self):
        assert "event" not in self.build([finding("I0", "important")])["payload"]
        assert self.build([finding("I0", "important")], submit=True)["payload"]["event"] == "COMMENT"

    def test_clean_result_is_posted(self):
        r = self.build([finding("S0", "suggestion"), finding("S1", "suggestion")], doc={"run_id": "r9"})
        assert r["posted"] == 0 and r["payload"]["comments"] == []
        assert "no critical or important findings (found: 2 suggestion)" in r["payload"]["body"]
        assert "(run r9)" in r["payload"]["body"] and "<!--" not in r["payload"]["body"]
        assert "no critical or important findings (found: no findings)" in self.build([])["payload"]["body"]

    def test_ids_select_any_severity(self):
        md = MD + "\n##### S0: Nit\n\nbody S0\n"
        doc = {"run_id": "r9", "findings": [finding("C0", "critical"), finding("I0", "important"),
                                            finding("S0", "suggestion", line="3")]}
        r = pr.build_review(doc, pr.parse_diff(DIFF), md, ids=("S0", "I0"))
        assert r["posted"] == 2 and "C0" not in json.dumps(r["payload"])
        assert "(run r9: I0, S0)" in r["payload"]["body"] and "(run r9)" not in r["payload"]["body"]
        with pytest.raises(ValueError, match="X9"):
            pr.build_review(doc, pr.parse_diff(DIFF), md, ids=("I0", "X9"))

    def test_missing_block_refused(self):
        with pytest.raises(ValueError):
            self.build([finding("I7", "important")])


class TestMain:
    URL = "https://github.com/o/r/pull/1"

    @pytest.fixture
    def env(self, tmp_path, monkeypatch):
        doc = {"schema_version": "1.0.0", "run_id": "r9", "findings": [finding("I0", "important")]}
        (tmp_path / "Findings-review.json").write_text(json.dumps(doc), encoding="utf-8")
        (tmp_path / "Findings-review.md").write_text(MD, encoding="utf-8")
        monkeypatch.chdir(tmp_path)
        calls = []
        state = {"reviews": [], "head": "a" * 40}

        def fake(args, input_text=None):
            calls.append((args, input_text))
            if "-X" in args:
                return json.dumps({"html_url": "https://github.com/o/r/pull/1#pullrequestreview-1"})
            if args[-1].endswith("/files?per_page=100"):  # two pages, as --paginate prints them
                return (json.dumps([{"filename": "a.py", "patch": "@@ -1,3 +1,4 @@\n one\n-two\n+TWO\n+extra\n three"}])
                        + json.dumps([{"filename": "b.py", "patch": "@@ -10,1 +10,2 @@\n ten\n+eleven"},
                                      {"filename": "big.bin"}]))
            if args[-1].endswith("/reviews"):
                return json.dumps(state["reviews"])
            if args[-1] == "user":
                return json.dumps({"login": "Me"})
            return json.dumps({"head": {"sha": state["head"]}})

        monkeypatch.setattr(pr, "gh", fake)
        return calls, state

    def test_dry_run(self, env, capsys):
        calls, _ = env
        assert pr.main(["--pr", self.URL, "--dry-run"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert "event" not in out and out["commit_id"] == "a" * 40 and len(out["comments"]) == 1
        assert not any("-X" in c[0] for c in calls)

    def test_suggestion_text_from_supplementary(self, env, capsys, tmp_path):
        doc = {"run_id": "r9", "findings": [finding("I0", "important"), finding("S0", "suggestion", line="3")]}
        (tmp_path / "Findings-review.json").write_text(json.dumps(doc), encoding="utf-8")
        (tmp_path / "Findings-review-supplementary.md").write_text(
            "# Supplementary\n\n#### Suggestion\n\n##### S0: Nit\n\nbody S0\n", encoding="utf-8")
        assert pr.main(["--pr", self.URL, "--dry-run", "--min", "suggestion"]) == 0
        out = json.loads(capsys.readouterr().out)
        assert [c["body"] for c in out["comments"]][1] == "##### S0: Nit\n\nbody S0"
        assert pr.main(["--pr", self.URL, "--dry-run"]) == 0  # default still important only
        assert len(json.loads(capsys.readouterr().out)["comments"]) == 1

    def test_same_run_not_posted_twice(self, env, capsys):
        calls, state = env
        state["reviews"] = [{"body": "Review generated with x (run r9)", "user": {"login": "me"}}]
        assert pr.main(["--pr", self.URL]) == 0
        assert "already posted" in capsys.readouterr().out
        assert not any("-X" in c[0] for c in calls)

    def test_subset_dedup_is_per_subset(self, env, capsys):
        calls, state = env
        state["reviews"] = [{"body": "Review generated with x (run r9: I0)", "user": {"login": "me"}}]
        assert pr.main(["--pr", self.URL, "--ids", "I0"]) == 0
        assert "already posted" in capsys.readouterr().out
        state["reviews"] = [{"body": "Review generated with x (run r9: I0, I1)", "user": {"login": "me"}}]
        assert pr.main(["--pr", self.URL, "--ids", "I0"]) == 0
        assert any("-X" in c[0] for c in calls)

    def test_run_tag_from_others_is_ignored(self, env, capsys):
        calls, state = env
        state["reviews"] = [{"body": "(run r9)", "user": {"login": "pr-author"}}]
        assert pr.main(["--pr", self.URL]) == 0
        assert "Posted" in capsys.readouterr().out
        state["reviews"][0]["user"]["login"] = "owner"
        assert pr.main(["--pr", self.URL, "--on-behalf-of", "Owner"]) == 0
        assert "already posted" in capsys.readouterr().out

    def test_post_without_user_endpoint_needs_on_behalf_of(self, env, capsys, monkeypatch):
        calls, state = env
        inner = pr.gh

        def no_user(args, input_text=None):  # an installation token: GET /user is refused
            if args[-1] == "user":
                raise RuntimeError("gh api user failed: HTTP 403")
            return inner(args, input_text)

        monkeypatch.setattr(pr, "gh", no_user)
        state["reviews"] = [{"body": "(run r9)", "user": {"login": "app[bot]"}}]
        assert pr.main(["--pr", self.URL, "--on-behalf-of", "app[bot]"]) == 0
        assert "already posted" in capsys.readouterr().out
        state["reviews"] = []
        assert pr.main(["--pr", self.URL, "--on-behalf-of", "app[bot]", "--automated", "--submit"]) == 0
        assert any("-X" in c[0] for c in calls)
        with pytest.raises(RuntimeError):  # without --on-behalf-of the user is still required
            pr.main(["--pr", self.URL])

    def test_automated_names_gh_user_or_on_behalf_of(self, env, capsys):
        assert pr.main(["--pr", self.URL, "--dry-run", "--automated"]) == 0
        body = json.loads(capsys.readouterr().out)["body"]
        assert body.startswith("Automated review on behalf of @Me, posted without human review, using ")
        assert pr.main(["--pr", self.URL, "--dry-run", "--automated", "--on-behalf-of", "Owner"]) == 0
        body = json.loads(capsys.readouterr().out)["body"]
        assert body.startswith("Automated review on behalf of @Owner, posted without human review, using ")

    def test_post_pending_and_submit(self, env, capsys):
        calls, _ = env
        assert pr.main(["--pr", self.URL]) == 0
        out = capsys.readouterr().out
        assert "PENDING" in out and "Paste this" in out and "Summary: 1 finding(s) posted" in out
        assert "event" not in json.loads(calls[-1][1])
        assert pr.main(["--pr", self.URL, "--submit"]) == 0
        assert json.loads(calls[-1][1])["event"] == "COMMENT"
        assert "Paste this" not in capsys.readouterr().out

    def test_pr_defaults_to_current_branch(self, env, capsys, monkeypatch):
        calls, _ = env
        fake = pr.gh

        def with_branch_pr(args, input_text=None):
            if args[:2] == ["pr", "view"]:
                return self.URL + "\n"
            return fake(args, input_text)

        monkeypatch.setattr(pr, "gh", with_branch_pr)
        assert pr.main(["--dry-run"]) == 0
        assert json.loads(capsys.readouterr().out)["commit_id"] == "a" * 40

    def test_no_pr_for_branch_requires_flag(self, env, capsys, monkeypatch):
        def none(args, input_text=None):
            raise RuntimeError('no pull requests found for branch "x"')

        monkeypatch.setattr(pr, "gh", none)
        assert pr.main(["--dry-run"]) == 2
        assert "pass --pr" in capsys.readouterr().err

    def test_commit_warning(self, env, capsys):
        assert pr.main(["--pr", self.URL, "--dry-run", "--commit", "b" * 40]) == 0
        cap = capsys.readouterr()
        assert "warning" in cap.err and json.loads(cap.out)["commit_id"] == "b" * 40
