# AGENTS.md

Instructions for coding agents (Claude Code, Codex, Cursor, Omnigent, ...) working in this repo. Humans: start with `README.md`.

Declarative Automation Bundle for migrating Talend jobs to Databricks notebooks and jobs, with Snowflake staying the target (stored procedures included) and the existing Postgres metadata framework staying as-is.

This repo migrates Talend jobs to Databricks in two stages: **discovery** (once, for the whole estate - inventory, complexity, dependencies and an approved wave plan) and **waves** (`wave_NN` - a set of jobs converted together, one wave per session). Everything about how - steps, rules, Git, hand-over - is in the skills. This file only says which skill to load for what you were asked, and how to map their tools to yours.

## Load the skills

Load the skill for the task you were given; it tells you what to read next.

* **Discover, assess, inventory or plan** the migration, or change the wave plan: `.claude/skills/talend-migration-discovery/SKILL.md`. Its rules are in the skill and its `references/discovery-contract.md`.
* **Migrate a wave** ("migrate wave_NN"): `.claude/skills/talend-wave-migration/SKILL.md`. Its rules, which every wave session follows, are in [conventions.md](.claude/skills/talend-wave-migration/references/conventions.md).
* **Validate a wave:** `.claude/skills/talend-migration-validation/SKILL.md`.
* **Run the waves** (orchestrate, trigger, monitor): `.claude/skills/talend-migration-orchestration/SKILL.md`.

Claude harnesses (Claude Code, Omnigent sessions on a Claude harness) discover these when the session starts in the repo clone: load them by name and read their `references/` files on demand. Other agents read the files at these paths. What you loaded doesn't change when the files do: take in a newer version only at a checkpoint, and read it again then ([Instruction changes](.claude/skills/talend-wave-migration/references/conventions.md#instruction-changes)). In a wave session you may change toolkit files under [Branch-local toolkit](.claude/skills/talend-wave-migration/references/conventions.md#branch-local-toolkit).

## Tool mapping

Some skill steps name specific tools. Use your equivalent:

| Skill says | Do this |
| --- | --- |
| `readAssetById` | Read the file. Notebooks are `.ipynb` JSON |
| `editAsset` on a notebook | Edit the `.ipynb` JSON. Keep the notebook- and cell-level `application/vnd.databricks.v1+...` metadata; a cell's title is `metadata["application/vnd.databricks.v1+cell"]["title"]`, which the tests and `components.yml` refer to |
| `createAsset` | Create the file |
| `executeCode` language `sh` / `python` | Run it in your shell / Python |
| `runDatabricksCli` `<args>` | `databricks <args>` from the repo root |
| load the `notebook-authoring` skill | Edit the `.ipynb` as above, following `references/notebook-template.md` |
| `runGit` | `git` in your own clone |
| load the `job-run-diagnosis` skill | `databricks jobs get-run <run_id>` and `databricks jobs get-run-output <task_run_id>`; read the error and the failing cell |
| "ask the user" / "tell the user" | Discovery, and a wave's Phase 1 (checkpoint `step` `setup`, `analyze` or `spec`): ask the person in the session, or stop and report back; don't guess. A wave's Phase 2 (`step` `ready` and later): don't stop - record the question as `needs_input`, add it to `blocked_on`, continue ([Phases](.claude/skills/talend-wave-migration/references/conventions.md#phases)) |

