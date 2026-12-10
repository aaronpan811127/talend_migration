"""Set up the end-to-end demo in Unity Catalog: the synthetic Talend estate, its source files, and stand-ins.

DEMO ONLY. There is no Snowflake and no Postgres in the demo: Unity Catalog schemas stand in for them.

  <prefix>landing   volumes talend_export (the Talend export + snowflake_ddl/procedures.sql) and source_files
  <prefix>sf_prod   "Snowflake PROD": the tables and procedures the Talend jobs use, filled by a reference
                    "Talend run" for 2026-11-23 and 2026-11-24 - validation's expected side
  <prefix>sf_dev    "Snowflake dev shadow schema": the same tables (empty) and its own copy of the procedures;
                    the converted jobs write here - validation's actual side
  <prefix>pg_prod   "Postgres metadata framework, prod": ETL_JOB_CONTROL and the Talend run's ETL_AUDIT rows
  <prefix>pg_dev    "Postgres metadata framework, dev instance": ETL_JOB_CONTROL, and ETL_AUDIT for dev runs

The reference run follows the jobs' logic in the export (tMap expressions, filters, joins, procedures,
HALF_EVEN rounding), in the order the Talend schedule runs them. Re-running rebuilds the prod side and the
source files; the dev side keeps what converted jobs wrote unless --reset-dev.

Usage (Databricks, serverless or DBR 17+; from a notebook cell or with Databricks Connect):
    python demo/setup_demo.py --catalog adf_test_catalog --prefix talend_demo_
    python demo/setup_demo.py --catalog adf_test_catalog --prefix talend_demo_ --reset-dev
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate_export  # noqa: E402

DATES = generate_export.DATES
TABLES = {
    "stg_customers": "customer_id INT, name STRING, country STRING, signup_date DATE",
    "dim_customer": "customer_id INT, name STRING, country STRING, signup_date DATE",
    "stg_products": "product_id INT, name STRING, category STRING, unit_price DECIMAL(10,2)",
    "dim_product": "product_id INT, name STRING, category STRING, unit_price DECIMAL(10,2)",
    "stg_orders": "order_id INT, customer_id INT, order_date DATE, currency STRING, status STRING",
    "orders": "order_id INT, customer_id INT, order_date DATE, currency STRING, status STRING",
    "stg_order_lines": ("order_id INT, line_no INT, product_id INT, quantity INT, unit_price DECIMAL(10,2), "
                        "discount_pct INT, line_amount DECIMAL(12,2), business_date DATE"),
    "stg_returns": "return_id INT, order_id INT, line_no INT, quantity INT, reason STRING, return_date DATE",
    "returns": "return_id INT, order_id INT, line_no INT, quantity INT, reason STRING, return_date DATE",
    "fact_sales": ("order_date DATE, order_id INT, line_no INT, customer_id INT, country STRING, product_id INT, "
                   "category STRING, quantity INT, net_amount DECIMAL(12,2)"),
    "fact_returns": ("return_id INT, return_date DATE, order_id INT, line_no INT, return_qty INT, reason STRING, "
                     "return_amount DECIMAL(12,2)"),
    "inventory_snapshot": ("snapshot_date DATE, product_id INT, category STRING, warehouse STRING, on_hand INT, "
                           "stock_value DECIMAL(14,2)"),
    "agg_daily_sales": "order_date DATE, country STRING, category STRING, orders BIGINT, units BIGINT, net_amount DECIMAL(14,2)",
    "dim_customer_segment": "customer_id INT, lifetime_net DECIMAL(14,2), segment STRING, as_of_date DATE",
}
PG_TABLES = {
    "etl_job_control": "job_name STRING, business_date DATE, enabled BOOLEAN",
    "etl_audit": "job_name STRING, business_date DATE, status STRING, rows_written BIGINT, run_ts TIMESTAMP",
}
CONTROLLED_JOBS = ("CustomersLoad", "ProductsLoad", "OrdersLoad", "OrderLinesLoad", "ReturnsLoad", "FactSalesBuild",
                   "FactReturnsBuild", "InventorySnapshot", "DailySalesSummary", "CustomerEnrichment", "DailyMaster")
SOURCE_SCHEMAS = {
    "customers": "customer_id INT, name STRING, country STRING, signup_date DATE",
    "products": "product_id INT, name STRING, category STRING, unit_price DECIMAL(10,2)",
    "orders": "order_id INT, customer_id INT, order_date DATE, currency STRING, status STRING",
    "order_lines": "order_id INT, line_no INT, product_id INT, quantity INT, unit_price DECIMAL(10,2), discount_pct INT",
    "returns": "return_id INT, order_id INT, line_no INT, quantity INT, reason STRING, return_date DATE",
    "inventory": "product_id INT, warehouse STRING, on_hand INT, snapshot_date DATE",
}


def procedures(s: str) -> dict:
    """The four stand-in 'Snowflake' procedures, for schema s (catalog.schema) - each schema gets its own copy."""
    return {
        "sp_merge_customers": f"""CREATE OR REPLACE PROCEDURE {s}.sp_merge_customers()
