# Tests

```
tests/
├── conftest.py        # `spark` fixture (Databricks runtime -> Databricks Connect -> local pyspark, else skip)
├── project.py         # shared helpers: paths, project rules, notebook / YAML readers
├── run_tests          # notebook: runs pytest on Databricks compute
├── unit/operators/    # unit tests for src/operators (shared, platform owner reviews)
├── waves/wave_NN/  # tests owned by the wave owner
└── static/            # static checks on code and configs, no Spark, no deploy
```

## Running

* On Databricks: open `tests/run_tests`, set `scope` (`tests`, `tests/static`, `tests/waves/wave_NN`) and run it.
* Locally or in CI, from the bundle root: `pip install -r requirements-dev.txt`, then `pytest tests/static` (no Spark needed) or `pytest` (Spark tests use Databricks Connect, or are skipped without Spark).
* Run `pytest tests/static` before every PR, and alongside `databricks bundle validate --strict --target dev`.

## Static tests (`tests/static`)

They check every wave automatically, so a new wave needs no new static tests.

| File | Checks |
| --- | --- |
| `test_python_code.py` | `src/`, `tests/` and notebook cells compile; `from operators import ...` names exist; `src/` doesn't use notebook globals; no hard-coded credentials anywhere |
| `test_notebooks.py` | notebooks live in `notebooks/wave_NN/`; overview cell; common widgets; snake_case widgets; uses operators, no direct I/O; bound SQL; warnings for literal paths, pandas/rdd, missing exit summary, TODO / [REVIEW] |
| `test_jobs.py` | file and key naming; tags; common parameter defaults; task keys, `depends_on`, no cycles; notebooks exist inside the wave folder; `run_job_task` references; every parameter read by a widget; Snowflake table parameters unqualified, no hard-coded `MIGRATION_DEV`; schedules PAUSED |
| `test_bundle_config.py` | `databricks.yml` name, include, required variables, dev/prod targets; dev `snowflake_schema` is per developer; every `${var.x}` declared |
| `test_components.py` | `components.yml` fields and statuses (`planned` needs the planned implementation; resolved components record `converted_by` - `operator`, an existing `script:<name>`, or `llm`, which must be `mapping: manual`; nothing `planned` or `needs_input` once jobs are `ready_for_review`); notebooks and cell titles exist; `[REVIEW]` cells tracked as manual; standard types documented in component-mapping.md; no `needs_input` once jobs are `ready_for_review` |
| `test_checkpoint.py` | `checkpoint.yml` required once work starts; fields and step values; `branch`/`depends_on` match the current migration branch and the shared branch merged into it; step agrees with `jobs.csv`; PRs recorded from `pr_review`; `sessions` entries complete (`omnigent_session_id`, `claude_session_id`, `harness`, ...), a claude-code session records its Claude session id and any non-Genie session at least one id, oldest first, none later than `updated.at`; agent sessions report `usage` (start, duration, tokens incl. prompt-cache reads/writes and cost as numbers or null - null warns; a claude-code session with no cache reads warns); agent sessions record `instructions`, the instruction commit they ran on (a commit not in the clone warns); `toolkit` (`base` commit, `adopted_at`, `changes` with path, commit, by, at, why and what was revalidated - only toolkit paths); `attempts` within `max_attempts`, and `retry limit reached` in `blocked_on` at the limit; warns when `needs_input` components aren't in `blocked_on` |
| `test_git_ownership.py` | branch names (`migrate/wave_NN/<YYYYMMDD-HHMM>`, `shared/<topic>/<YYYYMMDD-HHMM>`); a migration branch changes only its wave's files and toolkit files (skills, references except conventions.md, skill scripts and their unit tests) compared with `origin/main`, ignoring commits from a shared branch it merged in, and every toolkit file it changes is recorded in its checkpoint's `toolkit.changes`; warning when a shared branch touches wave files. Skipped without git or `origin/main` |
| `test_scripts.py` | `.py`/`.sh` files only in `src/`, `tests/`, `notebooks/` or `.claude/skills/<skill>/scripts/`; every skill has a `scripts/` folder and a `## Scripts` section; each script is listed there, has a docstring with `Usage:`, an `argparse` CLI whose `--help` works, and a unit test in `tests/unit/scripts/` |
| `test_agents_md.py` | `AGENTS.md` points to every skill and only to paths that exist; `CLAUDE.md` imports it; every link to a conventions.md section (docs, skills, wave files) resolves to a real heading; `AGENTS.md` and the migration skill link the core Git and hand-over sections; those procedures aren't copied back into `AGENTS.md` or the skills |
| `test_discovery.py` | once `migration/discovery/wave_plan.yml` exists: the plan follows the discovery contract (every job in one wave or excluded, a DAG, every dependency respected; approved = approver, commit, confirmed dependencies, complexity, no open questions), the approval isn't stale, and existing wave folders match their plan entries. Scripts' own rules are unit-tested in `tests/unit/scripts/` |
| `test_migration_config.py` | per-wave `jobs.csv` header, statuses, keys (unique across waves), owner; jobs.csv and job files agree; `decisions/decisions.md` table (header, dated rows, oldest first) and `decisions/open_questions.md`; `spec.md` has no Decisions or Open questions sections; `prompt.md` has one ```` ```text ```` prompt naming this wave, AGENTS.md and the repo, says whether it may deploy, never `--target prod`, its `Mode:` matches the phase, and it holds only the wave's instructions (no rules copied from AGENTS.md or the conventions, at most 150 words); the Definition of ready from step `ready` on (sign-off row by a person, open questions `None`; at `ready` also no `needs_input` components and an export for every job); `validation.yml` structure; Snowflake `actual` uses `${snowflake_schema}` and doesn't point at prod |

A failed assertion blocks review. A `UserWarning` in the summary is advisory and should be explained in the PR.

## Unit tests

* `unit/operators/`: shared operators. Use fakes for Snowflake and readers/writers; mark tests that need a real DataFrame with `@pytest.mark.spark` and take the `spark` fixture.
* `waves/wave_NN/`: the wave owner's tests. Keep testable logic (tMap expressions, filters, derivations) in plain Python modules next to the notebooks, such as `notebooks/wave_NN/transforms.py`, and test them here. Add wave-specific wiring checks too (see `waves/wave_01`).
* Name wave test files `test_wave_NN_*.py` so failures are easy to attribute.
