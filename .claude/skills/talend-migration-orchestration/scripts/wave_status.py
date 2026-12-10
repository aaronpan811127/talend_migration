"""Report every wave of the approved wave plan and the orchestrator's next action for it.

Reads migration/discovery/wave_plan.yml from <remote>/main and, for each wave in it, the wave's
progress/checkpoint.yml and progress/jobs.csv - from its newest open migration branch
(<remote>/migrate/wave_NN/<YYYYMMDD-HHMM>, not yet merged into <remote>/main), else from <remote>/main.
Read-only: it changes no file, fetches nothing and starts nothing (run `git fetch` first). Same refs and
arguments give the same output.

Actions (who acts next):
  done           every job in jobs.csv on main is done                         - nobody
  merged         the wave's PRs are merged; jobs are marked done after cutover  - a person
  wait_upstream  a depends_on wave isn't done yet                               - nobody
  start_phase1   may start, no wave folder yet: the owner runs Phase 1          - a person
  phase1         Phase 1 (setup/analyze/spec) in progress with the owner        - a person
  dispatch       Phase 2 step, no session running, a slot is free               - the orchestrator
  queued         as dispatch, but all --max-parallel slots are taken            - nobody (next cycle)
  running        a session for the wave is live (--running)                     - nobody
  retry_limit    attempts reached max_attempts                                  - a person
  pr_review      PRs open, waiting for review and merge                         - a person
  unknown        the checkpoint's step isn't a known value                      - a person

Exit code 1 if the plan is missing or not approved.

Usage:
    python .claude/skills/talend-migration-orchestration/scripts/wave_status.py
    python .claude/skills/talend-migration-orchestration/scripts/wave_status.py --running wave_02,wave_03 --max-parallel 3 --json
"""
import argparse
import csv
import io
import json
import subprocess
import sys

import yaml

PHASE1 = {"setup", "analyze", "spec"}
PHASE2 = {"ready", "convert", "job_yamls", "tests", "validate"}
WHO = {"done": "nobody", "merged": "person", "wait_upstream": "nobody", "start_phase1": "person",
       "phase1": "person", "dispatch": "orchestrator", "queued": "nobody", "running": "nobody",
       "retry_limit": "person", "pr_review": "person", "unknown": "person"}


def _git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r


def show(repo, ref, path):
    """A file's text at ref, or None if it doesn't exist there."""
    r = _git(repo, "show", f"{ref}:{path}", check=False)
    return r.stdout if r.returncode == 0 else None


def open_branch(repo, remote, wave):
    """The newest migrate/<wave>/<timestamp> branch on remote not merged into remote/main, or None."""
    out = _git(repo, "for-each-ref", f"--no-merged={remote}/main", "--format=%(refname:short)",
               f"refs/remotes/{remote}/migrate/{wave}/").stdout.split()
    return max(out) if out else None


def job_rows(text):
    return list(csv.DictReader(io.StringIO(text))) if text else []


def all_done(text):
    rows = job_rows(text)
    return bool(rows) and all(r.get("status") == "done" for r in rows)


def wave_states(repo, remote, discovery_dir, running, max_parallel):
    """(plan, [state per wave in plan order]); raises ValueError if the plan is missing or not approved."""
    main = f"{remote}/main"
    text = show(repo, main, f"{discovery_dir}/wave_plan.yml")
    if text is None:
        raise ValueError(f"no {discovery_dir}/wave_plan.yml on {main} - run discovery first")
    plan = yaml.safe_load(text) or {}
    if plan.get("status") != "approved":
        raise ValueError(f"wave plan on {main} is '{plan.get('status')}', not approved - nothing may start")
    waves = plan.get("waves") or []
    free = max_parallel - len(running & {w["wave"] for w in waves})
    states = []
    for w in waves:
        wave = w["wave"]
        branch = open_branch(repo, remote, wave)
        cp_path, jobs_path = f"migration/{wave}/progress/checkpoint.yml", f"migration/{wave}/progress/jobs.csv"
        ref = branch if branch and show(repo, branch, cp_path) is not None else main
        cp_text = show(repo, ref, cp_path)
        cp = (yaml.safe_load(cp_text) or {}) if cp_text else None
        rows = job_rows(show(repo, ref, jobs_path))
        step = (cp or {}).get("step")
        attempts, max_attempts = (cp or {}).get("attempts") or 0, (cp or {}).get("max_attempts") or 3
        upstream_done = all(all_done(show(repo, main, f"migration/{u}/progress/jobs.csv"))
                            for u in w.get("depends_on") or [])
        if all_done(show(repo, main, jobs_path)):
            action = "done"
        elif cp is None:
            action = "start_phase1" if upstream_done else "wait_upstream"
        elif wave in running:
            action = "running"
        elif attempts >= max_attempts:
            action = "retry_limit"
        elif step in PHASE1:
            action = "phase1"
        elif step in ("pr_review", "done"):
            action = "pr_review" if branch else "merged"
        elif step in PHASE2:
            action = "dispatch" if free > 0 else "queued"
            free -= action == "dispatch"
        else:
            action = "unknown"
        states.append({
            "wave": wave, "action": action, "who": WHO[action], "step": step,
            "ref": ref if cp is not None else None,
            "owner": next((r["owner"] for r in rows if r.get("owner")), None),
            "attempts": attempts if cp is not None else None, "max_attempts": max_attempts if cp is not None else None,
            "blocked_on": list((cp or {}).get("blocked_on") or []),
            "next": list((cp or {}).get("next") or [])[:1],
            "depends_on": list(w.get("depends_on") or []),
        })
    return plan, states


def render(states):
    lines = []
    for s in states:
        extra = [f"step={s['step']}"] if s["step"] else []
        if s["attempts"] is not None:
            extra.append(f"attempts={s['attempts']}/{s['max_attempts']}")
        if s["owner"]:
            extra.append(f"owner={s['owner']}")
        if s["blocked_on"]:
            extra.append(f"blocked_on={len(s['blocked_on'])}")
        if s["ref"]:
            extra.append(f"ref={s['ref']}")
        lines.append(f"{s['wave']:8} {s['action']:13} {s['who']:12} {' '.join(extra)}".rstrip())
    done = sum(s["action"] == "done" for s in states)
    lines.append(f"{done}/{len(states)} waves done")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Report every wave of the approved plan and the orchestrator's next action.")
    ap.add_argument("--repo", default=".", help="git repository root (a clone with the remote fetched)")
    ap.add_argument("--remote", default="origin", help="remote whose main and migrate/... branches are read")
    ap.add_argument("--discovery-dir", default="migration/discovery", help="folder of wave_plan.yml, relative to the repo root")
    ap.add_argument("--running", default="", help="comma-separated waves with a live session, e.g. wave_02,wave_03")
    ap.add_argument("--max-parallel", type=int, default=3, help="most waves with a live Phase 2 session at once (default 3)")
    ap.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = ap.parse_args(argv)
    running = {w.strip() for w in args.running.split(",") if w.strip()}
    try:
        plan, states = wave_states(args.repo, args.remote, args.discovery_dir, running, args.max_parallel)
    except (ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"approved_commit": plan.get("approved_commit"), "max_parallel": args.max_parallel,
                          "all_done": all(s["action"] == "done" for s in states), "waves": states}, indent=2))
    else:
        print(render(states))
    return 0


if __name__ == "__main__":
    sys.exit(main())
