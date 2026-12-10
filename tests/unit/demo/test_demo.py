"""The demo estate (demo/): the generator is deterministic, the parser sees what the demo is built to show,
and the answer key turns the draft into a plan check_wave_plan accepts as approved. No Spark needed."""
import copy
import hashlib
import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]
DEMO = ROOT / "demo"
SCRIPTS = ROOT / ".claude" / "skills" / "talend-migration-discovery" / "scripts"


def _load(path: Path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


gen = _load(DEMO / "generate_export.py")
inv = _load(SCRIPTS / "inventory_talend.py")
chk = _load(SCRIPTS / "check_wave_plan.py")
KEY = yaml.safe_load((DEMO / "answer_key.yml").read_text())


def _digest(root: Path) -> str:
    return hashlib.sha256(b"".join(p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file())).hexdigest()


@pytest.fixture(scope="module")
def parsed(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo")
    gen.write(out)
    disc = out / "discovery"
    assert inv.main(["--export-dir", str(out / "talend_export"), "--out-dir", str(disc)]) == 0
    return out, yaml.safe_load((disc / "inventory.yml").read_text()), yaml.safe_load((disc / "dependencies.yml").read_text())


def test_generator_is_deterministic(parsed, tmp_path):
    out, _, _ = parsed
    gen.write(tmp_path)
    for part in ("talend_export", "source_files"):
        assert _digest(out / part) == _digest(tmp_path / part)


def test_parser_sees_the_demo_traps(parsed):
    _, inventory, deps = parsed
    jobs = {j["job"]: j for j in inventory["jobs"]}
    assert len(jobs) == 12 and set(jobs) == set(KEY["complexity"])
    assert jobs["OrdersLoad"]["version"] == "0.2" and jobs["OrdersLoad"]["skipped_versions"] == ["0.1"]
    assert sorted(jobs["DailyMaster"]["child_jobs"]) == ["CustomerEnrichment", "DailySalesSummary"]
    assert {"tJavaRow_1", "tSnowflakeRow_1"} <= set(jobs["CustomerEnrichment"]["needs_review"])
    audit = [e for e in deps["edges"] if e.get("via") == "ETL_AUDIT"]
    assert len(audit) == 10 and all(e["job"] == "DailyMaster" for e in audit)      # the false-dependency trap
    writers = {t for j in jobs.values() for t in j["tables_written"]}
    assert not {"ORDERS", "DIM_CUSTOMER", "DIM_PRODUCT", "RETURNS"} & writers      # written by procedures only


def test_rounding_trap_has_cases():
    assert gen.half_even_cases() >= 10
    assert all(Decimal(p) for p in gen.PRICES)


def _refine(inventory, deps):
    """Apply the answer key, as the person does in discovery."""
    inventory, deps = copy.deepcopy(inventory), copy.deepcopy(deps)
    for j in inventory["jobs"]:
        j["complexity"] = KEY["complexity"][j["job"]]
    drop = {(e["job"], e["on"], e["via"]) for e in KEY["remove_edges"]}
    edges = [e for e in deps["edges"] if (e["job"], e["on"], e.get("via")) not in drop]
    for e in edges:
        if e["provenance"] == "derived":
            e["confirmed_by"] = "demo.lead@example.com"
    edges += [{**e, "provenance": "inferred", "confirmed_by": "demo.lead@example.com"} for e in KEY["add_edges"]]
    deps["edges"] = edges
    plan = {"status": "approved", "approved_by": "demo.lead@example.com", "approved_at": "2026-12-10T00:00Z",
            "approved_commit": "0000000", **copy.deepcopy(KEY["plan"])}
    return {"inventory": inventory, "dependencies": deps, "plan": plan, "open_questions": "# Open questions\n\nNone\n"}


def _problems(data):
    return chk.check(data)[0]


def test_answer_key_gives_an_approvable_plan(parsed):
    _, inventory, deps = parsed
    assert _problems(_refine(inventory, deps)) == []


def test_without_the_inferred_edges_the_plan_breaks(parsed):
    """Waves must follow the procedure-written tables: moving FactSalesBuild before the loads is caught."""
    _, inventory, deps = parsed
    data = _refine(inventory, deps)
    data["plan"]["waves"][1]["depends_on"] = []
    assert any("FactSalesBuild" in p or "wave_03" in p for p in _problems(data))


def test_unconfirmed_draft_is_not_approvable(parsed):
    _, inventory, deps = parsed
    data = _refine(inventory, deps)
    data["dependencies"] = copy.deepcopy(deps)                                   # ETL_AUDIT edges back, unconfirmed
    assert any("confirm" in p.lower() for p in _problems(data))
