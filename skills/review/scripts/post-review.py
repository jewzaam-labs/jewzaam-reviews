#!/usr/bin/env python3
"""Post a Findings-review*.json to a GitHub PR as ONE review with inline comments.

Runs as the user logged into `gh`; stdlib only. By default the review is left
PENDING (the user submits it on GitHub); --submit posts it as a COMMENT review.
Never APPROVE or REQUEST_CHANGES. critical and important by default; --min suggestion adds
suggestions (their text is in the -supplementary.md); --ids posts exactly the named findings instead.
No hidden markup: a run is not posted twice, judged by the visible "(run <id>)" in
reviews this gh user (or the --on-behalf-of account) already posted.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

RANK = {"critical": 0, "important": 1, "suggestion": 2}
PR_RE = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/pull/(\d+)/?$")


def parse_diff(diff):
    """Unified diff -> {path: set(new-side line numbers a comment can anchor to)}."""
    files, cur, n = {}, None, 0
    for line in str(diff).splitlines():
        if line.startswith("diff --git"):
            cur = None
            continue
        m = re.match(r"^\+\+\+ b/(.+)$", line)
        if m:
            cur = files.setdefault(m.group(1), set())
            continue
        if line.startswith("--- "):
            continue
        m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)", line)
        if m:
            n = int(m.group(1))
            continue
        if cur is None:
            continue
        if line.startswith(("+", " ")):  # '-' and '\ No newline' do not advance the new side
            cur.add(n)
            n += 1
    return files


def line_range(s):
    m = re.match(r"^\s*(\d+)(?:\s*[-–]\s*(\d+))?", str(s if s is not None else ""))
    if not m:
        return None
    return int(m.group(1)), int(m.group(2) or m.group(1))


def block_for(md, fid):
    """The finding's block of the markdown, verbatim: its heading to the next heading of the same or higher level."""
    lines = str(md).splitlines()
    head = re.compile("^#{3,5} " + re.escape(fid) + ": ")
    start = next((i for i, ln in enumerate(lines) if head.match(ln)), None)
    if start is None:
        return None
    level = len(re.match(r"#+", lines[start]).group(0))
    end = len(lines)
    for i in range(start + 1, len(lines)):
        m = re.match(r"^(#+) ", lines[i])
        if m and len(m.group(1)) <= level:
            end = i
            break
    return "\n".join(lines[start:end]).strip()


def comment_body(f, md):
    block = block_for(md, f["id"])
    if not block:
        raise ValueError(f"finding {f['id']} is not in the markdown; refusing to post a different text than the report")
    return block


