"""wave_status.py: one action per wave from the approved plan and the waves' checkpoints on their branches.

The fixture is a fresh git repo with a bare origin, so open (unmerged) and merged branches are real.
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[3] / ".claude" / "skills" / "talend-migration-orchestration" / "scripts" / "wave_status.py"
_spec = importlib.util.spec_from_file_location("wave_status", SCRIPT)
ws = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ws)

BRANCH_TS = "20261201-0000"
# wave -> (depends_on, where its checkpoint lives, step, attempts)
WAVES = {
    "wave_02": ([], "main", "done", 0),             # all jobs done on main
    "wave_03": (["wave_02"], None, None, 0),          # upstream done, no folder
    "wave_04": (["wave_03"], None, None, 0),          # upstream not done
    "wave_05": ([], "branch", "spec", 0),            # Phase 1 with the owner
    "wave_06": ([], "branch", "ready", 0),           # Phase 2 may start
    "wave_07": ([], "branch", "convert", 0),         # Phase 2 continues
    "wave_08": ([], "branch", "convert", 3),         # retry limit reached
    "wave_09": ([], "branch", "pr_review", 0),       # PR open
    "wave_10": ([], "merged", "pr_review", 0),       # PR merged, not cut over
    "wave_11": ([], "branch", "convert", 0),         # a session is live
}
EXPECTED = {
    "wave_02": "done", "wave_03": "start_phase1", "wave_04": "wait_upstream", "wave_05": "phase1",
    "wave_06": "dispatch", "wave_07": "dispatch", "wave_08": "retry_limit", "wave_09": "pr_review",
    "wave_10": "merged", "wave_11": "running",
}


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()


def write(repo, path, text):
    p = repo / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def wave_files(repo, wave, step, attempts):
    status = "done" if step == "done" else "converting"
    write(repo, f"migration/{wave}/progress/jobs.csv",
          f"talend_job,job_key,owner,status,notes\nJob{wave[-2:]},{wave}_job,owner{wave[-2:]}@example.com,{status},\n")
    write(repo, f"migration/{wave}/progress/checkpoint.yml", yaml.safe_dump({
        "wave": wave, "step": step, "attempts": attempts, "max_attempts": 3,
        "blocked_on": ["tJava_1"] if attempts else [], "next": [f"continue {wave}"]}))


def commit_all(repo, msg):
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg)


def set_plan(repo, status):
    write(repo, "migration/discovery/wave_plan.yml", yaml.safe_dump({
        "status": status, "approved_by": "lead@example.com", "approved_at": "2026-12-01T00:00Z",
        "approved_commit": "abc1234",
        "waves": [{"wave": w, "grouping": "g", "jobs": [f"Job{w[-2:]}"], "depends_on": d, "complexity": "LOW"}
                  for w, (d, *_ ) in WAVES.items()],
        "excluded": []}, sort_keys=False))


@pytest.fixture
def repo(tmp_path):
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    git(work, "config", "user.email", "t@example.com")
    git(work, "config", "user.name", "t")
    git(work, "remote", "add", "origin", str(origin))
    set_plan(work, "approved")
    wave_files(work, "wave_02", "done", 0)
    commit_all(work, "main: plan, wave_02 done")
    git(work, "push", "-q", "origin", "main")
    for wave, (_, where, step, attempts) in WAVES.items():
        if where not in ("branch", "merged"):
            continue
        branch = f"migrate/{wave}/{BRANCH_TS}"
        git(work, "switch", "-q", "-c", branch, "main")
        wave_files(work, wave, step, attempts)
        commit_all(work, f"{wave}: checkpoint - {step}")
        git(work, "push", "-q", "origin", branch)
        git(work, "switch", "-q", "main")
        if where == "merged":
            git(work, "merge", "-q", "--no-ff", "-m", f"merge {wave}", branch)
            git(work, "push", "-q", "origin", "main")
    git(work, "fetch", "-q", "origin")
    return work


def actions(repo, running=(), max_parallel=3):
    _, states = ws.wave_states(repo, "origin", "migration/discovery", set(running), max_parallel)
    return {s["wave"]: s["action"] for s in states}, {s["wave"]: s for s in states}


def test_one_action_per_wave(repo):
    got, _ = actions(repo, running={"wave_11"})
    assert got == EXPECTED


def test_slots_cap_dispatch_in_plan_order(repo):
    got, _ = actions(repo, running={"wave_11"}, max_parallel=2)    # wave_11 takes one of the two slots
    assert (got["wave_06"], got["wave_07"]) == ("dispatch", "queued")
    got, _ = actions(repo, running={"wave_11"}, max_parallel=1)
    assert (got["wave_06"], got["wave_07"]) == ("queued", "queued")


def test_running_outside_the_plan_takes_no_slot(repo):
    got, _ = actions(repo, running={"wave_99"}, max_parallel=1)
    assert (got["wave_06"], got["wave_07"], got["wave_11"]) == ("dispatch", "queued", "queued")


def test_reads_the_open_branch_else_main(repo):
    _, st = actions(repo)
    assert st["wave_06"]["ref"] == f"origin/migrate/wave_06/{BRANCH_TS}"
    assert st["wave_10"]["ref"] == "origin/main"                     # merged: its branch is no longer open
    assert st["wave_03"]["ref"] is None and st["wave_03"]["attempts"] is None
    assert st["wave_05"]["owner"] == "owner05@example.com"
    assert st["wave_08"]["blocked_on"] == ["tJava_1"] and st["wave_08"]["who"] == "person"


def test_newest_open_branch_wins(repo):
    newer = "migrate/wave_06/20261202-0000"
    git(repo, "switch", "-q", "-c", newer, f"origin/migrate/wave_06/{BRANCH_TS}")
    wave_files(repo, "wave_06", "spec", 0)
    commit_all(repo, "wave_06: back to Phase 1")
    git(repo, "push", "-q", "origin", newer)
    git(repo, "switch", "-q", "main")
    got, st = actions(repo)
    assert st["wave_06"]["ref"] == f"origin/{newer}" and got["wave_06"] == "phase1"


def test_plan_not_approved_is_an_error(repo):
    set_plan(repo, "proposed")
    commit_all(repo, "plan back to proposed")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "fetch", "-q", "origin")
    with pytest.raises(ValueError, match="not approved"):
        actions(repo)
    assert ws.main(["--repo", str(repo)]) == 1
    assert ws.main(["--repo", str(repo), "--discovery-dir", "nowhere"]) == 1


def test_cli_json_is_deterministic_and_text_summarises(repo):
    cmd = [sys.executable, str(SCRIPT), "--repo", str(repo), "--running", "wave_11"]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    runs = [subprocess.run([*cmd, "--json"], capture_output=True, text=True, check=True, env=env).stdout for _ in range(2)]
    assert runs[0] == runs[1]
    out = json.loads(runs[0])
    assert out["all_done"] is False and out["max_parallel"] == 3
    assert {w["wave"]: w["action"] for w in out["waves"]} == EXPECTED
    text = subprocess.run(cmd, capture_output=True, text=True, check=True, env=env).stdout
    assert text.strip().splitlines()[-1] == "1/10 waves done"
