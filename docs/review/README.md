# Review skill

Use this guide for everyday reviews with `jewzaam-reviews:review`. For
installation and pipeline internals, see the [repository README](../../README.md).

## Invoke a review

Run the skill from the repository you want reviewed:

- Codex: `$jewzaam-reviews:review`
- Claude Code: `/jewzaam-reviews:review`

Without a PR number, it reviews the whole repository. A PR number scopes
findings to files changed since the PR's merge base with the branch it
merges into: `--base <branch>` when given, else `gh pr view`. When neither
names it, the review refuses rather than guess; the skill asks which base to
use, offering remote branches HEAD sits closer to than the default (a PR cut
from a feature branch) plus the default branch.
Branch names may contain slashes, so `--base up/main` is checked as
`refs/remotes/up/main`, `refs/remotes/origin/up/main` and
`refs/heads/up/main`; a name from `gh` is never read as remote-qualified. If
two readings exist and differ, the review stops and asks for the full ref. When the base is not found
locally, has no merge base with HEAD, or the diff is empty, the review stops
instead of reviewing the whole repository.
Free-form guidance gives the review an additional focus. It does not restrict
findings to particular files.

Examples:

```text
$jewzaam-reviews:review
$jewzaam-reviews:review 42
$jewzaam-reviews:review focus on authentication and session handling
$jewzaam-reviews:review 42 --scoring simple
$jewzaam-reviews:review --profile docs
$jewzaam-reviews:review --interactive
$jewzaam-reviews:review --skip-lenses documentation,observability
$jewzaam-reviews:review --validate-buckets critical,important,suggestion,needs-review
```

Use `--scoring simple` for direct severity and confidence ratings. The default
`categorical` mode scores findings across five dimensions. `--interactive`
asks which scoring mode and lenses to use. Otherwise the selector chooses
lenses and all selected lenses run.

Use `--profile docs` when the documentation is the deliverable, as in an
architecture, standards, or design repository. Without it, documentation
findings cap at suggestion. When every in-scope file is documentation and no
profile was given, the skill asks which profile to use before the review runs.
To re-bucket a finished review without running agents, use
`cli.py --rerender --profile docs`.

The normal validation pass challenges critical and important findings. If the
review has none, it validates suggestions instead. It skips `needs-review` by
default. Use `--validate-buckets` to replace that selection and include other
buckets, including `needs-review`.

Give the review its purpose when that context is available: acceptance
criteria, the PR or issue description, or a short explanation of what the
change is meant to do. The skill passes that intent to the agents. If none is
available, the run records that fact in `Findings-intent[-<scope>].md`.

## Large reviews

When the scope is over 1000 lines (changed lines for a PR, file lines for a
whole repository), the review is split into units, so that one run finds
what one agent per lens would leave for later rounds:

- 1000 lines or fewer: every lens reviews the whole scope, as before.
- Over 1000: every file is a unit, and neighbouring small files are packed
  together up to 1000 lines.
- A file over 1000 lines is cut into function units: Python with `ast`,
  JavaScript and TypeScript by top-level declarations (and class members when
  a class is over the limit). One function over the limit stays one unit.
  Other languages stay whole-file units. In a PR, functions with no changed
  line are not units.

Architecture and compatibility still review the whole scope, and
documentation stops at file units. Every unit runs, whatever `--max-agents`
says, so a large review starts many more agents than before; raise
`--parallel` to shorten it. The run report's `plan` row shows the split.

## Results

The review writes these files in the repository root:

- `Findings-review[-<scope>].json`: structured findings.
- `Findings-review[-<scope>].md`: main report and run status.
- `Findings-review[-<scope>]-supplementary.md`: findings grouped by review
  lens and severity.
- `Findings-intent[-<scope>].md`: the intent supplied to the review, or a note
  that none was available.

The skill runs the review in the background and waits for completion. Check the
run report for degraded or skipped stages, and the final summary for issues,
model names, cost, and normalized-token counts. Claude cost is backend-reported;
Codex cost uses the authenticated per-thread estimate returned by Codex's
app-server usage request. It is an estimate, not an invoice.