def build_review(doc, diff_lines, md, min_sev="important", sha="", submit=False, on_behalf_of="", ids=(),
                 automated_for=""):
    """Return {payload, posted}. payload omits `event` (PENDING) unless submit. `ids` replaces the --min filter."""
    findings = doc.get("findings") or []
    if ids:
        unknown = [i for i in ids if i not in {f.get("id") for f in findings}]
        if unknown:
            raise ValueError(f"no such finding id(s): {', '.join(unknown)}")
        keep = [f for f in findings if f.get("id") in ids]
    else:
        keep = [f for f in findings if f.get("severity") in RANK and RANK[f["severity"]] <= RANK[min_sev]]
    comments, loose = [], []
    for f in keep:
        locs = f.get("locations") or []
        loc = next((x for x in locs if x.get("role") == "primary"), locs[0] if locs else None)
        r = line_range(loc.get("line")) if loc else None
        s = diff_lines.get(loc.get("path")) if loc else None
        if r and s:
            a, b = r
            c = None
            if a < b and a in s and b in s:
                c = {"line": b, "start_line": a, "start_side": "RIGHT"}
            elif a in s:
                c = {"line": a}
            elif b in s:
                c = {"line": b}
            if c:
                comments.append({"path": loc["path"], "side": "RIGHT", **c, "body": comment_body(f, md)})
                continue
        loose.append(f)
    ver = doc.get("schema_version")
    run = doc.get("run_id")
    producer = doc.get("producer") or {}
    producer_name = str(producer.get("name") or "").strip()
    producer_version = str(producer.get("version") or "").strip()
    # An outside producer (e.g. review-sdp) names itself. The plugin version is
    # not its version, so fall back to it only for this plugin's own skills.
    label = producer_name or "[jewzaam-reviews](https://github.com/jewzaam/jewzaam-reviews)"
    version = producer_version if producer_name else str(ver or "")
    head = f"Review generated with {label}"
    if on_behalf_of:  # posted by another account (e.g. an agent's): name the person it is for
        head = f"Automated review on behalf of @{on_behalf_of} using {label}"
    if automated_for:  # --automated: no person read it before it was posted, and the reader should know
        head = f"Automated review on behalf of @{automated_for}, posted without human review, using {label}"
    if version:
        head += f" v{version}"
    if run:
        head += " " + run_tag(run, ids)
    counts = {}
    for f in doc.get("findings") or []:
        counts[f.get("severity")] = counts.get(f.get("severity"), 0) + 1
    found = ", ".join(f"{counts[k]} {k}" for k in ("critical", "important", "suggestion") if counts.get(k)) or "no findings"
    if ids:
        summary = f"Summary: {len(keep)} selected finding(s) posted: {', '.join(f['id'] for f in keep)} (found: {found})."
    elif keep:
        summary = f"Summary: {len(keep)} finding(s) posted (found: {found})."
    else:  # a clean result is information too: post it rather than nothing
        shown = " or ".join(k for k in RANK if RANK[k] <= RANK[min_sev])
        summary = f"Summary: no {shown} findings (found: {found})."
    legend = ("Severity: C = Critical, I = Important, S = Suggestion "
              "([rubric](https://github.com/jewzaam/jewzaam-reviews#severity-mapping-categorical-mode))")
    lines = [head, summary, legend]
    if sha:
        lines.append(f"Commit: {sha[:7]}")
    for f in loose:
        lines.append("\n" + comment_body(f, md))  # not on a changed line: same block, in the review body
    harness = (doc.get("run_report") or {}).get("harness")
    if harness:
        # commit-skill trailer shape, harness verbatim; ponytail: no model, the envelope does not carry model ids
        lines.append(f"\nAssisted-by: {harness}")
    payload = {"body": "\n".join(lines), "comments": comments}
    if sha:
        payload["commit_id"] = sha
    if submit:
        payload["event"] = "COMMENT"
    return {"payload": payload, "posted": len(keep)}


def run_tag(run_id, ids=()):
    """The visible header text that names a run (and the --ids subset); finding it on the PR means it was already posted.

    A subset has its own tag, so posting C0 then I2 from one run is two posts; the same subset twice is not.
    ponytail: a full post and a subset are not compared, so posting both repeats the overlap.
    """
    return f"(run {run_id}: {', '.join(sorted(ids))})" if ids else f"(run {run_id})"


def gh(args, input_text=None):
    r = subprocess.run(["gh", *args], input=input_text, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])} failed: {r.stderr.strip()}")
    return r.stdout


def _pages(text):
    """`gh api --paginate` prints one JSON array per page, back to back."""
    dec, i, out = json.JSONDecoder(), 0, []
    text = text.strip()
    while i < len(text):
        v, i = dec.raw_decode(text, i)
        out.extend(v)
        while i < len(text) and text[i].isspace():
            i += 1
    return out


