"""inventory_talend.py on a synthetic Talend export (talend_fixture.py)."""
import yaml

from unit.scripts.talend_fixture import JOBS, load_script, write_export

inv = load_script("inventory_talend")


def _run(tmp_path, *extra):
    export = write_export(tmp_path / "export")
    out = tmp_path / "discovery"
    assert inv.main(["--export-dir", str(export), "--out-dir", str(out), *extra]) == 0
    return export, out


def _jobs(out):
    return {j["job"]: j for j in yaml.safe_load((out / "inventory.yml").read_text())["jobs"]}


def test_one_entry_per_job_highest_version(tmp_path):
    _, out = _run(tmp_path)
    jobs = _jobs(out)
    assert sorted(jobs) == ["ChildStage", "ParentLoad", "ReportOrders", "Standalone"]
    assert jobs["ChildStage"]["version"] == "0.2" and jobs["ChildStage"]["skipped_versions"] == ["0.1"]
    assert jobs["ChildStage"]["file"] == "process/Orders/ChildStage_0.2.item"
    assert all(len(j["sha256"]) == 64 for j in jobs.values())


def test_components_tables_contexts(tmp_path):
    jobs = _jobs(_run(tmp_path)[1])
    c = jobs["ChildStage"]
    assert c["components"] == {"tFileInputDelimited": 1, "tMap": 1, "tSnowflakeOutputBulkExec": 1}
    assert c["component_count"] == 3 and c["tables_written"] == ["STG_ORDERS"] and c["tables_read"] == []
    assert c["contexts"] == ["s3_path", "stage_table"]
    assert jobs["ReportOrders"]["tables_read"] == ["STG_ORDERS"]
    assert jobs["ParentLoad"]["child_jobs"] == ["ChildStage"]


def test_needs_review_flags_sql_and_code_not_transforms(tmp_path):
    jobs = _jobs(_run(tmp_path)[1])
    assert jobs["ParentLoad"]["needs_review"] == ["tSnowflakeRow_1"]
    assert jobs["Standalone"]["needs_review"] == ["tJavaRow_1"]
    assert jobs["ReportOrders"]["needs_review"] == []  # tFilterRow, tAggregateRow are transforms


def test_edges_observed_and_derived(tmp_path):
    edges = yaml.safe_load((_run(tmp_path)[1] / "dependencies.yml").read_text())["edges"]
    assert edges == [
        {"job": "ParentLoad", "on": "ChildStage", "kind": "child_job", "via": "tRunJob", "provenance": "observed", "confirmed_by": None},
        {"job": "ReportOrders", "on": "ChildStage", "kind": "table", "via": "STG_ORDERS", "provenance": "derived", "confirmed_by": None},
    ]


def test_deterministic(tmp_path):
    _, out = _run(tmp_path)
    first = ((out / "inventory.yml").read_text(), (out / "dependencies.yml").read_text())
    _run(tmp_path)
    assert first == ((out / "inventory.yml").read_text(), (out / "dependencies.yml").read_text())


def test_rerun_keeps_complexity_inferred_edges_and_confirmations(tmp_path):
    export, out = _run(tmp_path)
    inventory = yaml.safe_load((out / "inventory.yml").read_text())
    for j in inventory["jobs"]:
        j["complexity"] = "MEDIUM"
    (out / "inventory.yml").write_text(yaml.safe_dump(inventory, sort_keys=False))
    deps = yaml.safe_load((out / "dependencies.yml").read_text())
    deps["edges"][1]["confirmed_by"] = "lead@example.com"
    deps["edges"].append({"job": "Standalone", "on": "ReportOrders", "kind": "schedule", "via": "TAC plan nightly",
                          "provenance": "inferred", "confirmed_by": None})
    (out / "dependencies.yml").write_text(yaml.safe_dump(deps, sort_keys=False))
    (export / "process/Customers/Standalone_1.0.item").write_text(
        (export / "process/Customers/Standalone_1.0.item").read_text().replace("STG_CUSTOMERS", "STG_CUSTOMERS2"))
    inv.main(["--export-dir", str(export), "--out-dir", str(out)])
    jobs = _jobs(out)
    assert jobs["ChildStage"]["complexity"] == "MEDIUM"      # unchanged file keeps its score
    assert jobs["Standalone"]["complexity"] is None          # changed file: score reset
    edges = yaml.safe_load((out / "dependencies.yml").read_text())["edges"]
    assert {e["via"]: e["confirmed_by"] for e in edges}["STG_ORDERS"] == "lead@example.com"
    assert any(e["provenance"] == "inferred" and e["via"] == "TAC plan nightly" for e in edges)


def test_warns_on_zip_and_missing_child(tmp_path, capsys):
    export = write_export(tmp_path / "export", {"process/A_0.1.item": JOBS["process/Orders/ParentLoad_0.1.item"]})
    (export / "jobs.zip").write_bytes(b"PK")
    inv.main(["--export-dir", str(export), "--out-dir", str(tmp_path / "d"), "--dry-run"])
    err = capsys.readouterr().err
    assert "unzip it first" in err and "child job not in the export" in err
    assert not (tmp_path / "d").exists()  # --dry-run writes nothing
