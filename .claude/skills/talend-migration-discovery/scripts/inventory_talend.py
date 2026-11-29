"""Inventory a Talend export: one entry per job, plus the dependencies the export shows.

Reads every .item file under an unzipped Talend export (Job Designs > Export Items > Include All
Dependencies) and writes inventory.yml and dependencies.yml in the format of
references/discovery-contract.md. Deterministic: the same export gives the same output.

Per job: name and version (from the file name; the highest version wins, older ones are listed in
skipped_versions), sha256 of the file, component counts, tRunJob child jobs, tables read and written
(from TABLE-style parameters of Input / Output / BulkExec components), context variables, and
needs_review - components whose tables or logic the parser can't read (Row, SP, Java, ...).

Dependencies: observed child_job edges (tRunJob) and derived table edges (a job reads a table another
job writes). On a re-run, inferred edges and confirmations in an existing dependencies.yml are kept,
and complexity in an existing inventory.yml is kept for jobs whose sha256 didn't change.

The parser follows the usual Talend export structure (node / elementParameter / contextParameter
elements) and is checked against a synthetic fixture only; check its output on your first real export and
record any gap (with the export's Talend version) in the discovery decisions or risks.

Usage:
    python .claude/skills/talend-migration-discovery/scripts/inventory_talend.py \
        --export-dir /Volumes/main/talend/exports/2026-11-29 --out-dir migration/discovery
    python .../inventory_talend.py --export-dir <dir> --out-dir migration/discovery --dry-run
"""
import argparse
import hashlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml

FILE_RX = re.compile(r"^(?P<job>.+)_(?P<version>\d+\.\d+)\.item$")
TABLE_PARAMS = {"TABLE", "TABLE_NAME", "TABLENAME", "DBTABLE"}
READ_MARKERS = ("Input",)
WRITE_MARKERS = ("Output", "BulkExec")
# Row-named components that are plain transforms, not SQL statements.
TRANSFORM_ROWS = {"tFilterRow", "tUniqRow", "tSampleRow", "tSplitRow", "tAggregateRow", "tSortRow",
                  "tAggregateSortedRow", "tDenormalizeSortedRow", "tNormalize"}


def needs_review(ctype: str) -> bool:
    """Components whose tables or logic the parser can't read: SQL (tDBRow, tSnowflakeRow, ... and *SP stored
    procedure calls), code (Java, Groovy) and shell (tSystem)."""
    return ("Java" in ctype or "Groovy" in ctype or ctype == "tSystem" or ctype.endswith("SP")
            or (ctype.endswith("Row") and ctype not in TRANSFORM_ROWS))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].split(":")[-1]


def _clean(value: str) -> str:
    """Talend stores literals quoted ("STG_ORDERS"); context references stay as context.<name>."""
    v = (value or "").strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v.strip()


def _version_key(v: str):
    return tuple(int(x) for x in v.split("."))


def parse_item(path: Path) -> dict:
    """Facts about one job from its .item file."""
    root = ET.parse(path).getroot()
    components, child_jobs, read, written, review, contexts = {}, set(), set(), set(), set(), set()
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "contextParameter" and el.get("name"):
            contexts.add(el.get("name"))
        if tag != "node" or not el.get("componentName"):
            continue
        ctype = el.get("componentName")
        components[ctype] = components.get(ctype, 0) + 1
        params = {p.get("name"): p.get("value") for p in el if _local(p.tag) == "elementParameter"}
        unique = _clean(params.get("UNIQUE_NAME", "")) or ctype
        if ctype.startswith("tRunJob"):
            child = _clean(params.get("PROCESS", ""))
            if child:
                child_jobs.add(child)
            else:
                review.add(unique)
            continue
        tables = {_clean(v) for k, v in params.items() if k in TABLE_PARAMS and _clean(v)}
        if any(m in ctype for m in WRITE_MARKERS):
            written |= tables
        elif any(m in ctype for m in READ_MARKERS):
            read |= tables
        if needs_review(ctype) or (tables and not any(m in ctype for m in READ_MARKERS + WRITE_MARKERS)):
            review.add(unique)
    return {
        "component_count": sum(components.values()),
        "components": dict(sorted(components.items())),
        "child_jobs": sorted(child_jobs),
        "tables_read": sorted(read),
        "tables_written": sorted(written),
        "needs_review": sorted(review),
        "contexts": sorted(contexts),
    }