def _read(path):
    return Path(path).read_text(encoding="utf-8-sig")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Post review findings to a GitHub PR as a (pending) review by the gh user.")
    ap.add_argument("--pr", help="https://github.com/<owner>/<repo>/pull/<n> (default: the PR of the current branch, per `gh pr view`)")
    ap.add_argument("--findings", help="Findings-review*.json (default: the only one in the cwd); the .md next to it is required")
    ap.add_argument("--min", default="important", choices=list(RANK))
    ap.add_argument("--ids", default="", metavar="C0,I2,...",
                    help="post exactly these finding ids, any severity (replaces --min)")
    ap.add_argument("--commit", help="commit the review was made against (default: PR head)")
    ap.add_argument("--on-behalf-of", default="", metavar="LOGIN",
                    help="GitHub login the review is for, when the gh user posting it is someone else (e.g. an agent account)")
    ap.add_argument("--submit", action="store_true", help="submit as a COMMENT review instead of leaving it pending")
    ap.add_argument("--automated", action="store_true",
                    help="say in the header that the review was posted without human review, on behalf of "
                         "--on-behalf-of or else the gh user (for unattended posting)")
    ap.add_argument("--dry-run", action="store_true", help="print the review payload JSON and post nothing")
    a = ap.parse_args(argv)
    if not a.pr:
        try:
            a.pr = gh(["pr", "view", "--json", "url", "-q", ".url"]).strip()
        except RuntimeError as e:
            print(f"no --pr given and no PR found for the current branch ({e}); pass --pr", file=sys.stderr)
            return 2
    m = PR_RE.match(a.pr)
    if not m:
        print("--pr must look like https://github.com/<owner>/<repo>/pull/<n>", file=sys.stderr)
        return 2
    if not a.findings:
        c = sorted(p.name for p in Path(".").glob("Findings-review*.json")
                   if not re.search(r"-supplementary|-intent", p.name))
        if len(c) != 1:
            print(f"several Findings-review*.json here ({', '.join(c)}); pass --findings" if c
                  else "no Findings-review*.json in this folder", file=sys.stderr)
            return 2
        a.findings = c[0]
    md_file = Path(a.findings).with_suffix(".md")
    if not md_file.exists():
        print(f"{md_file} not found: the comments are its text", file=sys.stderr)
        return 2
    md, doc = _read(md_file), json.loads(_read(a.findings))
    supp_file = md_file.with_name(md_file.stem + "-supplementary.md")
    if supp_file.exists():  # suggestion blocks live only there; main first so its blocks win
        md += "\n" + _read(supp_file)
    owner, repo, n = m.groups()
    base = f"repos/{owner}/{repo}/pulls/{n}"
    pr = json.loads(gh(["api", base]))
    head = pr["head"]["sha"]
    sha = a.commit or head
    if a.commit and not (head.startswith(a.commit) or a.commit.startswith(head)):
        print(f"warning: PR head is {head[:7]} but the review was made against {a.commit[:7]}; "
              "line anchors refer to the reviewed commit", file=sys.stderr)
    # The .diff media type refuses PRs over 300 files (HTTP 406); the files API pages (up to 3000 files).
    # A file GitHub sends without `patch` (too large, binary) has no anchorable lines: its findings go in the body.
    files = _pages(gh(["api", "--paginate", f"{base}/files?per_page=100"]))
    diff = "\n".join(f"+++ b/{x['filename']}\n{x['patch']}" for x in files if x.get("patch"))
    try:
        ids = tuple(dict.fromkeys(i.strip() for i in a.ids.split(",") if i.strip()))
        automated_for = (a.on_behalf_of or json.loads(gh(["api", "user"]))["login"]) if a.automated else ""
        rv = build_review(doc, parse_diff(diff), md, a.min, sha, a.submit, a.on_behalf_of, ids, automated_for)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        return 2
    if a.dry_run:
        print(json.dumps(rv["payload"], indent=1))
        return 0
    run = doc.get("run_id")
    # a run is posted once: look for its visible run tag in reviews by this poster (or the person it posts for) only
    trusted = {a.on_behalf_of.lower()} if a.on_behalf_of else set()
    try:
        trusted.add(json.loads(gh(["api", "user"]))["login"].lower())
    except (RuntimeError, KeyError, ValueError):
        if not a.on_behalf_of:  # an installation token (GitHub App) cannot read /user: --on-behalf-of names the poster then
            raise
    if run and any(str((r.get("user") or {}).get("login") or "").lower() in trusted and run_tag(run, ids) in str(r.get("body") or "")
                   for r in _pages(gh(["api", "--paginate", f"{base}/reviews"]))):
        print(f"Run {run} is already posted on this PR; nothing posted.")
        return 0
    res = json.loads(gh(["api", "-X", "POST", f"{base}/reviews", "--input", "-"], json.dumps(rv["payload"])))
    state = "submitted as COMMENT" if a.submit else "PENDING (only you see it; submit it on GitHub)"
    print(f"Posted {rv['posted']} finding(s), review {state}: {res.get('html_url')}")
    if not a.submit:
        # GitHub's web submit box can open empty and replaces the review body with it on submit, in both the new and
        # the classic PR page (https://github.com/orgs/community/discussions/188646); inline comments survive.
        print("\nGitHub's web submit box can open empty and replace this summary with it on submit."
              "\nPaste this into the box before submitting:\n")
        print(rv["payload"]["body"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
