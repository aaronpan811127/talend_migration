"""Draft a wave plan (a DAG of waves) from inventory.yml and dependencies.yml.

Deterministic grouping, for a person to refine before approval:
  1. Jobs linked by child_job edges go in the same unit - a parent runs its child as a task.
  2. Units are ordered by the remaining dependencies (table, schedule, other): a unit's level is one more
     than the highest level it depends on. A dependency cycle between units is an error to resolve first.
  3. Within a level, units with the same component pattern (the set of component types of their jobs) are
     grouped into one wave, up to --max-jobs jobs per wave; larger groups are split.
  4. Each wave depends_on the waves holding the jobs it depends on; its complexity is the highest of its jobs.
Excluded jobs and wave ids already used by an existing plan or migration/wave_NN folder are respected.
Writes wave_plan.yml with status: proposed (never approved - approval is a person's step).

Usage:
    python .claude/skills/talend-migration-discovery/scripts/propose_waves.py --discovery-dir migration/discovery
    python .../propose_waves.py --discovery-dir migration/discovery --max-jobs 8 --first-wave 2 --dry-run
"""
import argparse
import sys
from pathlib import Path

import yaml

ORDER = ["LOW", "MEDIUM", "HIGH", "VERY_HIGH"]


class CycleError(ValueError):
    pass


def _units(jobs: list, edges: list) -> dict:
    """job -> unit id (the smallest job name in its child_job-connected group)."""
    parent = {j: j for j in jobs}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for e in edges:
        if e.get("kind") == "child_job" and e["job"] in parent and e["on"] in parent:
            a, b = find(e["job"]), find(e["on"])
            if a != b:
                parent[max(a, b)] = min(a, b)
    return {j: find(j) for j in jobs}


def _levels(unit_of: dict, edges: list) -> dict:
    """unit -> dependency level; raises CycleError on a cycle between units."""
    deps = {u: set() for u in set(unit_of.values())}
    for e in edges:
        if e["job"] in unit_of and e["on"] in unit_of:
            a, b = unit_of[e["job"]], unit_of[e["on"]]
            if a != b:
                deps[a].add(b)
    level, visiting = {}, set()

    def lv(u, path):
        if u in level:
            return level[u]
        if u in visiting:
            raise CycleError("dependency cycle between jobs: " + " -> ".join(path + [u]))
        visiting.add(u)
        level[u] = 1 + max((lv(d, path + [u]) for d in sorted(deps[u])), default=-1)
        visiting.discard(u)
        return level[u]
    for u in sorted(deps):
        lv(u, [])
    return level


def propose(inventory: dict, dependencies: dict, max_jobs: int = 10, first_wave: int = 2,
            excluded: list = None, taken: set = None) -> dict:
    """A proposed wave_plan dict."""
    excluded = excluded or []
    skip = {x["job"] for x in excluded}
    info = {j["job"]: j for j in inventory.get("jobs") or [] if j["job"] not in skip}
    edges = [e for e in (dependencies or {}).get("edges") or [] if e["job"] in info and e["on"] in info]
    unit_of = _units(sorted(info), edges)
    level = _levels(unit_of, edges)
    members = {}
    for j, u in sorted(unit_of.items()):
        members.setdefault(u, []).append(j)

    def pattern(u):
        return tuple(sorted({c for j in members[u] for c in (info[j].get("components") or {})}))

    groups = {}
    for u in sorted(members, key=lambda u: (level[u], pattern(u), u)):
        groups.setdefault((level[u], pattern(u)), []).append(u)
    taken = set(taken or ())
    number, waves, wave_of = first_wave, [], {}
    for (lvl, pat), units in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
        batch = []
        chunks = []
        for u in units:
            if batch and sum(len(members[x]) for x in batch) + len(members[u]) > max_jobs:
                chunks.append(batch)
                batch = []
            batch.append(u)
        if batch:
            chunks.append(batch)
        for chunk in chunks:
            while f"wave_{number:02d}" in taken:
                number += 1
            wid = f"wave_{number:02d}"
            number += 1
            jobs = sorted(j for u in chunk for j in members[u])
            for j in jobs:
                wave_of[j] = wid
            shown = ", ".join(pat[:6]) + (", ..." if len(pat) > 6 else "")
            levels = [info[j].get("complexity") for j in jobs if info[j].get("complexity") in ORDER]
            waves.append({"wave": wid, "grouping": f"same component pattern ({shown}); dependency level {lvl}",
                          "jobs": jobs, "depends_on": [], "complexity": max(levels, key=ORDER.index) if levels else None})
    by_id = {w["wave"]: w for w in waves}
    for e in edges:
        a, b = wave_of[e["job"]], wave_of[e["on"]]
        if a != b and b not in by_id[a]["depends_on"]:
            by_id[a]["depends_on"].append(b)
    for w in waves:
        w["depends_on"] = sorted(w["depends_on"])
    return {"status": "proposed", "approved_by": None, "approved_at": None, "approved_commit": None,
            "waves": waves, "excluded": excluded}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Draft wave_plan.yml from inventory.yml and dependencies.yml.")
    ap.add_argument("--discovery-dir", default="migration/discovery", help="folder with inventory.yml and dependencies.yml")
    ap.add_argument("--max-jobs", type=int, default=10, help="most jobs per wave (default 10)")
    ap.add_argument("--first-wave", type=int, default=2, help="first wave number to use (default 2; wave_01 is the reference)")
    ap.add_argument("--dry-run", action="store_true", help="print the plan, write nothing")
    args = ap.parse_args(argv)
    d = Path(args.discovery_dir)
    load = lambda name: (yaml.safe_load((d / name).read_text()) or {}) if (d / name).is_file() else None
    inventory, dependencies, old = load("inventory.yml"), load("dependencies.yml"), load("wave_plan.yml")
    if inventory is None:
        ap.error(f"{d / 'inventory.yml'} missing - run inventory_talend.py first")
    if old and old.get("status") == "approved":
        ap.error("wave_plan.yml is approved - edit it by hand (it then needs approving again), don't regenerate it")
    taken = {p.name for p in d.parent.glob("wave_[0-9][0-9]") if p.is_dir()}
    try:
        plan = propose(inventory, dependencies, args.max_jobs, args.first_wave, (old or {}).get("excluded"), taken)
    except CycleError as exc:
        print(f"error: {exc} - resolve it in dependencies.yml (or put the jobs in one wave by hand)", file=sys.stderr)
        return 1
    text = yaml.safe_dump(plan, sort_keys=False, width=120)
    if args.dry_run:
        print(text)
        return 0
    (d / "wave_plan.yml").write_text(text)
    print(f"{len(plan['waves'])} waves proposed for {sum(len(w['jobs']) for w in plan['waves'])} jobs -> {d / 'wave_plan.yml'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
