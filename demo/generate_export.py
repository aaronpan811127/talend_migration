"""Generate the SYNTHETIC demo Talend estate: a Talend export (.item files) and the source files its jobs read.

Demo data only - a hand-written retail order pipeline in the usual Talend .item structure (node /
elementParameter / contextParameter / connection, tMap expressions in nodeData). It is not a real export.
Deterministic: the same arguments always write the same files (fixed seeds, no timestamps).

Writes under --out-dir:
  talend_export/process/<Folder>/<Job>_<version>.item   13 files: 12 jobs, OrdersLoad in versions 0.1 and 0.2
  source_files/<entity>/business_date=<date>/<entity>.csv   customers, products, orders, order_lines,
                                                           returns, inventory for 2026-11-23 and 2026-11-24

What the estate exercises (see demo/README.md):
  * file -> Snowflake stage -> stored procedure loads (CustomersLoad, ProductsLoad, OrdersLoad, ReturnsLoad)
  * tables a procedure writes are invisible to the parser (DIM_CUSTOMER, DIM_PRODUCT, ORDERS, RETURNS)
  * every job reads ETL_JOB_CONTROL and writes ETL_AUDIT in the Postgres metadata framework; DailyMaster
    reads ETL_AUDIT, which makes false derived dependencies on every job
  * tRunJob: DailyMaster runs DailySalesSummary and CustomerEnrichment
  * tJavaRow + tSnowflakeRow in CustomerEnrichment; BigDecimal HALF_EVEN rounding in OrderLinesLoad
  * LegacyExport is retired (to be excluded)

Usage:
    python demo/generate_export.py --out-dir /Volumes/adf_test_catalog/talend_demo_landing
    python demo/generate_export.py --out-dir /tmp/talend_demo --only export
"""
import argparse
import csv
import random
import sys
from decimal import Decimal
from pathlib import Path
from xml.sax.saxutils import escape

DATES = ("2026-11-23", "2026-11-24")
COUNTRIES = ("AU", "NZ", "SG", "US", "GB")
CATEGORIES = ("Grocery", "Home", "Toys", "Garden")
# Prices like 12.25 with a 10% discount give 11.025 - HALF_EVEN (Talend BigDecimal) and HALF_UP round differently.
PRICES = ("12.25", "4.75", "18.35", "7.45", "3.15", "25.50", "9.99", "14.65", "2.05", "31.85",
          "6.35", "11.10", "19.95", "8.25", "5.45")
DISCOUNTS = (0, 5, 10, 10, 15)


# ---------- .item writing ----------

def _attr(v) -> str:
    return escape(str(v), {'"': "&quot;"})


def lit(s: str) -> str:
    """A Talend string literal, as the designer stores it: "STG_ORDERS" (with the quotes)."""
    return f'"{s}"'


def node(ctype, unique, params=None, mapper=None):
    ps = "".join(f'\n    <elementParameter field="TEXT" name="{k}" value="{_attr(v)}"/>' for k, v in (params or {}).items())
    md = ""
    if mapper:
        entries = "".join(f'\n        <mapperTableEntries name="{n}" expression="{_attr(e)}" type="{t}"/>' for n, e, t in mapper)
        md = f'\n    <nodeData xsi:type="MapperData">\n      <outputTables name="out">{entries}\n      </outputTables>\n    </nodeData>'
    return (f'  <node componentName="{ctype}" componentVersion="0.1" posX="0" posY="0">\n'
            f'    <elementParameter field="TEXT" name="UNIQUE_NAME" value="{unique}"/>{ps}{md}\n  </node>\n')


def item(job, nodes, flows, contexts):
    ctx = ""
    for env in ("DEV", "PROD"):
        rows = "".join(f'    <contextParameter name="{n}" type="{t}" value="{_attr(vals[env])}"/>\n' for n, t, vals in contexts)
        ctx += f'  <context confirmationNeeded="false" name="{env}">\n{rows}  </context>\n'
    conns = "".join(f'  <connection connectorName="{kind}" label="{kind.lower()}{i}" lineStyle="0" source="{s}" target="{t}"/>\n'
                    for i, (s, t, kind) in enumerate(flows, 1))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            f'<!-- SYNTHETIC demo export for talend_migration (job {job}) - not a real Talend export -->\n'
            '<talendfile:ProcessType xmlns:talendfile="platform:/resource/org.talend.model/model/TalendFile.xsd" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" defaultContext="PROD">\n'
            + ctx + "".join(nodes) + conns + '</talendfile:ProcessType>\n')


