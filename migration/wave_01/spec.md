# wave_01: S3 to Snowflake with stored procedure

Owner: aaron.pan@databricks.com

Design only: decisions and open questions are in `decisions/`, status in `progress/`, validation in `validation/`, lessons in `learnings/`.

## Why these jobs are one wave

Same job pattern: each job reads landed files from S3, bulk-loads a Snowflake staging table, then calls a stored procedure to transform it.

## Talend jobs in this wave

* ExampleOrdersLoad (placeholder - replace with the real jobs; the list with owner and status is `progress/jobs.csv`)

## Flow

1. tFileInputDelimited / tS3Get - read landed files from `source_path`.
2. tSnowflakeOutputBulkExec - load into `snowflake_stage_table` (overwrite).
3. tSnowflakeRow (CALL) - call `snowflake_procedure(job_name)` to transform into the final tables.

## Parameters

| Parameter | Talend context variable | Same for all jobs? | Example |
| --- | --- | --- | --- |
| source_path | context.s3_path | no | s3://bucket/talend/orders/ |
| source_format | - | usually csv | csv |
| snowflake_stage_table | context.stage_table | no | STG_ORDERS |
| snowflake_procedure | context.sp_name (unqualified) | no | SP_TRANSFORM_ORDERS |

## Snowflake objects

| Object | Type (table / stage / procedure) | Read / write / call | Dev equivalent |
| --- | --- | --- | --- |
| STG_ORDERS | table | write | `STG_ORDERS` in the developer's shadow schema (`MIGRATION_DEV_<short_name>_<lane>`) |
| SP_TRANSFORM_ORDERS (prod: ETL) | procedure | call | Copy in each developer's shadow schema; called as `<db>.MIGRATION_DEV_<short_name>_<lane>.SP_TRANSFORM_ORDERS` |

## Variances between jobs

None known yet.
