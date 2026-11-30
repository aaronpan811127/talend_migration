---
name: talend-wave-migration
description: Convert one wave (wave_NN - a set of Talend jobs migrated together, grouped by job pattern, dependencies or another rule) into the talend_migration bundle - read Talend .item exports, set up the wave files, write the parameterized notebook and one job YAML per Talend job using src/operators. Read when the user asks to migrate, convert, analyze, or scaffold a Talend job or wave.
---

# Talend wave migration

## Migration context

This Declarative Automation Bundle migrates Talend jobs to Databricks notebooks and jobs as a **lift-and-shift**: the same behaviour, sources and targets - no refactoring or redesign. What stays as it is:

* **Snowflake stays the target.** Converted jobs write the same Snowflake tables and call the same Snowflake stored procedures as the Talend jobs.
* **The Postgres metadata framework stays as-is.** Whatever the Talend jobs read and write in the existing Postgres metadata framework (job control, parameters, audit, ...) keeps working unchanged: converted jobs read and write it the same way, and nobody migrates, replaces or redesigns it. Dev runs use the Postgres instance agreed for dev, never the production one.

**In this skill:** convert each component exactly as its row in [component-mapping.md](references/component-mapping.md) says - Snowflake, stored procedures and the Postgres metadata framework included - and nothing more. A Talend behaviour that looks worth improving is recorded in `decisions/decisions.md`, not changed.

Converts **one wave** (`wave_NN`): its Talend jobs become notebooks and job YAMLs built on `src/operators`. Several people convert waves in parallel, so stay inside your wave's files ([Ownership](references/conventions.md#ownership-avoids-merge-conflicts)).