CTX_COMMON = [
    ("business_date", "id_String", {"DEV": "2026-11-24", "PROD": "2026-11-24"}),
    ("landing_root", "id_String", {"DEV": "s3://acme-dev-landing/talend", "PROD": "s3://acme-prod-landing/talend"}),
    ("sf_database", "id_String", {"DEV": "DEV_DB", "PROD": "PROD_DB"}),
    ("sf_schema", "id_String", {"DEV": "ETL_DEV", "PROD": "ETL"}),
    ("pg_host", "id_String", {"DEV": "etl-meta-dev.acme.internal", "PROD": "etl-meta.acme.internal"}),
]


def pg_control(job):
    return node("tPostgresqlInput", "tPostgresqlInput_1", {
        "HOST": "context.pg_host", "DBNAME": lit("etl_meta"), "TABLE": lit("ETL_JOB_CONTROL"),
        "QUERY": f'"SELECT enabled FROM ETL_JOB_CONTROL WHERE job_name = \'{job}\' AND business_date = \'" + context.business_date + "\'"'})


def pg_audit(unique="tPostgresqlOutput_1"):
    return node("tPostgresqlOutput", unique, {
        "HOST": "context.pg_host", "DBNAME": lit("etl_meta"), "TABLE": lit("ETL_AUDIT"), "DATA_ACTION": "INSERT",
        "COMMENT": lit("one row per run: job_name, business_date, status = SUCCESS, rows_written = rows written to the job's main target")})


def file_in(entity, columns):
    return node("tFileInputDelimited", "tFileInputDelimited_1", {
        "FILENAME": f'context.landing_root + "/{entity}/business_date=" + context.business_date + "/{entity}.csv"',
        "FIELDSEPARATOR": lit(","), "HEADER": "1", "ENCODING": lit("UTF-8"), "SCHEMA_COLUMNS": ", ".join(columns)})


def sf_in(unique, table, query):
    return node("tSnowflakeInput", unique, {"TABLE": lit(table), "QUERY": query})


def sf_out(unique, table, action):
    return node("tSnowflakeOutput", unique, {"TABLE": lit(table), "TABLE_ACTION": action, "OUTPUT_ACTION": "INSERT"})


def sf_sp(unique, proc, args=""):
    return node("tSnowflakeSP", unique, {"SP_NAME": lit(proc), "SP_ARGS": args, "IS_FUNCTION": "false"})


def ok(a, b):
    return (a, b, "SUBJOB_OK")


def flow(a, b):
    return (a, b, "FLOW")


def load_job(job, entity, cols, stage, mapper, proc=None, proc_args="", extra=()):
    """control -> file -> [tMap / tFilterRow] -> stage table -> [procedure] -> audit."""
    nodes = [pg_control(job), file_in(entity, cols), *extra,
             node("tMap", "tMap_1", mapper=mapper), sf_out("tSnowflakeOutput_1", stage, "TRUNCATE")]
    first = extra[0] if extra else None
    flows = [ok("tPostgresqlInput_1", "tFileInputDelimited_1")]
    if first:
        flows += [flow("tFileInputDelimited_1", "tFilterRow_1"), flow("tFilterRow_1", "tMap_1")]
    else:
        flows += [flow("tFileInputDelimited_1", "tMap_1")]
    flows += [flow("tMap_1", "tSnowflakeOutput_1")]
    last = "tSnowflakeOutput_1"
    if proc:
        nodes.append(sf_sp("tSnowflakeSP_1", proc, proc_args))
        flows.append(ok(last, "tSnowflakeSP_1"))
        last = "tSnowflakeSP_1"
    nodes.append(pg_audit())
    flows.append(ok(last, "tPostgresqlOutput_1"))
    return nodes, flows


