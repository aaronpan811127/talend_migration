# Discovery contract

What the discovery phase produces, in `migration/discovery/`. These files are the hand-off from discovery to the waves: a person or the orchestration skill (a thin controller) starts waves from an approved `wave_plan.yml`. `scripts/check_wave_plan.py` and `tests/static/test_discovery.py` enforce the rules below.

## Folder

| Path | Holds | Written by |
| --- | --- | --- |
| `inventory.yml` | every Talend job in the export, with its file hash and what the export says about it | `scripts/inventory_talend.py`; `complexity` filled from the Lakebridge report |
| `dependencies.yml` | job-to-job dependencies, each with its provenance | the inventory script (observed and derived edges); people and agents add inferred edges |
| `wave_plan.yml` | the wave DAG: waves, their jobs, grouping rule and `depends_on`; approval | `scripts/propose_waves.py` drafts it; refined with a person; approved by a person |
| `lakebridge/` | the raw Lakebridge Analyzer report (`.json`, and `.xlsx` if small enough to commit) | `databricks labs lakebridge analyze` |
| `risks.md` | semantic risk register: undocumented logic, tJava code, external calls, ordering assumptions, side effects | agent and people |
| `decisions/decisions.md`, `decisions/open_questions.md` | decisions: a table `\| Date \| Decision \| Why \| Decided by \|`, one row each, newest last; open questions: one bullet each, or `None` | agent and people |

The Talend export itself (unzipped `.item` / `.properties` files) usually stays out of Git - keep it in a Unity Catalog volume and record its location in `inventory.yml`. Waves later copy the exports of their own jobs into `migration/wave_NN/inputs/`.

## `inventory.yml`

```yaml
source:
  location: /Volumes/main/talend/exports/2026-11-29   # where the unzipped export was scanned
  files: 42                                           # .item files scanned
jobs:
  - job: ExampleOrdersLoad          # Talend job name (from the file name)
    version: "0.1"                  # the highest version in the export; older versions are listed in skipped_versions
    file: process/Orders/ExampleOrdersLoad_0.1.item   # relative to source.location
    sha256: <64 hex characters>     # identifies the exact source version migrated
    component_count: 5
    components: {tFileInputDelimited: 1, tSnowflakeOutputBulkExec: 1, tSnowflakeRow: 1}
    child_jobs: [ChildJob]          # tRunJob targets
    tables_read: [SRC_ORDERS]
    tables_written: [STG_ORDERS]
    needs_review: [tSnowflakeRow_1, tJavaRow_1]   # components whose tables or logic the parser can't read (SQL, Java)
    contexts: [s3_path, stage_table]
    complexity: MEDIUM              # LOW | MEDIUM | HIGH | VERY_HIGH, from the Lakebridge Analyzer; null until filled
    skipped_versions: ["0.0"]
```

Re-running the inventory script keeps `complexity` for a job whose `sha256` didn't change, and resets it to `null` when the file changed - the old score no longer describes it.

## `dependencies.yml`

```yaml
edges:
  - job: ReportOrders        # this job ...
    on: ExampleOrdersLoad    # ... depends on this one (must run or be migrated after it)
    kind: table              # child_job | table | schedule | other
    via: STG_ORDERS          # the table, or what links them
    provenance: derived      # observed | derived | inferred
    confirmed_by: null       # email of the person who confirmed it; required for derived and inferred edges before approval
```

| Provenance | Meaning | Confirmation |
| --- | --- | --- |
| `observed` | stated in the export (a tRunJob calling a child job) | not needed |
| `derived` | computed from export facts (one job writes a table another reads) - can be a coincidence, e.g. the same table name in different schemas | a person confirms it |
| `inferred` | judgement by an agent or person (schedules, TAC execution plans, files passed between jobs) | a person confirms it |

## `wave_plan.yml`

```yaml
status: proposed           # proposed | approved
approved_by: null          # a person's email, when approved
approved_at: null          # UTC YYYY-MM-DDTHH:MMZ
approved_commit: null      # the commit whose inventory, dependencies and plan were approved
waves:
  - wave: wave_02
    grouping: "same component pattern (S3 -> Snowflake stage -> procedure)"   # becomes the wave spec's 'Why these jobs are one wave'
    jobs: [ExampleOrdersLoad, ChildJob]
    depends_on: []         # waves that must be done first
    complexity: MEDIUM     # the highest complexity of its jobs
excluded:
  - job: OldJob
    reason: retired in 2025, no consumers
```

Rules:

1. Every job in `inventory.yml` is in exactly one wave or in `excluded` (with a reason); no wave lists an unknown job.
2. Wave ids are `wave_NN`, unique; `depends_on` lists existing waves, never the wave itself; the waves form a DAG (no cycles).
3. Every dependency is respected: for an edge `job -> on`, both jobs are in the same wave, or the wave of `on` is reachable from the wave of `job` through `depends_on`. Edges whose `on` isn't in the inventory are an error (an external dependency is recorded in `risks.md`).
4. `approved` needs `approved_by` (email), `approved_at`, `approved_commit`, every derived and inferred edge confirmed, every job's `complexity` filled, and `decisions/open_questions.md` saying `None`.
5. An approval is bound to its commit: if `inventory.yml`, `dependencies.yml` or the waves/excluded part of `wave_plan.yml` changed after `approved_commit`, the approval is stale - set `status: proposed` and approve again.
6. Once the plan is approved, each `migration/wave_NN/` that exists matches its plan entry: its `progress/jobs.csv` lists exactly the plan's jobs. A wave not in the plan is a warning (for example a reference wave created before the plan).

## Starting waves (controller contract)

A wave may start - the wave migration skill creates its folder and `progress/jobs.csv` from its plan entry - when the plan is `approved` and every wave in its `depends_on` is done (all its jobs `done` in `progress/jobs.csv`). Conversion may start earlier against a frozen upstream when a person records that decision; final acceptance still waits for upstream.

`python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py --ready` lists the waves that may start now. The orchestration skill is that thin controller: it reads the approved plan, applies this rule, and gets each ready wave going - its owner runs the interactive first part with an agent ("migrate wave_NN"; the wave migration skill creates the wave from its plan entry), and the controller starts the wave's autonomous sessions after that and monitors them. Everything else stays in the wave folder.
