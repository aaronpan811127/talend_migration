# talend_migration

Declarative Automation Bundle for migrating Talend jobs to Databricks notebooks and jobs, with Snowflake staying the target (stored procedures included). There is no automatic converter: agents (Genie Code, Omnigent, Claude Code, ...) do the work, guided by skills, deterministic scripts and tests.

The migration runs in two stages:

1. **Discovery** (once, for the whole estate): inventory every Talend job, score its complexity, map dependencies, and approve a **wave plan** - a DAG of waves.
2. **Waves** (`wave_NN`, one at a time per owner, in parallel across owners): each wave is a set of jobs migrated together and delivered as one PR. A wave first runs an interactive preparation phase with a person, then converts its jobs autonomously.

## Layout

```
talend_migration/
├── AGENTS.md, CLAUDE.md               # entry point for coding agents (CLAUDE.md imports AGENTS.md)
├── databricks.yml                     # bundle: variables (catalog, landing_root, Snowflake scope/schema, lane, ...), dev/prod targets
├── .claude/skills/
│   ├── talend-migration-discovery/    # discovery and the wave plan; scripts: inventory_talend, propose_waves, check_wave_plan
│   ├── talend-wave-migration/         # convert a wave; references: conventions (all rules), component-mapping, notebook-template
│   └── talend-migration-validation/   # validate a wave: review checklist, dev run, reconciliation
├── src/operators/                     # reusable Python: config, readers, writers, snowflake, validation
├── notebooks/
│   ├── validate_wave                  # runs a wave's validation.yml
│   └── wave_NN/                       # one notebook per job task
├── resources/jobs/                    # one job YAML per migrated Talend job (wave_NN_<job>.job.yml)
├── migration/
│   ├── discovery/                     # created by discovery: inventory, dependencies, risks, decisions, wave_plan.yml
│   └── wave_NN/                       # one wave: spec, prompt.md (its conversion instructions), decisions/, inputs/,
│                                      #   progress/ (jobs.csv, checkpoint.yml, components.yml), validation/, scripts/, learnings/
├── tests/                             # static, unit (operators, scripts) and per-wave tests; run_tests notebook - see tests/README.md
├── .github/pull_request_template.md   # PR checklist, toolkit changes, cost and performance
└── pytest.ini, requirements-dev.txt   # test configuration and local test dependencies
```

## Current state

* **Discovery hasn't run yet** - there is no `migration/discovery/`; the Talend export is still to come.
* **`wave_01` is the reference wave:** example notebooks (`01_extract_load`, `02_transform`), job `wave_01_example` and its wave folder, in the preparation phase (`step: spec`). Its job `ExampleOrdersLoad` is a placeholder until real Talend exports are in `migration/wave_01/inputs/`.
* **CI isn't set up yet** - run the static tests yourself before every PR (below).

## Getting started

1. **One-time setup** - see Prerequisites.
2. **Discovery:** ask Genie Code or a coding agent to "discover the Talend estate". The `talend-migration-discovery` skill inventories the export, scores complexity with the Lakebridge Analyzer, maps dependencies with you, and drafts the wave plan in `migration/discovery/` for a person to approve.
3. **Waves:** start a wave the approved plan marks ready (`python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py --ready`), then ask for "migrate wave_NN":
   * **In Genie Code:** clone the repo into your own Git folder ([Working copy](.claude/skills/talend-wave-migration/references/conventions.md#working-copy)), add the skills (Customizations > Skills > New > Add from workspace folder, pick `<your clone>/.claude/skills`), then ask Genie Code to "migrate wave_NN".
   * **With a coding agent** (Omnigent, Claude Code, Codex, ...): start a session in a clone of the repo and ask it to "migrate wave_NN". The agent follows `AGENTS.md`; the skills take the phase from the wave's `progress/checkpoint.yml` and the wave's own instructions from `migration/wave_NN/prompt.md`.

   **Continuing a wave** works the same in both: every session - Genie Code or coding agent - starts with the resume procedure ([Resuming and handing over](.claude/skills/talend-wave-migration/references/conventions.md#resuming-and-handing-over)). The repo carries the state, so a fresh session picks up where the last one handed over. Optionally, a coding-agent session can continue the previous conversation instead (`omnigent run --fork`, or `claude --resume` on the same host - [Resuming a previous session](.claude/skills/talend-wave-migration/references/conventions.md#resuming-a-previous-session)); Genie Code sessions record no session id, so they always start fresh.

   The migration skill sets up a new wave's files from `wave_01` and the wave's plan entry. Each wave starts with an interactive preparation phase before it runs on its own ([Phases](.claude/skills/talend-wave-migration/references/conventions.md#phases)).

## Prerequisites (one-time setup)

* Snowflake secret scope (default `snowflake-dev`) with keys `account`, `user`, `password`, `role`, `warehouse`, `database`.
* A Snowflake shadow schema per developer and lane in the dev database ([Snowflake in dev](.claude/skills/talend-wave-migration/references/conventions.md#snowflake-in-dev)).
* Access to the S3 landing bucket (`landing_root`) through a Unity Catalog external location.
* In `databricks.yml`: replace the `CHANGE-ME` values (dev and prod `landing_root`, prod `snowflake_schema`) and set the workspace hosts.
* For discovery: the Databricks CLI with Lakebridge (`databricks labs install lakebridge`), and the unzipped Talend export (Export Items with all dependencies) in a Unity Catalog volume.
* For coding-agent sessions: a clone that can push branches to GitHub.

## Testing, review and deploying

* **Tests:** on Databricks, run the `tests/run_tests` notebook; locally, `pip install -r requirements-dev.txt`, then `pytest tests/static` (no Spark needed). Before every PR, run `pytest tests/static` and `databricks bundle validate --strict --target dev`. What each test checks: [tests/README.md](tests/README.md).
* **Review:** every change goes through a PR to `main` with the PR template filled in ([PRs](.claude/skills/talend-wave-migration/references/conventions.md#prs)).
* **Deploying:** dev only, one lane per wave (`--var lane=wave_NN`), and only when the wave's checkpoint has `may_deploy: true` ([Deploying](.claude/skills/talend-wave-migration/references/conventions.md#deploying)). Prod is deployed only from `main`, after review.