def jobs():
    """{relative .item path: text} for the whole estate."""
    out = {}

    def add(folder, job, version, nodes, flows, contexts=CTX_COMMON):
        out[f"process/{folder}/{job}_{version}.item"] = item(job, nodes, flows, contexts)

    add("Loads", "CustomersLoad", "0.1", *load_job(
        "CustomersLoad", "customers", ["customer_id", "name", "country", "signup_date"], "STG_CUSTOMERS",
        [("CUSTOMER_ID", "row1.customer_id", "id_Integer"), ("NAME", "row1.name.trim()", "id_String"),
         ("COUNTRY", "row1.country.trim().toUpperCase()", "id_String"), ("SIGNUP_DATE", "row1.signup_date", "id_Date")],
        proc="SP_MERGE_CUSTOMERS"))
    add("Loads", "ProductsLoad", "0.1", *load_job(
        "ProductsLoad", "products", ["product_id", "name", "category", "unit_price"], "STG_PRODUCTS",
        [("PRODUCT_ID", "row1.product_id", "id_Integer"), ("NAME", "row1.name.trim()", "id_String"),
         ("CATEGORY", "row1.category", "id_String"), ("UNIT_PRICE", "row1.unit_price", "id_BigDecimal")],
        proc="SP_MERGE_PRODUCTS"))
    order_cols = ["order_id", "customer_id", "order_date", "currency", "status"]
    order_map = [("ORDER_ID", "row1.order_id", "id_Integer"), ("CUSTOMER_ID", "row1.customer_id", "id_Integer"),
                 ("ORDER_DATE", "row1.order_date", "id_Date"), ("CURRENCY", "row1.currency", "id_String"),
                 ("STATUS", "row1.status", "id_String")]
    # 0.1 is the old version (no cancelled filter); 0.2 is the one in production
    add("Loads", "OrdersLoad", "0.1", *load_job("OrdersLoad", "orders", order_cols, "STG_ORDERS", order_map,
                                                proc="SP_LOAD_ORDERS", proc_args="context.business_date"))
    add("Loads", "OrdersLoad", "0.2", *load_job(
        "OrdersLoad", "orders", order_cols, "STG_ORDERS", order_map, proc="SP_LOAD_ORDERS", proc_args="context.business_date",
        extra=(node("tFilterRow", "tFilterRow_1", {"CONDITIONS": '!"CANCELLED".equals(row1.status)'}),)))
    add("Loads", "OrderLinesLoad", "0.1", *load_job(
        "OrderLinesLoad", "order_lines", ["order_id", "line_no", "product_id", "quantity", "unit_price", "discount_pct"],
        "STG_ORDER_LINES",
        [("ORDER_ID", "row1.order_id", "id_Integer"), ("LINE_NO", "row1.line_no", "id_Integer"),
         ("PRODUCT_ID", "row1.product_id", "id_Integer"), ("QUANTITY", "row1.quantity", "id_Integer"),
         ("UNIT_PRICE", "row1.unit_price", "id_BigDecimal"), ("DISCOUNT_PCT", "row1.discount_pct", "id_Integer"),
         ("LINE_AMOUNT", "new BigDecimal(row1.quantity).multiply(row1.unit_price).multiply(BigDecimal.ONE.subtract("
          "new BigDecimal(row1.discount_pct).divide(new BigDecimal(100)))).setScale(2, java.math.RoundingMode.HALF_EVEN)",
          "id_BigDecimal"),
         ("BUSINESS_DATE", "TalendDate.parseDate(\"yyyy-MM-dd\", context.business_date)", "id_Date")]))
    add("Loads", "ReturnsLoad", "0.1", *load_job(
        "ReturnsLoad", "returns", ["return_id", "order_id", "line_no", "quantity", "reason", "return_date"], "STG_RETURNS",
        [("RETURN_ID", "row1.return_id", "id_Integer"), ("ORDER_ID", "row1.order_id", "id_Integer"),
         ("LINE_NO", "row1.line_no", "id_Integer"), ("QUANTITY", "row1.quantity", "id_Integer"),
         ("REASON", "row1.reason.toUpperCase()", "id_String"), ("RETURN_DATE", "row1.return_date", "id_Date")],
        proc="SP_LOAD_RETURNS", proc_args="context.business_date"))

    # FactSalesBuild: reads the tables the procedures wrote plus STG_ORDER_LINES
    add("Facts", "FactSalesBuild", "0.1", [
        pg_control("FactSalesBuild"),
        sf_in("tSnowflakeInput_1", "ORDERS", '"SELECT ORDER_ID, CUSTOMER_ID, ORDER_DATE FROM ORDERS WHERE ORDER_DATE = \'" + context.business_date + "\'"'),
        sf_in("tSnowflakeInput_2", "STG_ORDER_LINES", '"SELECT * FROM STG_ORDER_LINES"'),
        sf_in("tSnowflakeInput_3", "DIM_PRODUCT", '"SELECT PRODUCT_ID, CATEGORY FROM DIM_PRODUCT"'),
        sf_in("tSnowflakeInput_4", "DIM_CUSTOMER", '"SELECT CUSTOMER_ID, COUNTRY FROM DIM_CUSTOMER"'),
        node("tMap", "tMap_1", {"JOIN_MODEL": "INNER_JOIN lines->orders on ORDER_ID; LEFT lookups product on PRODUCT_ID, customer on CUSTOMER_ID"},
             mapper=[("ORDER_DATE", "orders.ORDER_DATE", "id_Date"), ("ORDER_ID", "lines.ORDER_ID", "id_Integer"),
                     ("LINE_NO", "lines.LINE_NO", "id_Integer"), ("CUSTOMER_ID", "orders.CUSTOMER_ID", "id_Integer"),
                     ("COUNTRY", "customer.COUNTRY", "id_String"), ("PRODUCT_ID", "lines.PRODUCT_ID", "id_Integer"),
                     ("CATEGORY", "product.CATEGORY", "id_String"), ("QUANTITY", "lines.QUANTITY", "id_Integer"),
                     ("NET_AMOUNT", "lines.LINE_AMOUNT", "id_BigDecimal")]),
        node("tSnowflakeRow", "tSnowflakeRow_1", {"QUERY": '"DELETE FROM FACT_SALES WHERE ORDER_DATE = \'" + context.business_date + "\'"'}),
        sf_out("tSnowflakeOutput_1", "FACT_SALES", "NONE"),
        pg_audit(),
    ], [ok("tPostgresqlInput_1", "tSnowflakeRow_1"), ok("tSnowflakeRow_1", "tSnowflakeInput_2"),
        ("tSnowflakeInput_1", "tMap_1", "LOOKUP"), flow("tSnowflakeInput_2", "tMap_1"),
        ("tSnowflakeInput_3", "tMap_1", "LOOKUP"), ("tSnowflakeInput_4", "tMap_1", "LOOKUP"),
        flow("tMap_1", "tSnowflakeOutput_1"), ok("tSnowflakeOutput_1", "tPostgresqlOutput_1")])

    add("Facts", "FactReturnsBuild", "0.1", [
        pg_control("FactReturnsBuild"),
        sf_in("tSnowflakeInput_1", "RETURNS", '"SELECT * FROM RETURNS WHERE RETURN_DATE = \'" + context.business_date + "\'"'),
        sf_in("tSnowflakeInput_2", "FACT_SALES", '"SELECT ORDER_ID, LINE_NO, QUANTITY, NET_AMOUNT FROM FACT_SALES"'),
        node("tMap", "tMap_1", {"JOIN_MODEL": "INNER_JOIN returns->sales on ORDER_ID, LINE_NO"},
             mapper=[("RETURN_ID", "returns.RETURN_ID", "id_Integer"), ("RETURN_DATE", "returns.RETURN_DATE", "id_Date"),
                     ("ORDER_ID", "returns.ORDER_ID", "id_Integer"), ("LINE_NO", "returns.LINE_NO", "id_Integer"),
                     ("RETURN_QTY", "returns.QUANTITY", "id_Integer"), ("REASON", "returns.REASON", "id_String"),
                     ("RETURN_AMOUNT", "sales.NET_AMOUNT.multiply(new BigDecimal(returns.QUANTITY)).divide("
                      "new BigDecimal(sales.QUANTITY), 2, java.math.RoundingMode.HALF_EVEN)", "id_BigDecimal")]),
        node("tSnowflakeRow", "tSnowflakeRow_1", {"QUERY": '"DELETE FROM FACT_RETURNS WHERE RETURN_DATE = \'" + context.business_date + "\'"'}),
        sf_out("tSnowflakeOutput_1", "FACT_RETURNS", "NONE"),
        pg_audit(),
    ], [ok("tPostgresqlInput_1", "tSnowflakeRow_1"), ok("tSnowflakeRow_1", "tSnowflakeInput_1"),
        flow("tSnowflakeInput_1", "tMap_1"), ("tSnowflakeInput_2", "tMap_1", "LOOKUP"),
        flow("tMap_1", "tSnowflakeOutput_1"), ok("tSnowflakeOutput_1", "tPostgresqlOutput_1")])

    add("Facts", "InventorySnapshot", "0.1", [
        pg_control("InventorySnapshot"), file_in("inventory", ["product_id", "warehouse", "on_hand", "snapshot_date"]),
        sf_in("tSnowflakeInput_1", "DIM_PRODUCT", '"SELECT PRODUCT_ID, CATEGORY, UNIT_PRICE FROM DIM_PRODUCT"'),
        node("tMap", "tMap_1", {"JOIN_MODEL": "INNER_JOIN inventory->product on PRODUCT_ID"},
             mapper=[("SNAPSHOT_DATE", "row1.snapshot_date", "id_Date"), ("PRODUCT_ID", "row1.product_id", "id_Integer"),
                     ("CATEGORY", "product.CATEGORY", "id_String"), ("WAREHOUSE", "row1.warehouse", "id_String"),
                     ("ON_HAND", "row1.on_hand", "id_Integer"),
                     ("STOCK_VALUE", "product.UNIT_PRICE.multiply(new BigDecimal(row1.on_hand)).setScale(2, java.math.RoundingMode.HALF_EVEN)", "id_BigDecimal")]),
        node("tSnowflakeRow", "tSnowflakeRow_1", {"QUERY": '"DELETE FROM INVENTORY_SNAPSHOT WHERE SNAPSHOT_DATE = \'" + context.business_date + "\'"'}),
        sf_out("tSnowflakeOutput_1", "INVENTORY_SNAPSHOT", "NONE"), pg_audit(),
    ], [ok("tPostgresqlInput_1", "tSnowflakeRow_1"), ok("tSnowflakeRow_1", "tFileInputDelimited_1"),
        flow("tFileInputDelimited_1", "tMap_1"), ("tSnowflakeInput_1", "tMap_1", "LOOKUP"),
        flow("tMap_1", "tSnowflakeOutput_1"), ok("tSnowflakeOutput_1", "tPostgresqlOutput_1")])

    add("Reporting", "DailySalesSummary", "0.1", [
        pg_control("DailySalesSummary"),
        sf_in("tSnowflakeInput_1", "FACT_SALES", '"SELECT * FROM FACT_SALES WHERE ORDER_DATE = \'" + context.business_date + "\'"'),
        node("tAggregateRow", "tAggregateRow_1", {"GROUPBYS": "ORDER_DATE, COUNTRY, CATEGORY",
                                                 "OPERATIONS": "ORDERS = count_distinct(ORDER_ID); UNITS = sum(QUANTITY); NET_AMOUNT = sum(NET_AMOUNT)"}),
        node("tSnowflakeRow", "tSnowflakeRow_1", {"QUERY": '"DELETE FROM AGG_DAILY_SALES WHERE ORDER_DATE = \'" + context.business_date + "\'"'}),
        sf_out("tSnowflakeOutput_1", "AGG_DAILY_SALES", "NONE"), pg_audit(),
    ], [ok("tPostgresqlInput_1", "tSnowflakeRow_1"), ok("tSnowflakeRow_1", "tSnowflakeInput_1"),
        flow("tSnowflakeInput_1", "tAggregateRow_1"), flow("tAggregateRow_1", "tSnowflakeOutput_1"),
        ok("tSnowflakeOutput_1", "tPostgresqlOutput_1")])

    java = ("java.math.BigDecimal ltv = input_row.LIFETIME_NET == null ? java.math.BigDecimal.ZERO : input_row.LIFETIME_NET;\n"
            "output_row.CUSTOMER_ID = input_row.CUSTOMER_ID;\noutput_row.LIFETIME_NET = ltv;\n"
            "if (ltv.compareTo(new java.math.BigDecimal(\"1000\")) >= 0) output_row.SEGMENT = \"GOLD\";\n"
            "else if (ltv.compareTo(new java.math.BigDecimal(\"300\")) >= 0) output_row.SEGMENT = \"SILVER\";\n"
            "else output_row.SEGMENT = \"BRONZE\";\n"
            "output_row.AS_OF_DATE = TalendDate.parseDate(\"yyyy-MM-dd\", context.business_date);")
    add("Reporting", "CustomerEnrichment", "0.1", [
        pg_control("CustomerEnrichment"),
        sf_in("tSnowflakeInput_1", "DIM_CUSTOMER", '"SELECT CUSTOMER_ID FROM DIM_CUSTOMER"'),
        sf_in("tSnowflakeInput_2", "FACT_SALES", '"SELECT CUSTOMER_ID, SUM(NET_AMOUNT) AS LIFETIME_NET FROM FACT_SALES GROUP BY CUSTOMER_ID"'),
        node("tMap", "tMap_1", {"JOIN_MODEL": "LEFT_OUTER_JOIN customers->sales on CUSTOMER_ID"},
             mapper=[("CUSTOMER_ID", "customers.CUSTOMER_ID", "id_Integer"), ("LIFETIME_NET", "sales.LIFETIME_NET", "id_BigDecimal")]),
        node("tJavaRow", "tJavaRow_1", {"CODE": java}),
        node("tSnowflakeRow", "tSnowflakeRow_1", {"QUERY": lit("DELETE FROM DIM_CUSTOMER_SEGMENT")}),
        sf_out("tSnowflakeOutput_1", "DIM_CUSTOMER_SEGMENT", "NONE"), pg_audit(),
    ], [ok("tPostgresqlInput_1", "tSnowflakeRow_1"), ok("tSnowflakeRow_1", "tSnowflakeInput_1"),
        flow("tSnowflakeInput_1", "tMap_1"), ("tSnowflakeInput_2", "tMap_1", "LOOKUP"), flow("tMap_1", "tJavaRow_1"),
        flow("tJavaRow_1", "tSnowflakeOutput_1"), ok("tSnowflakeOutput_1", "tPostgresqlOutput_1")])

    # DailyMaster checks the loads succeeded (reads ETL_AUDIT), then runs its two children
    add("Reporting", "DailyMaster", "0.1", [
        pg_control("DailyMaster"),
        node("tPostgresqlInput", "tPostgresqlInput_2", {
            "HOST": "context.pg_host", "DBNAME": lit("etl_meta"), "TABLE": lit("ETL_AUDIT"),
            "QUERY": '"SELECT COUNT(*) FROM ETL_AUDIT WHERE business_date = \'" + context.business_date + "\' AND status = \'SUCCESS\' AND job_name IN (\'FactSalesBuild\', \'CustomersLoad\')"'}),
        node("tJava", "tJava_1", {"CODE": 'if (((Integer) globalMap.get("tPostgresqlInput_2_COUNT")) < 2) throw new RuntimeException("upstream loads not done");'}),
        node("tRunJob", "tRunJob_1", {"PROCESS": "DailySalesSummary", "TRANSMIT_WHOLE_CONTEXT": "true"}),
        node("tRunJob", "tRunJob_2", {"PROCESS": "CustomerEnrichment", "TRANSMIT_WHOLE_CONTEXT": "true"}),
        pg_audit(),
    ], [ok("tPostgresqlInput_1", "tPostgresqlInput_2"), ok("tPostgresqlInput_2", "tJava_1"), ok("tJava_1", "tRunJob_1"),
        ok("tRunJob_1", "tRunJob_2"), ok("tRunJob_2", "tPostgresqlOutput_1")])

    add("Legacy", "LegacyExport", "0.3", [
        sf_in("tSnowflakeInput_1", "ORDERS", '"SELECT * FROM ORDERS"'),
        node("tFileOutputDelimited", "tFileOutputDelimited_1", {"FILENAME": lit("/data/legacy/orders_export.csv")}),
    ], [flow("tSnowflakeInput_1", "tFileOutputDelimited_1")])
    return out


