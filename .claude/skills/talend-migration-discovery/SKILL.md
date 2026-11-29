---
name: talend-migration-discovery
description: Discover a Talend estate before any wave starts - inventory every job from the Talend export, score complexity with the Lakebridge Analyzer, map job-to-job dependencies with provenance, and produce an approved wave plan (a DAG of waves) that a person or thin controller uses to start waves. Read when the user asks to discover, assess, inventory, scope or plan a Talend migration, or to create or change the wave plan.
---

# Talend migration discovery

The estate-level phase that comes before any wave. It answers: which jobs exist (and which exact version), how complex each is, what depends on what, and which jobs migrate together in which order. Its output, `migration/discovery/`, is the contract the waves start from - format and rules in [references/discovery-contract.md](references/discovery-contract.md). **Always read it.**

This is not a wave's Phase 1. A wave's Phase 1 prepares one wave in depth; discovery plans all of them. The waves' rules - Git, ownership, decisions, hand-over - are in [conventions.md](../talend-wave-migration/references/conventions.md) (with a skill loader, read `references/conventions.md` from the `talend-wave-migration` skill); they apply here too.

Principles:

* **Deterministic first** ([conventions, Deterministic first](../talend-wave-migration/references/conventions.md#deterministic-first)): the Lakebridge Analyzer and the scripts below produce the inventory, the observed and derived dependencies and a draft plan; you add only what they can't see, and mark it `inferred`.
* **Evidence, not summaries:** every job carries the `sha256` of the file it was read from; every dependency says where it came from; every unknown goes in `risks.md` or `decisions/open_questions.md`, never into a silent assumption.
* **Interactive with a person:** discovery decides scope and order for the whole migration. Ask about anything the export can't settle (schedules, retired jobs, shared tables), record each answer in `decisions/decisions.md`, and let a person approve the plan.

## Scripts

In `scripts/` (rules: [Reusable scripts](../talend-wave-migration/references/conventions.md#reusable-scripts)). Run from the repo root with `python .claude/skills/talend-migration-discovery/scripts/<name>.py --help`; check their output like your own work.

| Script | What it does | When to use it |
| --- | --- | --- |
| `inventory_talend.py` | reads the unzipped export's `.item` files; writes `inventory.yml` (jobs, hashes, components, child jobs, tables, contexts) and `dependencies.yml` (observed and derived edges), keeping earlier complexity, inferred edges and confirmations | Step 2, and whenever the export changes |
| `propose_waves.py` | drafts `wave_plan.yml`: child jobs together, dependency levels, same component pattern grouped, `--max-jobs` per wave | Step 5 |
| `check_wave_plan.py` | checks the plan against the inventory and dependencies (contract rules 1-5, stale approval); `--ready` lists the waves that may start | Steps 5-7, and before starting any wave |

## Step 0 - Locate and branch

* `<root>` = the folder three levels above this skill (`<root>/.claude/skills/talend-migration-discovery`). Discovery files are shared: work on a `shared/discovery/<UTC YYYYMMDD-HHMM>` branch with its own PR ([Branches](../talend-wave-migration/references/conventions.md#branches)). Genie Code: ask before creating the branch, committing or pushing.
* If `migration/discovery/` exists, read it first: `decisions/`, `risks.md`, `wave_plan.yml` status. An approved plan is changed only on purpose - every change makes it `proposed` again (contract rule 5).

## Step 1 - Get the export

* Ask the person for a full export: Talend Studio > Job Designs > Export Items > **Include All Dependencies** (per project). Unzip it - the Analyzer and the inventory script read only unzipped `.item` / `.properties` files.
* Put it in a Unity Catalog volume (for example `/Volumes/<catalog>/<schema>/talend_exports/<YYYY-MM-DD>/`), not in Git, unless the person says it may be committed. Record where it is and when it was exported in `decisions/decisions.md`.

## Step 2 - Inventory and dependencies (deterministic)

* `python .claude/skills/talend-migration-discovery/scripts/inventory_talend.py --export-dir <export> --out-dir migration/discovery` (try `--dry-run` first).
* Read its warnings: zip files not scanned, unreadable files, child jobs missing from the export (export again with dependencies, or record them as external in `risks.md`).
* Check a few jobs by opening their `.item` files: are the components, child jobs and tables right? The parser was checked on a synthetic export only - record anything it misses in `decisions/decisions.md` (with the Talend version) and fix the script as a toolkit change.

## Step 3 - Complexity (Lakebridge Analyzer)

* Install once: `databricks labs install lakebridge`. Run: `databricks labs lakebridge analyze --source-tech <Talend> --source-directory <export> --report-file migration/discovery/lakebridge/analyzer --generate-json true` (check `--help` for the exact `--source-tech` value).
* Keep the JSON (and the Excel report if small) in `migration/discovery/lakebridge/`. Copy each job's level into `inventory.yml` `complexity` as `LOW`, `MEDIUM`, `HIGH` or `VERY_HIGH`.
* Lakebridge scores Talend jobs from component count, sources and targets, joins, lookups and function-call density, and flags complex nodes such as ChangeCapture. It doesn't convert Talend jobs.

## Step 4 - What the export can't show

Work through these with the person and record each answer:

* `needs_review` components (SQL in `*Row` and `*SP` components, Java, shell): which tables do they read and write? Add the dependencies as `inferred`.
* Schedules and execution plans (TAC, cron, external schedulers): add `schedule` edges as `inferred`.
* Files or tables shared with systems outside the export: `risks.md`.
* Jobs that are retired, duplicated or out of scope: `excluded` in the plan, with a reason.
* Confirm each `derived` table dependency (the same table name can mean different schemas): set `confirmed_by` to the person's email - or delete the edge and record why.

Also write `risks.md`: undocumented logic, tJava code, external calls, ordering assumptions, side effects, Talend features with no mapping row yet.

## Step 5 - Draft and refine the wave plan

* `python .claude/skills/talend-migration-discovery/scripts/propose_waves.py --discovery-dir migration/discovery` drafts `wave_plan.yml` (status `proposed`).
* Refine it with the person: move jobs between waves, rename the `grouping` in plain words (it becomes each wave's "Why these jobs are one wave"), add `excluded` jobs, order early waves by business value or risk. Record each choice in `decisions/decisions.md`.
* After every edit run `check_wave_plan.py` and fix every problem - in particular a dependency that a wave doesn't `depends_on`.

## Step 6 - Approval

* Close every open question (`decisions/open_questions.md` says `None`), confirm every derived and inferred edge, fill every complexity, and commit.
* Ask the person to approve that commit: set `status: approved`, `approved_by` (their email), `approved_at` (UTC), `approved_commit` (the commit they reviewed), and add the matching row to `decisions/decisions.md`. Run `check_wave_plan.py` again - it fails if anything changed after `approved_commit`.
* Commit, push and open the shared PR; a human reviews and merges it.

## Step 7 - Starting waves

* `python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py --ready` lists waves that may start: the plan is approved, the wave has no folder yet, and every wave in its `depends_on` is done.
* Start a ready wave with the `talend-wave-migration` skill (Step 2 creates its folder and `progress/jobs.csv` from the wave's plan entry), or let a thin controller do the same ([contract, Starting waves](references/discovery-contract.md#starting-waves-controller-contract)).
* Later changes to the plan (a job moved, a wave split) go through the same steps: edit, check, approve again.

## Do not

* Start a wave from a plan that isn't approved, or approve a plan yourself - approval is a person's step.
* Treat a derived or inferred dependency as fact before a person confirms it.
* Commit sensitive Talend exports or credentials found in context files.
* Convert jobs here - that is the waves' work.
