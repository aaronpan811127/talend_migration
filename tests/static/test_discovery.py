"""Static checks on migration/discovery/ (talend-migration-discovery skill, references/discovery-contract.md).

Skipped until discovery has produced a wave plan. Then: the plan passes check_wave_plan.py's rules 1-5
(including a stale-approval check with git), and - once approved - every existing wave folder matches its
plan entry (rule 6).
"""
import csv
import importlib.util

import pytest

from project import DISCOVERY, JOBS_CSV, ROOT, SKILLS, wave_dirs, warn

SCRIPT = SKILLS / "talend-migration-discovery" / "scripts" / "check_wave_plan.py"


def _checker():
    spec = importlib.util.spec_from_file_location("check_wave_plan", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def discovery():
    if not (DISCOVERY / "wave_plan.yml").is_file():
        pytest.skip("no migration/discovery/wave_plan.yml yet (discovery not done)")
    chk = _checker()
    return chk, chk.load(DISCOVERY)


def test_discovery_skill_is_present():
    assert SCRIPT.is_file(), "talend-migration-discovery/scripts/check_wave_plan.py missing"


def test_plan_follows_the_contract(discovery):
    chk, data = discovery
    problems, warnings = chk.check(data)
    for w in warnings:
        warn(f"discovery: {w}")
    assert not problems, problems


def test_approval_not_stale(discovery):
    chk, data = discovery
    stale = chk.stale_approval(DISCOVERY, data["plan"], ROOT)
    assert not stale, f"wave_plan approval is stale - {stale} changed after approved_commit; set status: proposed and approve again"


def test_wave_folders_match_the_plan(discovery):
    """Rule 6: once approved, each existing wave folder lists exactly its plan entry's jobs."""
    _, data = discovery
    plan = data["plan"]
    if plan.get("status") != "approved":
        pytest.skip("plan not approved yet")
    planned = {w["wave"]: set(w.get("jobs") or []) for w in plan.get("waves") or []}
    problems = []
    for folder in wave_dirs():
        if folder.name not in planned:
            warn(f"{folder.name} is not in the approved wave plan")
            continue
        path = folder / JOBS_CSV
        jobs = set()
        if path.is_file():
            with open(path, newline="") as fh:
                jobs = {r["talend_job"] for r in csv.DictReader(fh)}
        if jobs != planned[folder.name]:
            problems.append(f"{folder.name}: jobs.csv has {sorted(jobs)}, the plan has {sorted(planned[folder.name])}")
    assert not problems, problems
