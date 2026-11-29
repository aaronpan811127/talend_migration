"""check_wave_plan.py: each rule of the discovery contract rejects a bad plan; ready-wave rule; stale approval."""
import copy
import subprocess

import pytest
import yaml

from unit.scripts.talend_fixture import load_script

chk = load_script("check_wave_plan")
SHA = "a" * 64


def _data(**over):
    jobs = [{"job": n, "sha256": SHA, "complexity": "LOW"} for n in ("A", "B", "C")]
    data = {
        "inventory": {"jobs": jobs},
        "dependencies": {"edges": [{"job": "C", "on": "A", "kind": "table", "via": "T", "provenance": "derived",
                                    "confirmed_by": "lead@example.com"}]},
        "plan": {"status": "proposed", "approved_by": None, "approved_at": None, "approved_commit": None,
                 "waves": [{"wave": "wave_02", "grouping": "g", "jobs": ["A", "B"], "depends_on": [], "complexity": "LOW"},
                           {"wave": "wave_03", "grouping": "g", "jobs": ["C"], "depends_on": ["wave_02"], "complexity": "LOW"}],
                 "excluded": []},
        "open_questions": "# q\n\nNone\n",
    }
    data = copy.deepcopy(data)
    for k, fn in over.items():
        fn(data)
    return data


def _approve(d):
    d["plan"].update(status="approved", approved_by="lead@example.com", approved_at="2026-11-29T07:00Z", approved_commit="abc1234")


def test_good_plan_passes():
    assert chk.check(_data())[0] == []
    assert chk.check(_data(a=_approve))[0] == []


@pytest.mark.parametrize("label,edit,expect", [
    ("job in no wave", lambda d: d["plan"]["waves"][0]["jobs"].remove("B"), "in no wave"),
    ("job in two waves", lambda d: d["plan"]["waves"][1]["jobs"].append("B"), "more than one wave"),
    ("unknown job", lambda d: d["plan"]["waves"][1]["jobs"].append("Z"), "not in inventory"),
    ("excluded without reason", lambda d: (d["plan"]["waves"][0]["jobs"].remove("B"), d["plan"]["excluded"].append({"job": "B", "reason": ""})), "needs a reason"),
    ("bad wave id", lambda d: d["plan"]["waves"][1].update(wave="wave3"), "wave_NN"),
    ("unknown depends_on", lambda d: d["plan"]["waves"][1].update(depends_on=["wave_09"]), "unknown wave"),
    ("self dependency", lambda d: d["plan"]["waves"][1].update(depends_on=["wave_03"]), "depends on itself"),
    ("cycle", lambda d: d["plan"]["waves"][0].update(depends_on=["wave_03"]), "cycle"),
    ("dependency not respected", lambda d: d["plan"]["waves"][1].update(depends_on=[]), "doesn't depend on"),
    ("missing grouping", lambda d: d["plan"]["waves"][0].update(grouping=""), "needs a grouping"),
    ("edge to unknown job", lambda d: d["dependencies"]["edges"].append({"job": "A", "on": "Ext", "kind": "other", "provenance": "inferred"}), "not in inventory.yml"),
    ("bad provenance", lambda d: d["dependencies"]["edges"][0].update(provenance="guess"), "provenance must be"),
    ("bad sha", lambda d: d["inventory"]["jobs"][0].update(sha256="x"), "sha256"),
    ("approved without approver", lambda d: (_approve(d), d["plan"].update(approved_by=None)), "approved_by"),
    ("approved without commit", lambda d: (_approve(d), d["plan"].update(approved_commit=None)), "approved_commit"),
    ("approved, unconfirmed derived edge", lambda d: (_approve(d), d["dependencies"]["edges"][0].update(confirmed_by=None)), "aren't confirmed"),
    ("approved, job without complexity", lambda d: (_approve(d), d["inventory"]["jobs"][0].update(complexity=None)), "no complexity"),
    ("approved, open question left", lambda d: (_approve(d), d.update(open_questions="* which schedule?\n")), "open_questions"),
])
def test_rule_rejects(label, edit, expect):
    problems = chk.check(_data(e=edit))[0]
    assert any(expect in p for p in problems), f"{label}: expected '{expect}' in {problems}"


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()


def test_stale_approval_with_git(tmp_path):
    repo, d = tmp_path, tmp_path / "migration" / "discovery"
    d.mkdir(parents=True)
    data = _data()
    for name, key in (("inventory.yml", "inventory"), ("dependencies.yml", "dependencies"), ("wave_plan.yml", "plan")):
        (d / name).write_text(yaml.safe_dump(data[key], sort_keys=False))
    _git(repo, "init", "-q"); _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "plan")
    sha = _git(repo, "rev-parse", "--short", "HEAD")
    plan = dict(data["plan"], status="approved", approved_by="lead@example.com", approved_at="2026-11-29T07:00Z", approved_commit=sha)
    (d / "wave_plan.yml").write_text(yaml.safe_dump(plan, sort_keys=False))
    assert chk.stale_approval(d, plan, repo) == []                  # only the approval fields changed
    plan["waves"][1]["jobs"].append("B"); plan["waves"][0]["jobs"].remove("B")
    assert chk.stale_approval(d, plan, repo) == ["wave_plan.yml"]    # the plan itself changed after approval
    (d / "inventory.yml").write_text("jobs: []\n")
    assert "inventory.yml" in chk.stale_approval(d, plan, repo)


def test_ready_waves(tmp_path):
    plan = _data(a=_approve)["plan"]
    mig = tmp_path
    assert chk.ready_waves(plan, mig) == ["wave_02"]                 # wave_03 waits for wave_02
    (mig / "wave_02" / "progress").mkdir(parents=True)
    (mig / "wave_02" / "progress" / "jobs.csv").write_text("talend_job,job_key,owner,status,notes\nA,wave_02_a,x@y,converting,\n")
    assert chk.ready_waves(plan, mig) == []                          # wave_02 started but not done
    (mig / "wave_02" / "progress" / "jobs.csv").write_text("talend_job,job_key,owner,status,notes\nA,wave_02_a,x@y,done,\nB,wave_02_b,x@y,done,\n")
    assert chk.ready_waves(plan, mig) == ["wave_03"]
    assert chk.ready_waves(_data()["plan"], mig) == []               # not approved: nothing starts
