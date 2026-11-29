"""Check a discovery wave plan against its inventory and dependencies, and list the waves that may start.

Validates migration/discovery/wave_plan.yml with the rules in references/discovery-contract.md: every job
in exactly one wave or excluded, a DAG of waves (no cycles, known depends_on), every dependency respected,
and - for an approved plan - the approval fields, confirmed derived/inferred edges, complexity filled, no
open questions, and (with git) an approval not made stale by later changes. Exit code 1 on any problem.

With --ready it prints the waves a person or thin controller may start now: the plan is approved, the wave
has no folder yet, and every wave in its depends_on is done (all its jobs done in progress/jobs.csv).

Usage:
    python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py
    python .claude/skills/talend-migration-discovery/scripts/check_wave_plan.py --discovery-dir migration/discovery --ready
"""
import argparse
import csv
import datetime
import re
import subprocess
import sys
from pathlib import Path

import yaml

WAVE_RX = re.compile(r"^wave_\d{2}$")
SHA_RX = re.compile(r"^[0-9a-f]{7,40}$")       # a git commit
SHA256_RX = re.compile(r"^[0-9a-f]{64}$")      # a file hash
TIME_FMT = "%Y-%m-%dT%H:%MZ"
COMPLEXITY = {"LOW", "MEDIUM", "HIGH", "VERY_HIGH"}
PROVENANCE = {"observed", "derived", "inferred"}
KINDS = {"child_job", "table", "schedule", "other"}
APPROVAL_KEYS = ("status", "approved_by", "approved_at", "approved_commit")


def load(discovery_dir: Path) -> dict:
    def y(name):
        p = discovery_dir / name
        return (yaml.safe_load(p.read_text()) or {}) if p.is_file() else None
    oq = discovery_dir / "decisions" / "open_questions.md"
    return {"inventory": y("inventory.yml"), "dependencies": y("dependencies.yml"), "plan": y("wave_plan.yml"),
            "open_questions": oq.read_text() if oq.is_file() else None}


def open_questions(text) -> list:
    """Bullets of decisions/open_questions.md, or ['None']."""
    if text is None:
        return ["<missing decisions/open_questions.md>"]
    body = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    items = [l.strip()[2:].strip() for l in body.splitlines() if l.strip().startswith(("* ", "- "))]
    return items or (["None"] if any(l.strip().rstrip(".") == "None" for l in body.splitlines()) else [])


def _reach(graph: dict, start: str) -> set:
    seen, stack = set(), list(graph.get(start, []))
    while stack:
        n = stack.pop()
        if n not in seen:
            seen.add(n)
            stack.extend(graph.get(n, []))
    return seen


def find_cycle(graph: dict):
    """A list of nodes forming a cycle, or None."""
    state, path = {}, []

    def visit(n):
        state[n] = 1
        path.append(n)
        for m in graph.get(n, []):
            if state.get(m) == 1:
                return path[path.index(m):] + [m]
            if state.get(m) is None:
                found = visit(m)
                if found:
                    return found
        state[n] = 2
        path.pop()
        return None

    for n in sorted(graph):
        if state.get(n) is None:
            found = visit(n)
            if found:
                return found
    return None


