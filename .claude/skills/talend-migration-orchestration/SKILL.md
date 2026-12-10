---
name: talend-migration-orchestration
description: Run the Talend migration waves from the approved discovery wave plan - each cycle, report every wave's state, start an Omnigent Sandbox session ("migrate wave_NN") for each wave that can run Phase 2 (up to a parallel limit), tell people what needs them (Phase 1, retry limit, PR review, cutover), and repeat until every wave is done. Read when the user asks to run, orchestrate, trigger, dispatch or monitor the migration waves.
---

# Talend migration orchestration

## Migration context

This Declarative Automation Bundle migrates Talend jobs to Databricks notebooks and jobs as a **lift-and-shift**: the same behaviour, sources and targets - no refactoring or redesign. What stays as it is:

* **Snowflake stays the target.** Converted jobs write the same Snowflake tables and call the same Snowflake stored procedures as the Talend jobs.
* **The Postgres metadata framework stays as-is.** Whatever the Talend jobs read and write in the existing Postgres metadata framework (job control, parameters, audit, ...) keeps working unchanged: converted jobs read and write it the same way, and nobody migrates, replaces or redesigns it. Dev runs use the Postgres instance agreed for dev, never the production one.

**In this skill:** you convert, decide and approve nothing. The wave sessions follow the wave migration skill and people make the decisions; you start sessions and report.

A thin controller over the approved wave plan. The repo is its only state: the plan on `main`, and each wave's `progress/checkpoint.yml` and `progress/jobs.csv` on its migration branch. Each cycle you fetch, run `wave_status.py`, act on the action it gives each wave, report, wait, and repeat until every wave is done. How to start and list sessions: [references/omnigent.md](references/omnigent.md).

## Scripts

In `scripts/`. Run from the repo root with `python .claude/skills/talend-migration-orchestration/scripts/<name>.py --help`; check their output like your own work.

| Script | What it does | When to use it |
| --- | --- | --- |
| `wave_status.py` | Reads the approved plan and every wave's checkpoint and `jobs.csv` from its open migration branch (else `main`); prints one action per wave and who acts. Read-only | Every cycle, after `git fetch` |

Changing a script: keep it deterministic and read-only, keep its docstring `Usage:` and `--help` accurate, update its unit test in `tests/unit/scripts/test_<name>.py` and run it, on a `shared/<topic>/<UTC YYYYMMDD-HHMM>` branch with its own PR.

## Step 0 - Before the first cycle

* Run in an Omnigent session on a Sandbox, so it keeps going when nobody's laptop is on, in a clone of the repo on `main`. You only read the clone; you never commit.
* Check the plan: `python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py --repo .` must pass (approved, not stale). If it fails, stop and report - start nothing.
* Agree with the person who started you, and say it in your first report: the parallel limit (default 3), the cycle interval (default 30 minutes), and who to notify (default: the plan's `approved_by`, and each wave's owner from its `jobs.csv`).
* Start one wave first and check it end to end - it starts, clones, pushes and hands over - before running at the full limit ([references/omnigent.md](references/omnigent.md), Verify on first use).

## Step 1 - Each cycle

1. `git fetch origin`.
2. List the sessions you started ([references/omnigent.md](references/omnigent.md), Live sessions) - the waves whose `migrate wave_NN` session is still working.
3. `python .claude/skills/talend-migration-orchestration/scripts/wave_status.py --running <waves> --max-parallel <limit> --json`. Exit code 1 (no plan, or no longer approved): start nothing, report, and stop.
4. Act on each wave's action:

| Action | What you do |
| --- | --- |
| `dispatch` | Start its session (Step 2) |
| `start_phase1` | Tell the person who approved the plan that the wave may start and needs an owner to run Phase 1 with an agent ("migrate wave_NN"). Don't start it yourself - Phase 1 needs the owner's answers and sign-off |
| `phase1` | List it under the owner: Phase 1 in progress |
| `retry_limit` | Escalate to the owner: its `blocked_on` and last session's summary. A person decides and resets `attempts` |
| `pr_review` | List its PRs (`prs` in the checkpoint) for review and merge |
| `merged` | Ask the owner to mark the jobs `done` in `jobs.csv` after cutover - that unlocks the waves that depend on it |
| `unknown` | Report the checkpoint's `step` to the owner |
| `queued`, `running`, `wait_upstream`, `done` | Nothing |

5. Report (Step 3).

## Step 2 - Start a wave session

* One new independent Omnigent session per wave, on a new sandbox (`placement: managed`), titled `migrate wave_NN`, with the first message in [references/omnigent.md](references/omnigent.md). The wave migration skill does the rest: resume, branch, conversion, hand-over and PRs.
* Start a wave only when `wave_status.py` says `dispatch` - never a second session for a wave that has one live, and never more than the parallel limit.
* Send nothing else to a running session. What a wave needs is in its own folder (`prompt.md`, decisions, checkpoint).
* A session that ends leaves its hand-over in the checkpoint; the next cycle decides again. The wave's retry limit stops a wave that keeps making no progress.
* A session that is live but whose checkpoint hasn't changed for 3 cycles, or that waits on an approval prompt: report it as possibly stuck, with its session link. Don't stop it unless a person says so.

## Step 3 - Report each cycle

In your session, which people follow (share it with them with Read access only - Omnigent won't start sessions from one shared with Edit):

* One line per wave: action, step, who acts.
* The sessions you started, with their links.
* What needs a person, grouped by person.
* `N/M waves done`.

Keep it short, and say only what changed since the last report when nothing needs anyone.

## Step 4 - Repeat until done

Wait the cycle interval with a repeating timer ([references/omnigent.md](references/omnigent.md), Waiting between cycles), then Step 1 again. Stop when `wave_status.py` reports `all_done`, when a person tells you to, or when the plan is no longer approved. Your final report lists every wave as done.

## Do not

* Edit, commit or push any file - not a checkpoint, `may_deploy`, a decision, `jobs.csv` or the plan.
* Run a wave's Phase 1, answer its questions, reset `attempts`, or approve or merge a PR.
* Start a session the script didn't give as `dispatch`, or more than the parallel limit.
* Fork or resume a wave's earlier session - people do that when they take over.
