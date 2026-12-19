# Design: slicing large reviews into work units

Status: proposal, not implemented. Nothing in the orchestrator changes until
this is accepted.

## Problem

On a large scope (a new app in one PR, or a whole repository) one review
run reports a small part of what is there. Every later round finds the next
layer, and each round costs about 30 minutes of review plus the fix session.
The result is many rounds and about a day of calendar time.

## What the data says

Measured from the `.tmp-review/` directories of 16 past runs that kept their agent output,
and from the review history of
[jewzaam-labs/discord-agent-runner#4](https://github.com/jewzaam-labs/discord-agent-runner/pull/4).

1. **Agents stop early. Budget does not stop them.** In the 20k-line,
   88-file review of `discord-agent-hub` (24 agents, 3 dimensions × 8
   lenses), each agent spent $0.02 to $0.67 against a $6 (`deep`) or $3
   (`focused`) cap, and returned 0 to 9 findings. Across all 16 runs, mean
   findings per agent stays between 0 and 6.2. It does not grow with scope:
   about 830 changed lines per agent (20k lines, 24 agents) gave 3.9
   findings per agent, about what small single-dimension runs give. An agent reports what it noticed in its
   first pass over the code and then stops. **Coverage grows with the number
   of agents, not with budget per agent.**
2. **The fan-out cannot grow today.** `resolve_dimensions` keeps at most 3
   selector dimensions (`proposed[:3]`, and the selector prompt says
   "max 3"). `--max-agents` (default 16) caps lenses × dimensions, so 8
   lenses get 2 dimensions. `--parallel` defaults to 4.
3. **A round is about 30 minutes of wall clock.** Median agent time is 300 s
   (range 63 to 521 s). 24 agents × 300 s / 4 parallel = 30 minutes.
4. **The long tail on discord-agent-runner#4 came from fix churn, not from
   missed coverage.** The PR had 26 automated review rounds over 37 hours, 76
   root findings and 29 `fix` commits. The PR grew from 3.7k to 7k added
   lines during review. Of the 70 findings after round 1, `git blame` puts 9
   on code that existed at round 1. All 9 are in round 2. The other 61 are on
   lines written during the review, by the fixes.

Conclusion: slicing fixes the first two rounds, the coverage misses. The
24-round tail needs a second change: each later round reviews only the fix
delta, quickly (see [Delta rounds](#delta-rounds-for-fix-churn)). Both
changes use the same slicer.

## Proposal

Replace the "lens × up to 3 dimensions" matrix with a **work-unit plan**
that a deterministic script computes. One agent runs per (lens, unit). A
small scope produces one unit, so small reviews behave exactly as today.

### 1. Units: a slicing hierarchy

A unit is a list of `path` entries, each with optional line ranges, sized
against a target number of lines (`--unit-lines`, default 600; see
[Thresholds](#thresholds)).

| Level | When | How it is cut |
|-------|------|---------------|
| Subsystem | Today's dimensions | Directory groups (what the selector proposes now) |
| File group | Small files | Bin-pack files from the same directory until the target is reached |
| File | Medium files | One file per unit |
| Range | A file larger than about 2× the target | Split into line ranges |

The size measure is changed lines (`git diff --numstat`) for a PR, and file
lines (`git ls-files` plus a line count) for a full-repository review.
Generated and lock files are excluded with the existing scope rules.

**Ranges stand in for methods.** The prompt names the ranges and tells the
agent to review "the functions and classes that contain these lines". That
gives method-level granularity without a parser per language:

- PR: cluster the `git diff -U0` hunks of the file. Hunks closer than about
  40 lines go in the same cluster.
- Full repository: cut at top-level boundaries found with a cheap heuristic
  (a blank line followed by a line at indentation 0). For Python, `ast` gives
  exact function boundaries with the standard library.

Exact symbol boundaries for every language (tree-sitter or ctags) are a
later option. They would add a dependency for a small gain over ranges.

### 2. Not every lens slices the same way

Fine slicing helps lenses whose findings come from reading code line by line.
It hurts lenses that need to see the whole system. Each `Lens` gets a
`granularity` attribute:

| Lens | Granularity | Why |
|------|-------------|-----|
| implementation, security, test, maintainability, observability | unit | Their yield scales with the code read |
| architecture, compatibility | subsystem, plus one whole-scope pass | Coupling and contract breaks show only across files |
| documentation | file group of docs plus public surfaces | Docs and the code they describe |

The test lens unit pairs a source unit with the test files that import it
(a grep for the module name). Otherwise "missing test" findings are guesses.

### 3. Agent prompt per unit

Changes to `build_lens_prompt`:

- **Assignment, not confinement.** Replace "confine your review to this ...
  do not investigate deeply" with: "You are assigned these files and ranges.
  Report every defect in them; there is no cap on the number of findings.
  Read any other file you need to understand them (callers, callees, types,
  configuration)." Findings outside the assignment are kept, not discarded.
  `diff-scope-filter.py` already drops findings outside the PR, and
  consolidation and dedup already merge duplicates.
- **Context map, given rather than explored.** The planner writes a
  `change-map.md` once: each in-scope file with its size and one line on its
  role (the selector already reads the diff and can produce the roles). Each
  unit agent gets the map, so it knows its neighbours without paying to
  explore. `docs/c4/` is used when it exists.
- **Baseline patterns.** Phase 1 ("establish baseline patterns") cannot come
  from one file. The map names 2 or 3 sibling files to read for conventions.
- **Explicit exhaustiveness.** "Go through the assigned code function by
  function. Before you finish, list for yourself every function in the
  assignment you did not read, and read it."

### 4. Drill down where findings are dense

A unit whose agent returns many findings (for example 6 or more), or one that
hit the budget and was harvested, probably has more defects. After the first
wave, the orchestrator splits that unit one level down (file group to file,
file to ranges) and runs a second wave only for those parts. The second-wave
agents get the first wave's findings for their part with the instruction
"already reported; find others". It stops at range level, or when a wave
returns nothing new after consolidation.

Cost then follows defect density, and the user's "down to the method" limit
is applied only where it pays.

A cheaper variant uses existing machinery. Lens sessions already persist
(`persist_session=True`, used by the harvest), so a dense unit can be resumed
with "what else is wrong in this assignment? Do not repeat the findings
above". That costs one turn on a warm cache and needs no re-split.

### 5. Pipeline changes downstream

| Area | Change |
|------|--------|
| Planner | New `orchestrator/units.py` (deterministic, unit-tested). `--select-only` prints the plan: number of agents, estimated cost, estimated wall clock |
| Caps | `--max-agents` becomes a cap on units. Add `--max-cost-usd` for the whole run. On overflow, the planner merges units (coarser slicing) instead of dropping lenses |
| `dimension_scope` | The orchestrator stamps it after the agent returns, so the agent no longer echoes it. That keeps the all-keys-required dual-harness schema unchanged when scope gains `ranges` |
| File names | Unit slug `u017-src-session` (30 characters or fewer, as the schema requires) keeps `00-raw/<lens>-<unit>.json` and the log names unique |
| `content_hash` | It includes the first contributor's dimension slug. It is only an in-run key (`apply-verdicts`, `batch-findings`), so that is safe; consolidation pass 1 already merges the same location found from two units |
| Dedup | One agent sees every survivor today. The code already marks this as a shortcut to split by file. Shard it by primary path (plus each path's direct imports) and run the shards in the pool |
| Validators | Batches of 8 already exist. More findings means more batches through the same pool |
| `--parallel` | Default 4 becomes adaptive, for example `min(16, units)`. On this 12 GB laptop, memory per `claude -p` process is the real limit; it is not measured yet |
| Simple mode | Uses the same `_dispatch_review_agents`, so it gets units with no extra work |
| Run report | New row "coverage": units planned, run, failed, drilled down, so a partial review is visible |

### 6. Wall clock

Median agent time is 300 s (measured). Unit agents read less code and are
probably faster, but that is not measured yet, so the estimates use 300 s.

| Plan for the 20k-line hub PR | Agents | Wall clock |
|------------------------------|--------|------------|
| Today: 8 lenses × 3 dimensions, parallel 4 | 24 | 30 min |
| One agent per file per lens, parallel 4 | 704 | 14.7 h (rejected) |
| Packed units of 600 lines: 34 units × 5 fine lenses + 3 coarse lenses × 3 subsystems, parallel 4 | 179 | 3.7 h |
| Same, parallel 16 | 179 | 56 min |

For discord-agent-runner#4 at round 1 (3.7k lines), about 7 units × 5 + 9 =
44 agents, or 14 minutes at parallel 16. At the mean $0.22 per agent of
the hub run, that is about $10 against about $4 today. The same review
replaced about 25 rounds of fixes.

### Delta rounds for fix churn

The tail on discord-agent-runner#4 was the full PR re-reviewed after each fix,
with each fix adding code that had its own defects. Two changes:

1. **Rounds after the first review only the delta.** The scope is
   `last-reviewed-sha..HEAD`, sliced by the same planner, plus the units that
   contain the changed hunks, for context. A fix of 50 to 200 lines gives one
   or two units: minutes, not 30 minutes. The PR-level
   `diff-scope-filter` still applies. This needs the caller (the automated
   review workflow) to pass the last reviewed sha; the orchestrator
   already accepts `--base`.
2. **The fixing session reviews its own delta before it pushes.** It runs
   the same delta review locally, so most fix-introduced defects never reach
   a GitHub round. That is a workflow change in the fixing session, not in
   this plugin.

A full re-review stays available when the delta touches most of the PR.

### Thresholds

"Large" does not need a switch. The planner always runs; a scope under one
unit gives exactly today's behaviour. The open number is `--unit-lines`. The
data so far cannot place it: findings per agent did not rise with lines per
agent in any run, so the runs only show that 830 lines per agent is too
coarse. 600 is a starting point; the experiment below picks the value.

## Validation plan (proposed, not run: it costs money)

Replay [jewzaam-labs/discord-agent-runner#4](https://github.com/jewzaam-labs/discord-agent-runner/pull/4)
at its first reviewed commit `1d0e4445`, with the review history as the
ground truth:

1. Run today's pipeline once (baseline), then the unit pipeline at
   `--unit-lines` 300, 600 and 1200.
2. Score the share of the 15 round-1 and round-2 findings (the coverage
   misses) found in one run, plus how many new validated findings appear.
3. Record agents, cost and wall clock per setting.
4. Replay three fix commits as delta rounds and check that the findings in
   later rounds on those lines appear.

Accept if the unit run finds at least 12 of the 15 round-1 and round-2
findings, within 1 hour of wall clock.

## Rollout

1. Planner plus prompt changes behind `--slicing units` (default off). Run
   the replay.
2. Sharded dedup, adaptive parallel, coverage row.
3. Drill-down wave.
4. Delta rounds in the automated review workflow (separate repo).
5. Default on when the replay passes.

## Options considered and rejected

- **More selector dimensions.** It is an LLM deciding a size problem, it is
  not repeatable between runs, and it is capped at 3 in two places. A script
  is cheaper and deterministic.
- **One agent per file for every lens.** 14.7 hours (table above), and the
  architecture and compatibility lenses lose the cross-file view they need.
- **Higher per-agent budgets.** Agents already stop at 3% to 30% of the cap.
  More budget buys nothing.
- **Reject findings outside the assigned unit.** That loses real findings.
  The scope filter and dedup already handle them.
