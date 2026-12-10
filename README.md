# talend_migration

Declarative Automation Bundle for migrating Talend jobs to Databricks notebooks and jobs, with Snowflake staying the target (stored procedures included) and the existing Postgres metadata framework staying as-is.

The migration runs in two stages: **discovery** (once, for the whole estate - inventory, complexity, dependencies and an approved wave plan) and **waves** (`wave_NN` - a set of jobs converted together, one wave per session). Agents (Genie Code, Omnigent, Claude Code, ...) do the work; everything about how - steps, rules, Git, hand-over - is in the skills. This README only says which skill does what and how to start. Coding agents start with `AGENTS.md`.

## What to ask for

Each task has its own skill in `.claude/skills/`; ask for the task and the agent loads it.

* **Discover, assess, inventory or plan** the migration, or change the wave plan - "discover the Talend estate": `talend-migration-discovery`. Do this first.
* **Migrate a wave** - "migrate wave_NN", for a wave the approved plan marks ready: `talend-wave-migration`.
* **Validate a wave** - "validate wave_NN": `talend-migration-validation`.
* **Run the waves** - "orchestrate the waves", in an Omnigent session: `talend-migration-orchestration`. Starts a session for each wave that can run on its own, tells people what needs them, and repeats until every wave is done.

## Start a session

* **Genie Code:** clone the repo into your own Git folder and add the skills (Customizations > Skills > New > Add from workspace folder, pick `<your clone>/.claude/skills`).
* **Coding agent** (Omnigent, Claude Code, Codex, ...): start a session in a clone of the repo; it follows `AGENTS.md`, which loads the skills.

## One-time setup

* Snowflake secret scope (default `snowflake-dev`) with keys `account`, `user`, `password`, `role`, `warehouse`, `database`.
* A Snowflake shadow schema per developer and lane in the dev database.
* Access to the S3 landing bucket (`landing_root`) through a Unity Catalog external location.
* In `databricks.yml`: replace the `CHANGE-ME` values and set the workspace hosts.
* The unzipped Talend export (Export Items with all dependencies) in a Unity Catalog volume.
* For coding-agent sessions: a clone that can push branches to GitHub.

## Current state

* **Discovery hasn't run yet** - there is no `migration/discovery/`; the Talend export is still to come.
* **`wave_01` is the reference wave** - its job `ExampleOrdersLoad` is a placeholder until real Talend exports arrive.
* **CI isn't set up yet** - run the static tests yourself before every PR ([tests/README.md](tests/README.md)).
