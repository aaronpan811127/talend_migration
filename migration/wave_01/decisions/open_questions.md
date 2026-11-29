# wave_01 open questions

Wave-level questions still to answer, one bullet each; when one is answered, record the answer in `decisions.md` and remove it here. Component-level questions are in `progress/components.yml` (`status: needs_input`). Write `None` when there are none - required from the gate on (conventions, Definition of ready).

* Replace the placeholder job with the real Talend jobs of this wave and their exports.
* Does the body of `SP_TRANSFORM_ORDERS` hard-code `ETL.` table names? If so, the per-developer copies would still write shared tables; ask the Snowflake owner for a version that uses unqualified names or `CURRENT_SCHEMA()` (tracked in `progress/components.yml`, tSnowflakeRow_1).
