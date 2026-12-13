# jewzaam-reviews

A Claude Code plugin bundling a connected pipeline of review skills. Producer skills emit `Findings-<skill-name>[-<scope>].json` (validated against `schemas/findings.schema.json`) plus a script-rendered `.md` companion; `apply-review` consumes the JSON, applies each finding as an isolated commit, and emits `Report-apply-review.json` summarizing what happened.

## Skills

See the [review skill guide](docs/review/README.md) for usage and harness-specific settings.

| Skill | Output files | Description |
|-------|--------------|-------------|
| `jewzaam-reviews:review` | `Findings-review[-<scope>].{json,md,-supplementary.md}`, `Findings-intent[-<scope>].md` | Scope-aware multi-agent review via the script orchestrator; categorical with no skipped lenses by default |
| `jewzaam-reviews:validate-supplementary` | rewrites `Findings-review[-<scope>].{json,md,-supplementary.md}` in place | Drop duplicate findings, then validate the ones the last review left unchallenged, reusing its prior stage (`.tmp-review/20-findings/` when present, else `10-merged/`) |
| `jewzaam-reviews:rewrite-findings` | rewrites `Findings-review[-<scope>].{json,md,-supplementary.md}` in place | Reframe, re-rate or drop findings from the last review after digging into them, then re-render from its `.tmp-review/20-findings/` |
| `jewzaam-reviews:standards` | `Findings-standards.{json,md,-supplementary.md}` | Audit repos against `~/source/standards/` personal standards library |
| `jewzaam-reviews:update-pr` | `Findings-update-pr-<number>.{json,md}` | Fetch GitHub PR review comments and supplementary feedback |
| `jewzaam-reviews:c4-reverse-engineer` | `Findings-c4-reverse-engineer.{json,md}` | Reverse-engineer C4 architecture diagrams and behavioral spec from a codebase |
| `jewzaam-reviews:apply-review` | `Report-apply-review.json` | Consume any `Findings-*.json`, apply as one-commit-per-finding, emit an action report |
| `jewzaam-reviews:refine` | `Findings-review-iteration-<N>*`, `Review-<skill>-iteration-<N>.md`, `Report-apply-review-<source>-iteration-<N>.json` (copies of apply-review's fixed-name report, which each apply run overwrites), uncommitted changes | Non-interactive review → triage → apply loop that only applies behavior-preserving fixes, then one standards pass; behavior-changing findings are deferred to the final report |

## Installation

```bash
/plugin marketplace add jewzaam/jewzaam-reviews
/plugin install jewzaam-reviews@jewzaam-reviews-marketplace
```

For Codex:

```bash
codex plugin marketplace add jewzaam/jewzaam-reviews
codex plugin add jewzaam-reviews@jewzaam-reviews-marketplace
```

To update a published plugin:

```bash
codex plugin marketplace upgrade jewzaam-reviews-marketplace
codex plugin remove jewzaam-reviews@jewzaam-reviews-marketplace
codex plugin add jewzaam-reviews@jewzaam-reviews-marketplace
```

From the repository, update both harnesses when installed:

```bash
make update-plugins
```

If the marketplace was added from a local checkout (`codex plugin marketplace add .`),
it does not pull Git changes. After pushing updates, replace it with the Git marketplace:

```bash
codex plugin marketplace remove jewzaam-reviews-marketplace
codex plugin marketplace add jewzaam/jewzaam-reviews
codex plugin add jewzaam-reviews@jewzaam-reviews-marketplace
```

## Permissions

Skills invoke Python and Bash scripts from the plugin cache. To avoid repeated permission prompts, add these to your global (`~/.claude/settings.json`) or project (`.claude/settings.json`) allowlist:

```json
{
  "permissions": {
    "allow": [
      "Bash(bash ~/.claude/plugins/cache/jewzaam-reviews-marketplace/**)",
      "Bash(python ~/.claude/plugins/cache/jewzaam-reviews-marketplace/**)",
      "Bash(python3 ~/.claude/plugins/cache/jewzaam-reviews-marketplace/**)",
      "Bash(~/.claude/plugins/cache/jewzaam-reviews-marketplace/**)",
      "Read(~/.claude/plugins/cache/jewzaam-reviews-marketplace/**)",
      "Bash(bash ~/.claude/plugins/marketplaces/jewzaam-reviews-marketplace/**)",
      "Bash(python ~/.claude/plugins/marketplaces/jewzaam-reviews-marketplace/**)",
      "Bash(python3 ~/.claude/plugins/marketplaces/jewzaam-reviews-marketplace/**)",
      "Bash(~/.claude/plugins/marketplaces/jewzaam-reviews-marketplace/**)",
      "Read(~/.claude/plugins/marketplaces/jewzaam-reviews-marketplace/**)"
    ]
  }
}
```

The review orchestrator invokes the configured agent harness headlessly. Claude Code uses `claude -p`; Codex uses `codex exec`. Each harness uses its existing authentication. Under OpenShell, Codex uses `danger-full-access` inside the outer sandbox because nested read-only namespaces are blocked; set `REVIEW_ORCHESTRATOR_CODEX_SANDBOX=read-only` only where nested namespaces are available.

## Pipeline Overview

```mermaid
graph LR
    review["/review"] -->|Findings JSON| apply["/apply-review"]
    standards["/standards"] -->|Findings JSON| apply
    updatepr["/update-pr"] -->|Findings JSON| apply
    c4["/c4-reverse-engineer"] -->|Findings JSON| apply
    apply -->|Report JSON| done((done))
```

## Review Skill Architecture

The review skill is a thin wrapper around a standalone Python orchestrator (`orchestrator/cli.py`). The orchestrator owns the whole pipeline deterministically; models are invoked only for reasoning through the selected harness with harness-enforced JSON schemas.

```mermaid
graph TD
    A["/review [PR#] [--scoring MODE] [guidance]"] --> B["orchestrator/cli.py"]
    B --> C["Scope compute<br/>(git, deterministic)"]
    C --> D["Selector agent<br/>(focused) picks lenses"]
    D --> E["Lens agents × selected<br/>(parallel)"]
    E --> F["Consolidate + diff-scope filter<br/>(scripts)"]
    F --> G["Validator agents<br/>(critical/important only)"]
    G --> H["Apply verdicts + render<br/>(scripts)"]
    H --> I["Findings files + measured cost report"]
```

Key properties:

- **Intent is an input, and its absence is reported.** The skill gathers why the change exists — acceptance criteria, the PR/issue description, or what the requester said — and passes it to the CLI with `--intent-file`; the orchestrator fetches nothing itself. Every lens and the selector receive it. When none was available, `Findings-intent[-<scope>].md` says so and the run report carries a `skipped` intent row, because a review that inferred the purpose of the code from the code is not the same review as one that was told.

- **Scope-aware sizing.** A cheap selector agent reads the diff (or repo shape) and picks applicable lenses from a roster with `runs_when` descriptions. The `implementation` and `security` lenses always run; a broken selector falls back to all lenses rather than silently narrowing the review. A small PR typically runs 1 selector + 2–4 lens agents + a validator, instead of a fixed matrix.

### Lenses

The roster lives in `orchestrator/lenses.py`; the selector picks the subset whose `runs_when` matches the scope. Each review level runs the model set for it in the environment; see [harness and model settings](docs/review/README.md#harness-and-model-settings).

| Lens (`concern_slug`) | Review level | Selector picks it when |
|---|---|---|
| `implementation` | deep | Always — general correctness runs on every review |
| `architecture` | deep | Module structure, interfaces, configuration, or new files/packages change |
| `test` | deep | Functional code changed that should have tests, or test files changed |
| `maintainability` | deep | More than a trivial fix; build files; duplicated/complex logic |
| `security` | deep | Always — data exposure (PII/GDPR, secrets, other users' data), privilege escalation and authorization carve-outs can hide in any change |
| `compatibility` | deep | Public interfaces (API/CLI/exports), URL or UI route paths, schemas or wire/file formats, DB migrations, config keys or defaults, metric/log/trace names, deployment manifests, runtime behavior consumers depend on |
| `documentation` | focused | Docs files, public API surfaces, or user-facing behavior described in the README |
| `observability` | focused | Logging, error paths, metrics, long-running/operational code |

The `compatibility` lens carries a self-contained breaking-change rubric — nothing external is read, so it behaves identically in any checkout. It classifies the deliverable first (batch tool / library vs long-running vs HA service) from repo evidence and assesses only the facets that can exist there: interface contracts (API, CLI including parsed stdout, schemas, behavioral semantics), persisted-state safety in both directions (upgrade and rollback), mixed-version coexistence and in-flight work during rolling updates (deployed services only), operational contracts (metric/log/trace names, config keys and defaults), URL and UI route paths, and third-party integrations.

Four rules in the rubric exist to suppress false positives as much as to find breaks: the **directionality rule** (narrowing what you accept and widening what you produce are breaking; the reverse is safe), the **well-behaved-consumer assumption** (a new optional field or enum value is additive, not a break), an explicit **not-breaking list** (new endpoints, bug fixes nobody could rely on, human-readable text changes), and **scope exclusions** (experimental features, unsupported configurations, interfaces with no outside consumer — though internal interfaces stay in scope for mixed-version coexistence on an HA service). Beyond detection, the lens reports a breaking change shipped without its version signal as a finding in its own right, and sizes the remedy per surface in `suggested_fix` — a deprecation cycle for an API break, a release-note entry and a word with the consuming team for a metric rename.
- **Deterministic everything else.** Consolidation, diff-scope filtering, batching, verdict application, severity mapping, and rendering are tested Python scripts. The orchestrator sequences them; no model reasoning is involved.
- **Cost estimates and normalized tokens.** Claude results carry backend-reported `total_cost_usd`; Codex thread estimates come from Codex's authenticated app-server usage request. The estimate is not an invoice. Normalized tokens remain a comparison unit. Both measures are written to `.tmp-review/costs.json`, with the cost basis identified in the ledger.
- **Validator pass.** Critical and important findings get an adversarial validator agent (premise check, dimensional/severity check, and PR-attribution check against the merge base for PR reviews). Verdicts are confirm / rescore / remove with an auditable removal trail in `issues[]`.
- **Run report.** Every step of the pipeline records how it ended — `ok`, `degraded`, `skipped` or `failed` — as `run_report` in the findings JSON, a `## Run Report` table at the top of `Findings-review*.md`, and a step table in the CLI summary. This is what makes a partial review legible: a selector that fell back to the full roster, a lens agent that died, a validator batch that never dispatched all show up as rows, so "27 findings, one of them unvalidated" never has to be reconstructed from logs. The standalone copy at `.tmp-review/run-report.json` (mirrored into `costs.json`) is written even when the run aborts before rendering.

### Scoring modes

`--scoring` selects how findings are rated:

| Mode | Rating | Trade-off |
|------|--------|-----------|
| `categorical` (default) | Five categorical dimensions (`runtime_scope`, `failure_mode`, `evidence_quality`, `trace_origin`, `effort_to_fix`), each with a justification; severity buckets derived deterministically | More output tokens per finding; strongest noise filtering |
| `simple` | Direct `severity` (critical/important/suggestion) + `confidence` (high/medium/low); low confidence renders as needs-review | Cheaper and lighter; relies on the agent's direct judgment |

Each run's cost table shows what the chosen mode actually cost, so the trade-off can be compared with real numbers across runs.

> Migrating from ≤0.7.x: the `review-supplementary` skill and red/green test validation were removed. Suggestion and needs-review findings still land in the `-supplementary.md` file; validators now run inside `/review` itself.

## Severity Mapping (categorical mode)

Findings carry five categorical dimensions. The renderer maps them deterministically to severity buckets:

| Bucket | ID Prefix | Criteria |
|--------|-----------|----------|
| Critical | C | Always requires `evidence_quality = demonstrated` and a non-documentation scope: a `security` finding or `failure_mode = data-loss-or-security`, otherwise `entry-point` + `service-external` + `crash-or-outage`. The same findings with `inferred` evidence, or documentation scope, are Important; with `speculative` evidence, Needs-review |
| Important | I | `demonstrated`/`inferred` + `component`/`entry-point` + service scope + `crash-or-outage`/`degraded-behavior` |
| Suggestion | S | Everything else that isn't speculative |
| Needs-review | N | `evidence_quality = speculative` (unvalidated by default) |

In simple mode, severity comes directly from the agents (validated for critical/important), and `confidence = low` maps to Needs-review. In simple mode security findings are always Critical and a validator can remove one but not rescore it down; in categorical mode they are Critical only when demonstrated, and a validator cannot rescore `failure_mode` but can lower `evidence_quality`.

### Criticality profile

`--profile code|docs` sets how documentation is weighed. `code` (the default) treats it as secondary, so a documentation finding caps at Suggestion unless it is a security finding. `docs` is for repos where the documents are the deliverable (architecture, standards, designs): before the table above is applied, a finding with `runtime_scope = documentation` is weighed as `service-external`, and its `confusion` failure mode as `degraded-behavior`. A misleading document a reader reaches from an entry point is then Important; one that weakens security when followed is also at most Important, because documentation findings are never Critical in categorical mode (the evidence gate above). Code findings in the same run keep the code rubric. Lens and validator prompts carry a docs reading of each dimension (rated by what happens to a reader who follows the document). In simple mode the profile changes only that prompt guidance.

The mapping stays deterministic: the bucket is a function of the dimensions and the profile, which is recorded as a `profile` row in the run report and stored with the run's scope. When every in-scope file is documentation (or repo plumbing: dotfiles, `.github/`, `Makefile`, `LICENSE`) and no `--profile` was given, `--select-only` prints a `profile-hint` line — the skill asks before any lens runs — and the end-of-run summary prints a re-bucket command. `--rerender --profile docs` re-buckets an existing run without agents; its dimensions keep the ratings they were given under the original profile.

## Usage

From any project repo:

```
/jewzaam-reviews:review                          # Categorical review, no skipped lenses, no questions
/jewzaam-reviews:review --interactive            # Restore scoring/lens questions
/jewzaam-reviews:review 42                       # PR-scoped review (PR #42)
/jewzaam-reviews:review 42 -i                    # PR review with interactive choices
/jewzaam-reviews:review focus on auth            # Guided review
/jewzaam-reviews:review 42 --scoring simple      # PR review with simple scoring
/jewzaam-reviews:review --profile docs           # Docs repo: documentation is the deliverable
/jewzaam-reviews:review --validate-buckets critical,important,suggestion,needs-review
                                                 # validate the supplementary buckets too (replaces the default)
/jewzaam-reviews:validate-supplementary          # validate what the LAST run left unchallenged (no re-review)
/jewzaam-reviews:rewrite-findings                # reframe/re-rate/drop findings of the LAST run, then re-render
/jewzaam-reviews:standards                       # Audit against ~/source/standards/
/jewzaam-reviews:update-pr                       # Pull PR review comments
/jewzaam-reviews:c4-reverse-engineer             # Generate C4 diagrams + spec
/jewzaam-reviews:apply-review                    # Apply any Findings-*.json
/jewzaam-reviews:refine                          # Review/apply loop, behavior-preserving fixes only, no questions
```

The orchestrator also runs standalone (useful outside Claude Code or from other agent frontends):

```
python <plugin-root>/orchestrator/cli.py --pr 42 --scoring simple
python <plugin-root>/orchestrator/cli.py --dry-run     # scope + selector prompt, no agents
python <plugin-root>/orchestrator/cli.py --detach ...  # long runs: start detached, survives the caller
python <plugin-root>/orchestrator/cli.py --wait --wait-timeout-s 3600  # block until done; exit 3 = timed out, rerun
python <plugin-root>/orchestrator/cli.py --rerender     # re-render a hand-edited .tmp-review/20-findings/
```

The orchestrator needs either `claude` or `codex` on PATH with working auth. Harness, models, and spend caps come from `REVIEW_ORCHESTRATOR_*` environment variables; see [harness and model settings](docs/review/README.md#harness-and-model-settings).

For example:

```
REVIEW_ORCHESTRATOR_HARNESS=codex python <plugin-root>/orchestrator/cli.py --pr 42 --scoring simple
```

## Posting findings to a PR

`skills/review/scripts/post-review.py` posts a review's findings to a GitHub PR as one review with inline comments, as whichever user is logged into `gh` (no agent involved). Python stdlib plus the `gh` CLI only; runs on Windows and Linux.

```
python skills/review/scripts/post-review.py [--pr https://github.com/<owner>/<repo>/pull/<n>] \
    [--findings Findings-review.json] [--min critical|important|suggestion] [--ids C0,I2,...] [--commit <sha>] [--on-behalf-of <login>] [--automated] [--submit] [--dry-run]
```

- If the envelope carries a `producer` object (an outside skill that built the findings), the header names it, `Review generated with <name> v<version>`, instead of this plugin. `producer.version` is optional; when it is absent no version is shown, and the plugin version is not substituted.
- Comment text is each finding's block from the `.md` next to the JSON, verbatim (its id, such as `C0`, is in the heading). Findings that cannot be anchored to a changed line go into the review body. Suggestions are posted only with `--min suggestion` (default `important`); their text comes from the `-supplementary.md`. Needs-review findings are posted only when named in `--ids`, which posts exactly the listed findings, any severity, in place of `--min`; a run is deduplicated per subset, so posting `C0` then `I2` makes two reviews. Nothing hidden is posted: no HTML comments or markers.
- A review run is posted once: if a review by the `gh` user (or the `--on-behalf-of` account) already shows this run's visible `(run <id>)` header, nothing is posted.
- The review is left **pending** by default: only you see it on GitHub until you submit it. `--submit` posts it as a plain COMMENT review. It never approves or requests changes. GitHub's "Finish your review" box can open empty and replaces the review summary when you submit, seen on both the new and the classic pull request page ([community discussion](https://github.com/orgs/community/discussions/188646)); the inline comments are kept. The script prints the summary for you to paste into that box.
- With no critical or important findings it still posts a review saying so, with the counts of what was found: a clean result is information.
- `--on-behalf-of <login>`: when the `gh` user posting is not the person the review is for (for example an agent account), the header names that person.
- `--automated`: the header says the review was posted without human review: `Automated review on behalf of @<login>, posted without human review, using …`, where `<login>` is `--on-behalf-of` if given, else the `gh` user. For unattended posting, such as openshell-sandbox's `pr-autoreview`.
- `--pr` defaults to the PR of the current branch (`gh pr view`); with none it stops and asks for `--pr`.
- `--commit` names the commit the review was made against (default: the PR head); a warning is printed if the PR has moved on.
- `--dry-run` prints the payload and posts nothing. Requires `gh auth login`.

## Filename convention

Two document types, two prefixes (`<scope>` is `pr-<N>` for PR reviews or a slug derived from guidance text):

- **`Findings-<skill-name>[-<scope>].{json,md[,-supplementary.md]}`** — produced by the four producer skills. "Findings" because these are things the reviewer found in the user's code.
- **`Report-apply-review.json`** — produced by apply-review. "Report" because it summarizes actions taken, not findings. No markdown (no user-facing review document).

Filenames carry the skill name, not the project name. Project identity lives inside the JSON envelope's `project.name` field (the working directory is the project, so repeating it in every filename was redundant). Scope suffixes are used when a skill supports multiple scoped runs (e.g., PR numbers for `update-pr`, `pr-N` or a guidance slug for `review`).

## Development

```
make help               # Show all targets
make install-dev        # Create .venv and install test dependencies (auto-run by check/test)
make check              # Run all checks (test + version-check + resolved schemas)
make test               # Run pytest across plugin + skills + orchestrator
make version-check      # Validate semver consistency
make version-bump-patch # Bump patch (e.g. 0.2.8 → 0.2.9)
make version-bump-minor # Bump minor (e.g. 0.2.8 → 0.3.0)
make version-bump-major # Bump major (e.g. 0.2.8 → 1.0.0)
```

## Shared handoff schema

All producer and consumer skills validate their JSON against `schemas/findings.schema.json`. The schema discriminates on a top-level `source` field (`review` / `standards` / `c4-reverse-engineer` / `apply-review`) and carries a uniform `issues[]` array for meta-issues from the run, plus an optional `run_report` object recording which pipeline steps ran and how each ended (`issues[]` says what went wrong; `run_report.steps[]` says what ran at all). Review envelopes may carry a `scoring` field (`categorical` when absent, or `simple`) that selects which finding shape applies. `update-pr` is absent from the enum by design — it emits review-shaped findings with optional `pr_comment` fields, under `source: "review"`. See `CLAUDE.md` for the invariants and `resources/handoff-contract.md` for the full contract.

## License

Apache-2.0