def scan(export_dir: Path) -> tuple:
    """(jobs, warnings): the highest version of every job under export_dir."""
    warnings = [f"zip file not scanned - unzip it first: {z.relative_to(export_dir)}" for z in sorted(export_dir.rglob("*.zip"))]
    found = {}
    for path in sorted(export_dir.rglob("*.item")):
        m = FILE_RX.match(path.name)
        if not m:
            warnings.append(f"not a job file name (Name_X.Y.item), skipped: {path.relative_to(export_dir)}")
            continue
        found.setdefault(m.group("job"), []).append((m.group("version"), path))
    jobs = []
    for name in sorted(found):
        versions = sorted(found[name], key=lambda vp: _version_key(vp[0]))
        version, path = versions[-1]
        try:
            facts = parse_item(path)
        except ET.ParseError as exc:
            warnings.append(f"could not parse {path.relative_to(export_dir)}: {exc}")
            continue
        jobs.append({
            "job": name,
            "version": version,
            "file": str(path.relative_to(export_dir)),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            **facts,
            "complexity": None,
            "skipped_versions": [v for v, _ in versions[:-1]],
        })
    return jobs, warnings


def derive_edges(jobs: list) -> tuple:
    """(edges, unknown): observed child_job and derived table edges, sorted; child jobs not in the export."""
    names = {j["job"] for j in jobs}
    writers = {}
    for j in jobs:
        for t in j["tables_written"]:
            writers.setdefault(t, set()).add(j["job"])
    edges = []
    for j in jobs:
        for child in j["child_jobs"]:
            # the parent runs the child as a task, so the parent depends on the child being migrated
            edges.append({"job": j["job"], "on": child, "kind": "child_job", "via": "tRunJob",
                          "provenance": "observed", "confirmed_by": None})
        for t in j["tables_read"]:
            for w in sorted(writers.get(t, set()) - {j["job"]}):
                edges.append({"job": j["job"], "on": w, "kind": "table", "via": t,
                              "provenance": "derived", "confirmed_by": None})
    unknown = sorted({e["on"] for e in edges} - names)
    return sorted(edges, key=lambda e: (e["job"], e["on"], e["kind"], e["via"])), unknown


def _key(e):
    return (e["job"], e["on"], e["kind"], str(e.get("via")))


def merge(jobs, edges, old_inventory, old_dependencies):
    """Keep complexity for unchanged files, and inferred edges and confirmations from earlier runs."""
    old_jobs = {j["job"]: j for j in (old_inventory or {}).get("jobs") or []}
    for j in jobs:
        old = old_jobs.get(j["job"])
        if old and old.get("sha256") == j["sha256"]:
            j["complexity"] = old.get("complexity")
    old_edges = {_key(e): e for e in (old_dependencies or {}).get("edges") or []}
    for e in edges:
        if _key(e) in old_edges:
            e["confirmed_by"] = old_edges[_key(e)].get("confirmed_by")
    kept = [e for k, e in sorted(old_edges.items()) if e.get("provenance") == "inferred" and k not in {_key(x) for x in edges}]
    return jobs, sorted(edges + kept, key=_key)


def _load(path: Path):
    return yaml.safe_load(path.read_text()) if path.is_file() else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Inventory a Talend export into inventory.yml and dependencies.yml.")
    ap.add_argument("--export-dir", required=True, help="unzipped Talend export (with .item and .properties files)")
    ap.add_argument("--out-dir", default="migration/discovery", help="where inventory.yml and dependencies.yml are written")
    ap.add_argument("--location", help="location recorded in inventory.yml (default: --export-dir)")
    ap.add_argument("--dry-run", action="store_true", help="print a summary, write nothing")
    args = ap.parse_args(argv)
    export_dir, out_dir = Path(args.export_dir), Path(args.out_dir)
    if not export_dir.is_dir():
        ap.error(f"--export-dir {export_dir} is not a directory")
    jobs, warnings = scan(export_dir)
    edges, unknown = derive_edges(jobs)
    warnings += [f"child job not in the export (export with 'Include All Dependencies'?): {u}" for u in unknown]
    jobs, edges = merge(jobs, edges, _load(out_dir / "inventory.yml"), _load(out_dir / "dependencies.yml"))
    inventory = {"source": {"location": args.location or str(export_dir), "files": len(list(export_dir.rglob("*.item")))}, "jobs": jobs}
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    print(f"{len(jobs)} jobs, {len(edges)} dependencies ({sum(e['provenance'] == 'observed' for e in edges)} observed, "
          f"{sum(e['provenance'] == 'derived' for e in edges)} derived, {sum(e['provenance'] == 'inferred' for e in edges)} inferred)")
    if args.dry_run:
        return 0
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "inventory.yml").write_text(yaml.safe_dump(inventory, sort_keys=False, width=120))
    (out_dir / "dependencies.yml").write_text(yaml.safe_dump({"edges": edges}, sort_keys=False, width=120))
    return 0


if __name__ == "__main__":
    sys.exit(main())