def check(data: dict) -> tuple:
    """(problems, warnings) for a loaded discovery folder."""
    problems, warnings = [], []
    inv, deps, plan = data.get("inventory"), data.get("dependencies"), data.get("plan")
    for name, value in (("inventory.yml", inv), ("dependencies.yml", deps), ("wave_plan.yml", plan)):
        if value is None:
            problems.append(f"{name} missing")
    if problems:
        return problems, warnings
    jobs = {j.get("job"): j for j in inv.get("jobs") or []}
    if len(jobs) != len(inv.get("jobs") or []):
        problems.append("inventory.yml lists a job more than once")
    for name, j in jobs.items():
        if not SHA256_RX.match(str(j.get("sha256", ""))):
            problems.append(f"inventory: {name} needs a sha256 of its .item file")
        if j.get("complexity") is not None and j["complexity"] not in COMPLEXITY:
            problems.append(f"inventory: {name} complexity must be one of {sorted(COMPLEXITY)} or null")

    edges = deps.get("edges") or []
    for e in edges:
        tag = f"dependency {e.get('job')} -> {e.get('on')} ({e.get('kind')})"
        if e.get("provenance") not in PROVENANCE:
            problems.append(f"{tag}: provenance must be one of {sorted(PROVENANCE)}")
        if e.get("kind") not in KINDS:
            problems.append(f"{tag}: kind must be one of {sorted(KINDS)}")
        for side in ("job", "on"):
            if e.get(side) not in jobs:
                problems.append(f"{tag}: {e.get(side)} is not in inventory.yml (record external dependencies in risks.md)")

    waves = plan.get("waves") or []
    wave_ids = [w.get("wave") for w in waves]
    if len(wave_ids) != len(set(wave_ids)):
        problems.append("wave_plan: wave ids must be unique")
    bad_ids = [w for w in wave_ids if not WAVE_RX.match(str(w))]
    if bad_ids:
        problems.append(f"wave_plan: wave ids must be wave_NN, got {bad_ids}")
    wave_of, counts = {}, {}
    for w in waves:
        if not str(w.get("grouping") or "").strip():
            problems.append(f"wave_plan: {w.get('wave')} needs a grouping (why these jobs are one wave)")
        if not w.get("jobs"):
            problems.append(f"wave_plan: {w.get('wave')} has no jobs")
        for job in w.get("jobs") or []:
            counts[job] = counts.get(job, 0) + 1
            wave_of[job] = w.get("wave")
    excluded = {}
    for x in plan.get("excluded") or []:
        counts[x.get("job")] = counts.get(x.get("job"), 0) + 1
        excluded[x.get("job")] = x
        if not str(x.get("reason") or "").strip():
            problems.append(f"wave_plan: excluded {x.get('job')} needs a reason")
    missing = sorted(set(jobs) - set(counts))
    unknown = sorted(set(counts) - set(jobs))
    twice = sorted(j for j, n in counts.items() if n > 1)
    if missing:
        problems.append(f"wave_plan: jobs in no wave and not excluded: {missing}")
    if unknown:
        problems.append(f"wave_plan: jobs not in inventory.yml: {unknown}")
    if twice:
        problems.append(f"wave_plan: jobs in more than one wave (or both in a wave and excluded): {twice}")

    graph = {w.get("wave"): list(w.get("depends_on") or []) for w in waves}
    for wid, ups in graph.items():
        for u in ups:
            if u == wid:
                problems.append(f"wave_plan: {wid} depends on itself")
            elif u not in graph:
                problems.append(f"wave_plan: {wid} depends on unknown wave {u}")
    cycle = find_cycle(graph)
    if cycle:
        problems.append(f"wave_plan: waves form a cycle: {' -> '.join(cycle)}")
    for e in edges:
        a, b = wave_of.get(e.get("job")), wave_of.get(e.get("on"))
        if e.get("job") in excluded or e.get("on") in excluded:
            other = e.get("on") if e.get("job") not in excluded else e.get("job")
            if other in wave_of:
                warnings.append(f"dependency {e['job']} -> {e['on']} involves an excluded job - check {other} doesn't need it")
            continue
        if a and b and a != b and b not in _reach(graph, a):
            problems.append(f"wave_plan: {e['job']} ({a}) depends on {e['on']} ({b}) via {e.get('via')}, "
                            f"but {a} doesn't depend on {b} - add it to depends_on or move the jobs together")
    for w in waves:
        levels = [jobs[j].get("complexity") for j in w.get("jobs") or [] if j in jobs and jobs[j].get("complexity")]
        order = ["LOW", "MEDIUM", "HIGH", "VERY_HIGH"]
        if levels and w.get("complexity") not in (None, max(levels, key=order.index)):
            warnings.append(f"wave_plan: {w['wave']} complexity {w.get('complexity')} isn't the highest of its jobs ({max(levels, key=order.index)})")

    status = plan.get("status")
    if status not in ("proposed", "approved"):
        problems.append(f"wave_plan: status must be proposed or approved, got {status!r}")
    if status == "approved":
        if "@" not in str(plan.get("approved_by") or ""):
            problems.append("wave_plan: approved_by must be the approving person's email")
        try:
            datetime.datetime.strptime(str(plan.get("approved_at")), TIME_FMT)
        except ValueError:
            problems.append("wave_plan: approved_at must be UTC YYYY-MM-DDTHH:MMZ")
        if not SHA_RX.match(str(plan.get("approved_commit") or "")):
            problems.append("wave_plan: approved_commit must be the commit that was approved")
        unconfirmed = [f"{e.get('job')} -> {e.get('on')}" for e in edges
                       if e.get("provenance") in ("derived", "inferred") and "@" not in str(e.get("confirmed_by") or "")]
        if unconfirmed:
            problems.append(f"wave_plan: approved, but derived/inferred dependencies aren't confirmed by a person: {unconfirmed}")
        unscored = sorted(n for n, j in jobs.items() if not j.get("complexity") and n not in excluded)
        if unscored:
            problems.append(f"wave_plan: approved, but jobs have no complexity (Lakebridge Analyzer): {unscored}")
        oq = open_questions(data.get("open_questions"))
        if oq != ["None"]:
            problems.append(f"wave_plan: approved, but decisions/open_questions.md isn't None: {oq}")
    return problems, warnings


