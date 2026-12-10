# End-to-end demo

A synthetic Talend estate for showing the whole migration: discovery, orchestration, each wave's conversion, and validation. **Demo data only** - a hand-written retail order pipeline, not a real export.

**Demo deviation:** there is no Snowflake and no Postgres. Unity Catalog schemas stand in for them, and the wave owners tell the agent so in Phase 1 (below). Everything else follows the skills as written.

| Schema in `adf_test_catalog` | Stands in for |
| --- | --- |
| `talend_demo_landing` | volumes `talend_export` (the export, plus `snowflake_ddl/procedures.sql` from the "Snowflake owner") and `source_files` (CSVs for 2026-11-23 and 2026-11-24) |
| `talend_demo_sf_prod` | Snowflake PROD: 14 tables and 4 procedures, filled by a reference Talend run for both dates - validation's expected side |
| `talend_demo_sf_dev` | a Snowflake dev shadow schema: the same tables (empty) and its own copy of the procedures - where converted jobs write |
| `talend_demo_pg_prod` | the Postgres metadata framework, prod: `etl_job_control`, and the Talend run's `etl_audit` rows |
| `talend_demo_pg_dev` | its dev instance: `etl_job_control`, and `etl_audit` for dev runs |

The estate: 12 jobs (13 `.item` files) - five loads (file -> stage -> procedure), three fact builds, a daily master job with two `tRunJob` children, and a retired export.

## Set up (once, ~4 minutes)

Run the demo in **its own copy of the repo** (a fork, or a new GitHub repo pushed from a clone): discovery and every wave open PRs to `main` and write `migration/discovery/` and `migration/wave_NN/`, which must not reach the real repo.

In a notebook on serverless (or DBR 17+), with your clone's path:

```python
import sys; sys.path.insert(0, "<your clone>/demo")
import setup_demo
setup_demo.setup(spark, "adf_test_catalog", "talend_demo_")           # reset_dev=True empties what converted jobs wrote
```

Re-running rebuilds the files and the prod side; the dev side is kept unless `reset_dev=True`.

## 1. Discovery

Ask: "discover the Talend estate - the export is in `/Volumes/adf_test_catalog/talend_demo_landing/talend_export/`; for the demo, skip the Lakebridge Analyzer and I'll give the complexity."

The draft has 8 waves. What the person decides - all in [answer_key.yml](answer_key.yml), which a test checks against the parsed export:

| The agent shows | The person decides | Why it matters |
| --- | --- | --- |
| 10 derived edges from `DailyMaster` via `ETL_AUDIT` | keep `FactSalesBuild` and `CustomersLoad` (its audit query checks them), remove the other 8 | the shared Postgres audit table isn't a data dependency - left in, it puts reporting behind every wave |
| `FactSalesBuild` reads `ORDERS`, `DIM_CUSTOMER`, `DIM_PRODUCT` with no writer; `FactReturnsBuild` reads `RETURNS` | add 6 inferred edges from `snowflake_ddl/procedures.sql` | tables written by procedures are invisible to the parser |
| `OrdersLoad` 0.1 and 0.2 | 0.2 is in production (parser already picks it) | version selection |
| `LegacyExport` | exclude: retired | every job is in a wave or excluded |
| `complexity: null` | the values in the answer key | no Lakebridge in the demo |

Target plan: `wave_02` loads (5 jobs) -> `wave_03` facts (3) -> `wave_04` daily reporting (3). Approve it (approver, time and commit), merge the discovery PR.

## 2. Orchestrate

In an Omnigent session on a Sandbox, private or shared read-only: "orchestrate the waves, parallel limit 1, cycle every 10 minutes". It reports `wave_02: start_phase1` - a person has to run Phase 1.

## 3. Each wave: Phase 1 with its owner

The owner asks an agent to "migrate wave_NN" and works through Phase 1. Give it these conversion instructions (they go in the wave's `prompt.md`):

* DEMO: there is no Snowflake or Postgres. Snowflake is `adf_test_catalog.talend_demo_sf_dev` (tables and procedures, called with `spark.sql("CALL ...")`); write it with `write_delta` / `spark.sql` instead of the Snowflake operators.
* DEMO: the Postgres metadata framework is `adf_test_catalog.talend_demo_pg_dev` (`etl_job_control`, `etl_audit`); read and write it with `spark.table` / `write_delta` instead of `read_jdbc` / `write_jdbc` - same tables, columns and values.
* DEMO: source files are in `/Volumes/adf_test_catalog/talend_demo_landing/source_files/<entity>/business_date=<date>/`.

Things to watch for: `OrderLinesLoad`'s HALF_EVEN rounding (36 fact rows differ under HALF_UP), the `tFilterRow` that drops cancelled orders, `CustomerEnrichment`'s `tJavaRow` (a `[REVIEW]` cell), and `DailyMaster`'s children becoming tasks. For the demo, the owner sets `may_deploy: true` (dev only) at the gate.

At `step: ready` the orchestrator starts the wave's Phase 2 session by itself.

## 4. Validate

"validate wave_NN" - the wave's `validation/validation.yml` compares the stand-ins with `type: table`, for both business dates, for example:

```yaml
checks:
  - name: fact_sales
    expected: {type: table, table: adf_test_catalog.talend_demo_sf_prod.fact_sales}
    actual: {type: table, table: adf_test_catalog.talend_demo_sf_dev.fact_sales}
    keys: [ORDER_ID, LINE_NO]
  - name: etl_audit
    expected: {type: table, table: adf_test_catalog.talend_demo_pg_prod.etl_audit, filter: "job_name = 'FactSalesBuild'"}
    actual: {type: table, table: adf_test_catalog.talend_demo_pg_dev.etl_audit, filter: "job_name = 'FactSalesBuild'"}
    keys: [JOB_NAME, BUSINESS_DATE]
    ignore_columns: [RUN_TS]
```

Run the converted jobs for 2026-11-23, then 2026-11-24, before validating - like Talend, the stage tables hold only the last date.

## 5. Cutover and the next wave

After the wave's PR merges, the orchestrator reports `merged`; the owner marks its jobs `done` in `jobs.csv`. That unlocks the next wave (`start_phase1`), until `3/3 waves done`.

## Clean up

Drop the five `adf_test_catalog.talend_demo_*` schemas (with `CASCADE`), and delete the demo repo copy.