# ---------- source files ----------

def source_rows():
    """{(entity, date): (header, rows)} - deterministic."""
    rng = random.Random(20261123)
    out = {}
    customers = [[i, f" Customer {i:03d} ", rng.choice(COUNTRIES).lower() if i % 7 == 0 else rng.choice(COUNTRIES),
                  f"2025-{1 + i % 12:02d}-{1 + i % 27:02d}"] for i in range(1, 41)]
    products = [[i, f"Product {i:02d}", CATEGORIES[i % len(CATEGORIES)], PRICES[i - 1]] for i in range(1, 16)]
    next_order, next_return = 1000, 1
    lines_by_date = {}
    for d_i, d in enumerate(DATES):
        if d_i == 1:  # day 2: 3 customers move, 2 new customers, 2 price changes
            for c in customers[:3]:
                c[2] = "NZ" if c[2] != "NZ" else "AU"
            customers += [[41, "Customer 041", "SG", d], [42, "Customer 042 ", "us", d]]
            products[1][3], products[5][3] = "4.95", "24.75"
        out[("customers", d)] = (["customer_id", "name", "country", "signup_date"], [list(c) for c in customers])
        out[("products", d)] = (["product_id", "name", "category", "unit_price"], [list(p) for p in products])
        orders, lines = [], []
        for _ in range(60):
            oid, next_order = next_order, next_order + 1
            status = "CANCELLED" if rng.random() < 0.08 else rng.choice(("NEW", "SHIPPED", "SHIPPED"))
            orders.append([oid, rng.randint(1, len(customers)), d, "AUD", status])
            for ln in range(1, rng.randint(1, 3) + 1):
                p = products[rng.randint(0, len(products) - 1)]
                lines.append([oid, ln, p[0], rng.randint(1, 4), p[3], rng.choice(DISCOUNTS)])
        out[("orders", d)] = (["order_id", "customer_id", "order_date", "currency", "status"], orders)
        out[("order_lines", d)] = (["order_id", "line_no", "product_id", "quantity", "unit_price", "discount_pct"], lines)
        lines_by_date[d] = lines
        returns = []
        pool = [ln for dd in DATES[:d_i + 1] for ln in lines_by_date[dd]]
        for ln in rng.sample(pool, 8):
            rid, next_return = next_return, next_return + 1
            returns.append([rid, ln[0], ln[1], rng.randint(1, ln[3]), rng.choice(("damaged", "wrong item", "late")), d])
        out[("returns", d)] = (["return_id", "order_id", "line_no", "quantity", "reason", "return_date"], returns)
        out[("inventory", d)] = (["product_id", "warehouse", "on_hand", "snapshot_date"],
                                 [[p[0], w, rng.randint(0, 200), d] for p in products for w in ("SYD", "MEL")])
    return out