A wave runs in two phases ([Phases](references/conventions.md#phases)); the checkpoint's `step` says which one you are in:

* **Phase 1 - Preparation (interactive), Steps 0-3 and the gate:** work with the person and ask rather than guess, until the [Definition of ready](references/conventions.md#definition-of-ready) holds.
* **Phase 2 - Conversion (autonomous), Steps 4-7:** convert from the wave folder alone - low-risk choices go in `decisions/decisions.md` as `agent`, anything else becomes `needs_input` and you carry on ([Retry limit](references/conventions.md#retry-limit)).

Read first:

* [references/conventions.md](references/conventions.md) - all the rules: Git, checkpoint, decisions, resume and hand-over, Snowflake and Postgres in dev, review checklist, definition of done. **Always read.**
* [references/component-mapping.md](references/component-mapping.md) - Talend components and Java expressions to PySpark and operators.
* [references/notebook-template.md](references/notebook-template.md) - the cell structure of a wave notebook.
* [references/genie-code.md](references/genie-code.md) - what differs when you run in Genie Code.
* The wave's `prompt.md` - its own conversion instructions, every session.

Convert deterministically wherever you can ([Deterministic first](references/conventions.md#deterministic-first)), report what each session used ([Cost and performance](references/conventions.md#cost-and-performance)), and change skills, references or scripts only as [Branch-local toolkit](references/conventions.md#branch-local-toolkit) changes.

## Scripts

In `scripts/` ([Reusable scripts](references/conventions.md#reusable-scripts)). Run from the repo root with `python .claude/skills/talend-wave-migration/scripts/<name>.py --help`; check their output like your own work.

| Script | What it does | When to use it |
| --- | --- | --- |
| _(none yet)_ | | |

## Step 0 - Locate and resume

* `<root>` = the folder three levels above this skill; `<root>/databricks.yml` has `bundle.name: talend_migration`.
* Get the wave id (`wave_NN`); `migration/<wave>/progress/jobs.csv` lists its jobs and owner. In Phase 1, if the user isn't the owner, say so and stop unless they confirm.
* In your own clone ([Working copy](references/conventions.md#working-copy)), on the wave's branch ([Branches](references/conventions.md#branches)), run the resume procedure ([Resuming and handing over](references/conventions.md#resuming-and-handing-over)) and note the instruction commit you start on ([Instruction changes](references/conventions.md#instruction-changes)).
* Keep [the checkpoint](references/conventions.md#checkpoint) current after every step, and record what is decided in [Decisions](references/conventions.md#decisions).

## Step 1 - Read the Talend exports

* The `.item` exports are in `migration/<wave>/inputs/`; if it's empty, ask the person for them.
* Walk through each export with the person: components and their flow (including tRunJob children and triggers), context variables per environment, connections, SQL and stored procedure calls, tMap expressions, filters, joins and lookups. A job whose flow differs from the others may belong in another wave or need a parameter-controlled branch - report it.
* Record every component in `progress/components.yml` ([Component status file](references/conventions.md#component-status-file)) with a mapping from [component-mapping.md](references/component-mapping.md) and a planned implementation (`status: planned`). Anything without a clear mapping (tJava*, custom routines, unknown components) is `needs_input` with the question in `reason`: ask, record the answer, and make it `planned` or `deferred`.

## Step 2 - Set up the wave files (first time only)

Start only a wave that `check_wave_plan.py --ready` lists; its jobs and grouping come from its entry in `migration/discovery/wave_plan.yml`. Never overwrite existing files, and show the person the list before creating them. Based on `wave_01`:

* `notebooks/<wave>/` - one notebook per job task, split by Talend subjob ([notebook-template.md](references/notebook-template.md)); `resources/jobs/<wave>_<talend_job_snake>.job.yml` - one per Talend job; `tests/waves/<wave>/`.
* `migration/<wave>/` - the [Wave folder](references/conventions.md#wave-folder) with placeholders reset: `progress/jobs.csv` lists exactly the plan entry's jobs (`status: analyzing`), the checkpoint has `may_deploy: false`, `prompt.md` holds only the conversion instructions given for its jobs, the spec's "Why these jobs are one wave" is the plan's `grouping`, and each job's export is copied into `inputs/`.

## Step 3 - Write the spec

* `spec.md` from Step 1, short and factual: flow (source -> steps -> targets), parameters, Snowflake objects and procedures, variances between jobs. Open questions go in `decisions/open_questions.md`, answers in `decisions/decisions.md`.
* Draft `validation/validation.yml` (one check per target), and agree which Talend runs validation compares against.

## Gate - Ready for autonomous conversion (end of Phase 1)

* Go through the [Definition of ready](references/conventions.md#definition-of-ready) with the person and close what's left.
* With their confirmation: their sign-off row in `decisions/decisions.md`, `step: ready`, and `may_deploy` as they decide.
* Run the tests (they check the gate), then commit and push with their OK. From here on, sessions run without a person.

## Step 4 - Convert the notebook (Phase 2 - autonomous)

Set `step: convert` and the jobs to `converting`. From here on, decide from the wave folder or record `needs_input` and move on.

* Follow [notebook-template.md](references/notebook-template.md) and [component-mapping.md](references/component-mapping.md). Context variables become widgets and job parameters; connections become secret lookups - never hard-code credentials or hosts.
* All I/O and Snowflake calls go through `src/operators`; Snowflake configs use `schema=p["snowflake_schema"]` with unqualified table parameters ([Snowflake in dev](references/conventions.md#snowflake-in-dev)). Transformations are inline PySpark DataFrame code.
* A missing operator: don't write ad-hoc I/O or change `src/operators` - mark the component `needs_input` with the proposed signature, and carry on.
* tJava / tJavaRow: translate to PySpark, prefix the cell title with `[REVIEW]`, record it as `mapping: manual`; it stays `needs_input` until a person reviews it (`reviewed_by`).
* Update each component as you implement it ([Component status file](references/conventions.md#component-status-file)), including `converted_by` and any `semantic_deltas`. A translation needed a second time becomes a mapping row or a script.
* Never run against Snowflake production objects; don't change a notebook's language.

## Step 5 - Job YAMLs

* One file per Talend job ([Naming](references/conventions.md#naming), [Parameters](references/conventions.md#parameters)): one task per notebook, chained with `depends_on`; parameter values from the job's context variables; TAC triggers become a `schedule` with `pause_status: PAUSED`.
* tRunJob children become tasks, not notebooks - unless they are in another wave (`run_job_task`).

## Step 6 - Tests and review checks

* Add tests for this wave's helpers and wiring in `tests/waves/<wave>/`.
* Run `pytest tests/static tests/waves/<wave>` ([Tests](references/conventions.md#tests)) and `databricks bundle validate --strict --target dev`; fix every failure, and fix or explain every warning.
* Go through the [Review checklist](references/conventions.md#review-checklist) items the tests can't judge.

## Step 7 - Update status and hand off

* `progress/jobs.csv` status `validating`; checkpoint `step: validate` and `next`.
* Hand over and open the PRs ([Resuming and handing over](references/conventions.md#resuming-and-handing-over), [PRs](references/conventions.md#prs)); summarize the files changed and every `needs_input` / `deferred` component with its reason.
* Continue with the `talend-migration-validation` skill.

## Do not

* Break the Git rules in [PRs](references/conventions.md#prs), or edit files outside your wave ([Ownership](references/conventions.md#ownership-avoids-merge-conflicts)) - toolkit files only as [Branch-local toolkit](references/conventions.md#branch-local-toolkit) changes.
* Weaken or skip a test to make it pass - raise a rule that doesn't fit as a shared change.
* Deploy to `prod`, unpause schedules, or write to the Snowflake objects the Talend job writes in production.
