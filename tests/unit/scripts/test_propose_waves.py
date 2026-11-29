"""propose_waves.py: deterministic DAG from inventory + dependencies (synthetic export, talend_fixture.py)."""
import pytest
import yaml

from unit.scripts.talend_fixture import load_script, write_export

inv, prop, chk = load_script("inventory_talend"), load_script("propose_waves"), load_script("check_wave_plan")


def _discovery(tmp_path):
    out = tmp_path / "migration" / "discovery"
    inv.main(["--export-dir", str(write_export(tmp_path / "export")), "--out-dir", str(out)])
    return out


def _y(p):
    return yaml.safe_load(p.read_text())


def test_child_jobs_together_dependents_later(tmp_path):
    d = _discovery(tmp_path)
    plan = prop.propose(_y(d / "inventory.yml"), _y(d / "dependencies.yml"))
    waves = {w["wave"]: w for w in plan["waves"]}
    where = {j: w["wave"] for w in plan["waves"] for j in w["jobs"]}
    assert where["ParentLoad"] == where["ChildStage"]                         # tRunJob: same wave
    assert waves[where["ReportOrders"]]["depends_on"] == [where["ChildStage"]]  # reads what ChildStage writes
    assert waves[where["Standalone"]]["depends_on"] == []
    assert plan["status"] == "proposed" and plan["approved_by"] is None
    assert sorted(where) == ["ChildStage", "ParentLoad", "ReportOrders", "Standalone"]


def test_proposed_plan_passes_the_checker(tmp_path):
    d = _discovery(tmp_path)
    assert prop.main(["--discovery-dir", str(d)]) == 0
    (d / "decisions").mkdir()
    (d / "decisions" / "open_questions.md").write_text("# open questions\n\nNone\n")
    problems, _ = chk.check(chk.load(d))
    assert problems == []


def test_deterministic_and_wave_numbers(tmp_path):
    d = _discovery(tmp_path)
    a = prop.propose(_y(d / "inventory.yml"), _y(d / "dependencies.yml"))
    b = prop.propose(_y(d / "inventory.yml"), _y(d / "dependencies.yml"))
    assert a == b
    assert [w["wave"] for w in a["waves"]] == ["wave_02", "wave_03", "wave_04"]
    c = prop.propose(_y(d / "inventory.yml"), _y(d / "dependencies.yml"), taken={"wave_02"})
    assert "wave_02" not in [w["wave"] for w in c["waves"]]


def test_max_jobs_splits_groups(tmp_path):
    inventory = {"jobs": [{"job": f"J{i}", "components": {"tMap": 1}, "complexity": "LOW"} for i in range(5)]}
    plan = prop.propose(inventory, {"edges": []}, max_jobs=2)
    assert [len(w["jobs"]) for w in plan["waves"]] == [2, 2, 1]


def test_excluded_jobs_left_out(tmp_path):
    d = _discovery(tmp_path)
    plan = prop.propose(_y(d / "inventory.yml"), _y(d / "dependencies.yml"),
                        excluded=[{"job": "Standalone", "reason": "retired"}])
    assert "Standalone" not in [j for w in plan["waves"] for j in w["jobs"]]
    assert plan["excluded"] == [{"job": "Standalone", "reason": "retired"}]


def test_cycle_is_an_error():
    inventory = {"jobs": [{"job": "A", "components": {}}, {"job": "B", "components": {}}]}
    edges = {"edges": [{"job": "A", "on": "B", "kind": "table", "via": "T1"}, {"job": "B", "on": "A", "kind": "table", "via": "T2"}]}
    with pytest.raises(prop.CycleError):
        prop.propose(inventory, edges)


def test_refuses_to_overwrite_an_approved_plan(tmp_path):
    d = _discovery(tmp_path)
    (d / "wave_plan.yml").write_text("status: approved\nwaves: []\n")
    with pytest.raises(SystemExit):
        prop.main(["--discovery-dir", str(d)])