## Harness and model settings

The orchestrator names no models. Each agent runs at a review level, and the
user maps levels to models through the environment:

| Review level | Review work |
| --- | --- |
| `deep` | Implementation, architecture, tests, maintainability, security, backwards compatibility, and validation |
| `focused` | Lens selection, documentation, and observability |
| `local` | Lens selection and deduplication only, and only when the local backend below is configured; otherwise these run at `focused` |

| Variable | Effect when set | When unset |
| --- | --- | --- |
| `REVIEW_ORCHESTRATOR_HARNESS` | `claude` or `codex`; any other value stops the CLI with exit 2 | Codex when running under Codex, otherwise Claude |
| `REVIEW_ORCHESTRATOR_MODEL_DEEP` | Model id sent verbatim as `--model` to `deep` agents | No `--model`; the harness's own configuration decides |
| `REVIEW_ORCHESTRATOR_MODEL_FOCUSED` | Same, for `focused` agents | Same |
| `REVIEW_ORCHESTRATOR_BASE_URL_LOCAL` | Base URL of an Anthropic-compatible local server (llama.cpp `llama-server`); enables the `local` level. Sent to the child as `ANTHROPIC_BASE_URL` with low `CLAUDE_CODE_MAX_RETRIES` and `API_TIMEOUT_MS` | Local backend off |
| `REVIEW_ORCHESTRATOR_MODEL_LOCAL` | Model id for the `local` level; required with the base URL | Local backend off |
| `REVIEW_ORCHESTRATOR_AUTH_TOKEN_FILE_LOCAL` | Path of a file holding the bearer key, sent as `ANTHROPIC_AUTH_TOKEN`; preferred over the next | No token file |
| `REVIEW_ORCHESTRATOR_AUTH_TOKEN_LOCAL` | The bearer key itself | No token |
| `REVIEW_ORCHESTRATOR_BUDGET_USD_DEEP` | Per-agent spend cap in USD for `deep` agents | `6.0` |
| `REVIEW_ORCHESTRATOR_BUDGET_USD_FOCUSED` | Same, for `focused` agents | `3.0` |

Set both model variables to the same id to run every agent on one model. The
cost table names the model that ran, or `<harness>:default` when none was set.

Local backend: `GET <base>/health` (5 s timeout per attempt) must return 200
or the step runs on Claude. A failed attempt is retried every 3 s until
`REVIEW_ORCHESTRATOR_LOCAL_PROBE_WINDOW` seconds (default 60; 0, invalid or negative = one
attempt) have passed, because the first connection after idle over a proxy can
fail or stall. Worst case is about the window plus one attempt timeout (5 s); the
window is capped at 300 s; an invalid, non-finite, negative or over-cap value prints a warning to stderr. A success is cached 30 s; a failure and its last reason are kept for the rest of the run, so one dead Bob costs one retry window, not one per agent. The child of a local step gets only the local token:
`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` and the
Vertex/Bedrock switches are removed from its env, and with no local token
configured it gets none.

Every fallback of a configured local backend to Claude (probe failed with its
exception text, token file unreadable, disabled after a transport failure) is
recorded once per stage: a degraded `select-local` / `dedup-local` row in the run
report, a `tool_unavailable` warning issue, and `local_fallback_reason` in each
`agent-trace.jsonl` line. An unconfigured backend records nothing. A local attempt that fails on transport (no
connection, HTTP 5xx, timeout) moves the retry and the rest of the run to
Claude. A schema or protocol failure does not: it is retried locally and
reported, so local model quality problems stay visible. The cost table's model
column shows which backend ran each attempt.

The default caps were measured on Claude `sonnet`/`haiku`; raise them for a
pricier model. Only Claude enforces them (`--max-budget-usd`); Codex has no
spend cap. A budget value that is not a positive number stops the CLI with
exit 2 before any agent runs.

A stage's explicit effort is sent to Claude as `--effort` and to Codex as
`model_reasoning_effort`; otherwise each harness uses its configured default.