SQL SECURITY INVOKER
COMMENT 'Stand-in for Snowflake SP_MERGE_CUSTOMERS: upsert DIM_CUSTOMER from STG_CUSTOMERS'
BEGIN
  MERGE INTO {s}.dim_customer t USING {s}.stg_customers src ON t.customer_id = src.customer_id
  WHEN MATCHED THEN UPDATE SET t.name = src.name, t.country = src.country, t.signup_date = src.signup_date
  WHEN NOT MATCHED THEN INSERT *;
END""",
        "sp_merge_products": f"""CREATE OR REPLACE PROCEDURE {s}.sp_merge_products()
SQL SECURITY INVOKER
COMMENT 'Stand-in for Snowflake SP_MERGE_PRODUCTS: upsert DIM_PRODUCT from STG_PRODUCTS'
BEGIN
  MERGE INTO {s}.dim_product t USING {s}.stg_products src ON t.product_id = src.product_id
  WHEN MATCHED THEN UPDATE SET t.name = src.name, t.category = src.category, t.unit_price = src.unit_price
  WHEN NOT MATCHED THEN INSERT *;
END""",
        "sp_load_orders": f"""CREATE OR REPLACE PROCEDURE {s}.sp_load_orders(p_load_date DATE)
SQL SECURITY INVOKER
COMMENT 'Stand-in for Snowflake SP_LOAD_ORDERS: replace ORDERS for the load date from STG_ORDERS'
BEGIN
  DELETE FROM {s}.orders WHERE order_date = p_load_date;
  INSERT INTO {s}.orders SELECT * FROM {s}.stg_orders WHERE order_date = p_load_date;
END""",
        "sp_load_returns": f"""CREATE OR REPLACE PROCEDURE {s}.sp_load_returns(p_load_date DATE)
SQL SECURITY INVOKER
COMMENT 'Stand-in for Snowflake SP_LOAD_RETURNS: replace RETURNS for the load date from STG_RETURNS'
BEGIN
  DELETE FROM {s}.returns WHERE return_date = p_load_date;
  INSERT INTO {s}.returns SELECT * FROM {s}.stg_returns WHERE return_date = p_load_date;