def half_even_cases(rows=None) -> int:
    """How many order lines round differently under HALF_EVEN and HALF_UP - the demo needs some."""
    from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP
    rows = rows or source_rows()
    n = 0
    for (entity, _), (_, data) in rows.items():
        if entity != "order_lines":
            continue
        for _, _, _, qty, price, disc in data:
            amount = Decimal(qty) * Decimal(price) * (1 - Decimal(disc) / 100)
            q = Decimal("0.01")
            n += amount.quantize(q, ROUND_HALF_EVEN) != amount.quantize(q, ROUND_HALF_UP)
    return n


def write(out_dir: Path, only=None) -> dict:
    """Write the export and/or the source files; returns {'export': n_files, 'source_files': n_files}."""
    counts = {}
    if only in (None, "export"):
        for rel, text in jobs().items():
            p = out_dir / "talend_export" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        counts["export"] = len(jobs())
    if only in (None, "source_files"):
        rows = source_rows()
        for (entity, d), (header, data) in sorted(rows.items()):
            p = out_dir / "source_files" / entity / f"business_date={d}" / f"{entity}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            with p.open("w", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                w.writerow(header)
                w.writerows(data)
        counts["source_files"] = len(rows)
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate the synthetic demo Talend export and source files.")
    ap.add_argument("--out-dir", required=True, help="folder (or UC volume path) to write talend_export/ and source_files/ into")
    ap.add_argument("--only", choices=("export", "source_files"), help="write only one of the two")
    args = ap.parse_args(argv)
    counts = write(Path(args.out_dir), args.only)
    print(", ".join(f"{k}: {v} files" for k, v in counts.items()), f"| HALF_EVEN rounding cases: {half_even_cases()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