def _strip_approval(plan: dict) -> dict:
    return {k: v for k, v in (plan or {}).items() if k not in APPROVAL_KEYS}


def stale_approval(discovery_dir: Path, plan: dict, repo: Path) -> list:
    """Files changed since approved_commit (wave_plan.yml compared without its approval fields). [] if fresh."""
    sha = str((plan or {}).get("approved_commit") or "")
    if (plan or {}).get("status") != "approved" or not SHA_RX.match(sha):
        return []
    rel = discovery_dir.resolve().relative_to(repo.resolve())

    def at(name):
        r = subprocess.run(["git", "-C", str(repo), "show", f"{sha}:{(rel / name).as_posix()}"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    changed = []
    for name in ("inventory.yml", "dependencies.yml"):
        old, now = at(name), (discovery_dir / name).read_text() if (discovery_dir / name).is_file() else None
        if old is None or old != now:
            changed.append(name)
    old_plan = at("wave_plan.yml")
    if old_plan is None or _strip_approval(yaml.safe_load(old_plan)) != _strip_approval(plan):
        changed.append("wave_plan.yml")
    return changed


def wave_done(wave_dir: Path) -> bool:
    path = wave_dir / "progress" / "jobs.csv"
    if not path.is_file():
        return False
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh))
    return bool(rows) and all(r.get("status") == "done" for r in rows)


def ready_waves(plan: dict, migration_dir: Path) -> list:
    """Waves that may start: plan approved, no folder yet, every depends_on wave done."""
    if (plan or {}).get("status") != "approved":
        return []
    out = []
    for w in plan.get("waves") or []:
        if (migration_dir / w["wave"]).exists():
            continue
        if all(wave_done(migration_dir / u) for u in w.get("depends_on") or []):
            out.append(w["wave"])
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check a discovery wave plan; list the waves that may start.")
    ap.add_argument("--discovery-dir", default="migration/discovery", help="folder with inventory.yml, dependencies.yml, wave_plan.yml")
    ap.add_argument("--repo", default=".", help="git repository root, for the stale-approval check")
    ap.add_argument("--ready", action="store_true", help="also print the waves that may start now")
    args = ap.parse_args(argv)
    discovery_dir = Path(args.discovery_dir)
    data = load(discovery_dir)
    problems, warnings = check(data)
    if not problems:
        stale = stale_approval(discovery_dir, data["plan"], Path(args.repo))
        if stale:
            problems.append(f"wave_plan: approval is stale - {stale} changed after approved_commit; set status: proposed and approve again")
    for w in warnings:
        print(f"warning: {w}")
    for p in problems:
        print(f"problem: {p}")
    if args.ready and not problems:
        ready = ready_waves(data["plan"], discovery_dir.parent)
        print("ready to start: " + (", ".join(ready) if ready else "none"))
    print(f"{len(problems)} problem(s), {len(warnings)} warning(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