END""",
    }


def talend_run(spark, sf: str, pg: str, src_root: str, d: str) -> dict:
    """The reference 'Talend run' for business date d: each job's logic as in its .item. Returns rows written per job."""
    def files(entity):
        return (f"read_files('{src_root}/{entity}/business_date={d}/', format => 'csv', header => true, "
                f"schema => '{SOURCE_SCHEMAS[entity]}')")

    def audit(job, n):
        spark.sql(f"INSERT INTO {pg}.etl_audit VALUES ('{job}', DATE'{d}', 'SUCCESS', {n}, current_timestamp())")

    def enabled(job):
        return spark.sql(f"SELECT enabled FROM {pg}.etl_job_control WHERE job_name = '{job}' AND business_date = DATE'{d}'").first()[0]

    def count(sql):
        return spark.sql(f"SELECT count(*) FROM {sql}").first()[0]

    written = {}
    # CustomersLoad: tMap trim(name), trim().toUpperCase(country) -> STG_CUSTOMERS (truncate) -> SP_MERGE_CUSTOMERS
    if enabled("CustomersLoad"):
        spark.sql(f"INSERT OVERWRITE {sf}.stg_customers SELECT customer_id, trim(name), upper(trim(country)), signup_date FROM {files('customers')}")
        spark.sql(f"CALL {sf}.sp_merge_customers()")
        written["CustomersLoad"] = count(f"{sf}.stg_customers")
    if enabled("ProductsLoad"):
        spark.sql(f"INSERT OVERWRITE {sf}.stg_products SELECT product_id, trim(name), category, unit_price FROM {files('products')}")
        spark.sql(f"CALL {sf}.sp_merge_products()")
        written["ProductsLoad"] = count(f"{sf}.stg_products")
    # OrdersLoad 0.2: tFilterRow drops CANCELLED
    if enabled("OrdersLoad"):
        spark.sql(f"INSERT OVERWRITE {sf}.stg_orders SELECT * FROM {files('orders')} WHERE status <> 'CANCELLED'")
        spark.sql(f"CALL {sf}.sp_load_orders(DATE'{d}')")
        written["OrdersLoad"] = count(f"{sf}.stg_orders")
    # OrderLinesLoad: LINE_AMOUNT = qty * price * (1 - disc/100), setScale(2, HALF_EVEN) -> bround
    if enabled("OrderLinesLoad"):
        spark.sql(f"""INSERT OVERWRITE {sf}.stg_order_lines
            SELECT order_id, line_no, product_id, quantity, unit_price, discount_pct,
                   CAST(bround(CAST(quantity AS DECIMAL(10,0)) * unit_price * (100 - discount_pct) / 100, 2) AS DECIMAL(12,2)),
                   DATE'{d}'
            FROM {files('order_lines')}""")
        written["OrderLinesLoad"] = count(f"{sf}.stg_order_lines")
    if enabled("ReturnsLoad"):
        spark.sql(f"INSERT OVERWRITE {sf}.stg_returns SELECT return_id, order_id, line_no, quantity, upper(reason), return_date FROM {files('returns')}")
        spark.sql(f"CALL {sf}.sp_load_returns(DATE'{d}')")
        written["ReturnsLoad"] = count(f"{sf}.stg_returns")
    # FactSalesBuild: delete date; lines INNER JOIN orders(date); LEFT lookups product, customer
    if enabled("FactSalesBuild"):
        spark.sql(f"DELETE FROM {sf}.fact_sales WHERE order_date = DATE'{d}'")
        spark.sql(f"""INSERT INTO {sf}.fact_sales
            SELECT o.order_date, l.order_id, l.line_no, o.customer_id, c.country, l.product_id, p.category, l.quantity, l.line_amount
            FROM {sf}.stg_order_lines l
            JOIN (SELECT order_id, customer_id, order_date FROM {sf}.orders WHERE order_date = DATE'{d}') o ON l.order_id = o.order_id
            LEFT JOIN {sf}.dim_product p ON l.product_id = p.product_id
            LEFT JOIN {sf}.dim_customer c ON o.customer_id = c.customer_id""")
        written["FactSalesBuild"] = count(f"{sf}.fact_sales WHERE order_date = DATE'{d}'")
    # FactReturnsBuild: RETURN_AMOUNT = NET_AMOUNT * qty / sales qty, scale 2 HALF_EVEN
    if enabled("FactReturnsBuild"):
        spark.sql(f"DELETE FROM {sf}.fact_returns WHERE return_date = DATE'{d}'")
        spark.sql(f"""INSERT INTO {sf}.fact_returns
            SELECT r.return_id, r.return_date, r.order_id, r.line_no, r.quantity, r.reason,
                   CAST(bround(s.net_amount * r.quantity / s.quantity, 2) AS DECIMAL(12,2))
            FROM (SELECT * FROM {sf}.returns WHERE return_date = DATE'{d}') r
            JOIN {sf}.fact_sales s ON r.order_id = s.order_id AND r.line_no = s.line_no""")
        written["FactReturnsBuild"] = count(f"{sf}.fact_returns WHERE return_date = DATE'{d}'")
    if enabled("InventorySnapshot"):
        spark.sql(f"DELETE FROM {sf}.inventory_snapshot WHERE snapshot_date = DATE'{d}'")
        spark.sql(f"""INSERT INTO {sf}.inventory_snapshot
            SELECT i.snapshot_date, i.product_id, p.category, i.warehouse, i.on_hand,
                   CAST(bround(p.unit_price * i.on_hand, 2) AS DECIMAL(14,2))
            FROM {files('inventory')} i JOIN {sf}.dim_product p ON i.product_id = p.product_id""")
        written["InventorySnapshot"] = count(f"{sf}.inventory_snapshot WHERE snapshot_date = DATE'{d}'")
    for job, n in written.items():
        audit(job, n)
    # DailyMaster: needs FactSalesBuild and CustomersLoad SUCCESS for the date, then runs its two children
    if enabled("DailyMaster"):
        ok = spark.sql(f"""SELECT count(*) FROM {pg}.etl_audit WHERE business_date = DATE'{d}' AND status = 'SUCCESS'
                           AND job_name IN ('FactSalesBuild', 'CustomersLoad')""").first()[0]
        if ok < 2:
            raise RuntimeError(f"{d}: upstream loads not done")
        child = {}
        if enabled("DailySalesSummary"):
            spark.sql(f"DELETE FROM {sf}.agg_daily_sales WHERE order_date = DATE'{d}'")
            spark.sql(f"""INSERT INTO {sf}.agg_daily_sales
                SELECT order_date, country, category, count(DISTINCT order_id), sum(quantity), CAST(sum(net_amount) AS DECIMAL(14,2))
                FROM {sf}.fact_sales WHERE order_date = DATE'{d}' GROUP BY order_date, country, category""")
            child["DailySalesSummary"] = count(f"{sf}.agg_daily_sales WHERE order_date = DATE'{d}'")
        # CustomerEnrichment: DELETE all; customers LEFT JOIN lifetime sales; tJavaRow segment thresholds
        if enabled("CustomerEnrichment"):
            spark.sql(f"DELETE FROM {sf}.dim_customer_segment")
            spark.sql(f"""INSERT INTO {sf}.dim_customer_segment
                SELECT c.customer_id, CAST(coalesce(s.lifetime_net, 0) AS DECIMAL(14,2)),
                       CASE WHEN coalesce(s.lifetime_net, 0) >= 1000 THEN 'GOLD'
                            WHEN coalesce(s.lifetime_net, 0) >= 300 THEN 'SILVER' ELSE 'BRONZE' END,
                       DATE'{d}'
                FROM {sf}.dim_customer c
                LEFT JOIN (SELECT customer_id, sum(net_amount) AS lifetime_net FROM {sf}.fact_sales GROUP BY customer_id) s
                  ON c.customer_id = s.customer_id""")
            child["CustomerEnrichment"] = count(f"{sf}.dim_customer_segment")
        for job, n in child.items():
            audit(job, n)
        audit("DailyMaster", 0)
        written.update(child, DailyMaster=0)
    return written


def setup(spark, catalog: str, prefix: str, reset_dev: bool = False) -> dict:
    for name, value in (("catalog", catalog), ("prefix", prefix)):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            raise ValueError(f"{name} must be lower-case letters, digits and _: {value!r}")
    sch = {k: f"{catalog}.{prefix}{k}" for k in ("landing", "sf_prod", "sf_dev", "pg_prod", "pg_dev")}
    comments = {
        "landing": "DEMO: synthetic Talend export (volume talend_export) and source files (volume source_files)",
        "sf_prod": "DEMO stand-in for Snowflake PROD: tables and procedures the Talend jobs use; reference Talend run = validation expected",
        "sf_dev": "DEMO stand-in for a Snowflake dev shadow schema: converted jobs write here = validation actual",
        "pg_prod": "DEMO stand-in for the Postgres metadata framework (prod): ETL_JOB_CONTROL, Talend run ETL_AUDIT",
        "pg_dev": "DEMO stand-in for the Postgres metadata framework (dev instance): ETL_JOB_CONTROL, dev ETL_AUDIT",
    }
    for k, s in sch.items():
        spark.sql(f"CREATE SCHEMA IF NOT EXISTS {s} COMMENT '{comments[k]}'")
    for vol in ("talend_export", "source_files"):
        spark.sql(f"CREATE VOLUME IF NOT EXISTS {sch['landing']}.{vol}")
    landing = Path(f"/Volumes/{catalog}/{prefix}landing")
    files = generate_export.write(landing)
    ddl = Path(landing / "talend_export" / "snowflake_ddl")
    ddl.mkdir(parents=True, exist_ok=True)
    (ddl / "procedures.sql").write_text(
        "-- DEMO: the Snowflake procedures the Talend jobs call, as supplied by the Snowflake owner (UC stand-in syntax)\n\n"
        + ";\n\n".join(procedures(sch["sf_prod"]).values()) + ";\n")
    # Snowflake PROD side and Postgres prod: rebuilt every time
    for t, cols in TABLES.items():
        spark.sql(f"CREATE OR REPLACE TABLE {sch['sf_prod']}.{t} ({cols})")
    for t, cols in PG_TABLES.items():
        spark.sql(f"CREATE OR REPLACE TABLE {sch['pg_prod']}.{t} ({cols})")
    # dev side: kept unless reset
    create = "CREATE OR REPLACE TABLE" if reset_dev else "CREATE TABLE IF NOT EXISTS"
    for t, cols in TABLES.items():
        spark.sql(f"{create} {sch['sf_dev']}.{t} ({cols})")
    for t, cols in PG_TABLES.items():
        spark.sql(f"{create} {sch['pg_dev']}.{t} ({cols})")
    for s in (sch["sf_prod"], sch["sf_dev"]):
        for sql in procedures(s).values():
            spark.sql(sql)
    control = ", ".join(f"('{j}', DATE'{d}', true)" for d in DATES for j in CONTROLLED_JOBS)
    for pg in (sch["pg_prod"], sch["pg_dev"]):
        spark.sql(f"INSERT OVERWRITE {pg}.etl_job_control VALUES {control}")
    runs = {d: talend_run(spark, sch["sf_prod"], sch["pg_prod"], f"/Volumes/{catalog}/{prefix}landing/source_files", d)
            for d in DATES}
    return {"schemas": sch, "files": files, "runs": runs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Set up the end-to-end demo: export, source files, UC stand-ins, reference Talend run.")
    ap.add_argument("--catalog", required=True, help="an existing catalog you can create schemas and volumes in")
    ap.add_argument("--prefix", default="talend_demo_", help="schema name prefix (default talend_demo_)")
    ap.add_argument("--reset-dev", action="store_true", help="also empty sf_dev and pg_dev (what converted jobs wrote)")
    args = ap.parse_args(argv)
    from pyspark.sql import SparkSession
    spark = SparkSession.getActiveSession()
    if spark is None:
        from databricks.connect import DatabricksSession
        spark = DatabricksSession.builder.getOrCreate()
    out = setup(spark, args.catalog, args.prefix, args.reset_dev)
    print("files:", out["files"])
    for d, w in out["runs"].items():
        print(d, w)
    return 0


if __name__ == "__main__":
    sys.exit(main())
