"""Helpers shared by the tests: bundle paths, project rules, notebook and YAML readers."""
import ast
import csv
import datetime
import json
import os
import re
import subprocess
import warnings
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
NOTEBOOKS = ROOT / "notebooks"
JOBS = ROOT / "resources" / "jobs"
# Agent skills, where Claude harnesses (Claude Code, Omnigent Claude sessions) discover them; Genie Code adds this folder.
SKILLS = ROOT / ".claude" / "skills"
CONVENTIONS = SKILLS / "talend-wave-migration" / "references" / "conventions.md"
MIGRATION = ROOT / "migration"  # one migration/wave_NN/ folder per wave
DISCOVERY = MIGRATION / "discovery"  # estate inventory, dependencies and the wave plan (talend-migration-discovery skill)
# Wave folder layout (conventions.md, Wave folder); paths relative to migration/wave_NN/.
SPEC = "spec.md"                              # design: scope, grouping, flow, parameters, Snowflake objects
DECISIONS = "decisions/decisions.md"          # the decision log, incl. the gate sign-off
OPEN_QUESTIONS = "decisions/open_questions.md"  # wave-level questions still to answer; None from the gate on
DECISION_FILES = {"decisions.md", "open_questions.md"}
PROMPT = "prompt.md"                          # the wave's own conversion instructions (read by the migration skill)
JOBS_CSV = "progress/jobs.csv"                # which Talend jobs are in the wave, owner and status
CHECKPOINT = "progress/checkpoint.yml"        # hand-over state between sessions
COMPONENTS = "progress/components.yml"        # status of every Talend component
VALIDATION_YML = "validation/validation.yml"  # reconciliation rules
VALIDATION_RESULTS = "validation/results.md"  # recorded results
VALIDATION_REPORTS = "validation/reports"     # generated reports (optional)
LEARNINGS = "learnings/learnings.md"          # what this wave taught us
WAVE_SUBDIRS = ("decisions", "inputs", "progress", "validation", "scripts", "learnings")
# Checkpoint steps in order (conventions.md, Phases): Phase 1 (interactive), the gate, Phase 2 (autonomous).
STEPS = ["setup", "analyze", "spec", "ready", "convert", "job_yamls", "tests", "validate", "pr_review", "done"]
PREPARATION_STEPS = {"setup", "analyze", "spec"}
SIGN_OFF = "Ready for autonomous conversion"  # the Decisions row a person adds at the gate


def phase(step) -> str:
    """'preparation' (Phase 1, interactive) or 'conversion' (gate and Phase 2, autonomous) for a checkpoint step."""
    return "preparation" if step in PREPARATION_STEPS else "conversion"


PROGRESS_FILES = {"jobs.csv", "checkpoint.yml", "components.yml"}
JOBS_CSV_FIELDS = ["talend_job", "job_key", "owner", "status", "notes"]

WAVE_RX = re.compile(r"^wave_\d{2}$")
SNAKE_RX = re.compile(r"^[a-z][a-z0-9_]*$")
# Common job parameters and their required default (None = the job key).
COMMON_PARAMS = {
    "job_name": None,
    "src_path": "${workspace.file_path}/src",
    "catalog": "${var.catalog}",
    "schema": "${var.schema}",
    "snowflake_secret_scope": "${var.snowflake_secret_scope}",
    "snowflake_schema": "${var.snowflake_schema}",
}
WIDGET_RX = re.compile(r"dbutils\.widgets\.(?:text|dropdown|combobox|multiselect)\(\s*[\"']([^\"']+)[\"']")
VAR_RX = re.compile(r"\$\{var\.([A-Za-z0-9_]+)\}")
SECRET_RX = re.compile(r"(?i)\b(password|passwd|pwd|secret|token|private_key)\b\s*[:=]\s*[\"'][^\"'{$<]{3,}[\"']")
SOURCE_HEADER = "# Databricks notebook source"
NON_PYTHON_MAGICS = {"%sql", "%scala", "%r", "%sh", "%fs", "%run", "%md"}


def rel(path) -> str:
    """Path relative to the bundle root, used as pytest ids."""
    return str(Path(path).relative_to(ROOT))


def warn(msg: str) -> None:
    """Non-blocking finding: shown in the pytest warnings summary, does not fail the test."""
    warnings.warn(msg, UserWarning, stacklevel=2)


def load_yaml(path):
    with open(path) as fh:
        return yaml.safe_load(fh) or {}


# ---------- waves and notebooks ----------

def wave_dirs() -> list:
    """migration/wave_NN/ folders."""
    if not MIGRATION.is_dir():
        return []
    return sorted(p for p in MIGRATION.iterdir() if p.is_dir() and WAVE_RX.match(p.name))


def inventory_rows() -> list:
    """All rows of every migration/wave_NN/progress/jobs.csv, each with `wave` and `source` (file:line) added."""
    rows = []
    for folder in wave_dirs():
        path = folder / JOBS_CSV
        if path.is_file():
            with open(path, newline="") as fh:
                for i, r in enumerate(csv.DictReader(fh), 2):
                    rows.append({**r, "wave": folder.name, "source": f"{rel(path)}:{i}"})
    return rows


def wave_ids() -> list:
    """Wave ids that have a notebook folder, a migration folder or a job file."""
    ids = set()
    for base in (NOTEBOOKS, MIGRATION):
        if base.is_dir():
            ids |= {p.name for p in base.iterdir() if p.is_dir() and WAVE_RX.match(p.name)}
    ids |= {job_wave(f) for f in job_files() if job_wave(f)}
    return sorted(ids)


def is_notebook(path: Path) -> bool:
    if path.suffix == ".ipynb":
        return True
    if path.suffix == ".py":
        with open(path) as fh:
            return fh.readline().strip() == SOURCE_HEADER
    return False


def notebooks_in(folder: Path) -> list:
    return sorted(p for p in folder.rglob("*") if p.is_file() and is_notebook(p)) if folder.is_dir() else []


def wave_notebooks(wave: str) -> list:
    return notebooks_in(NOTEBOOKS / wave)


def all_wave_notebooks() -> list:
    return [nb for pid in wave_ids() for nb in wave_notebooks(pid)]


def wave_modules(wave: str) -> list:
    """Plain Python helper modules (not notebooks) kept next to a wave's notebooks."""
    folder = NOTEBOOKS / wave
    return sorted(p for p in folder.rglob("*.py") if not is_notebook(p)) if folder.is_dir() else []


def _cell(cell_type: str, src: str, title: str, default_lang: str) -> dict:
    stripped = src.lstrip()
    if cell_type == "code" and stripped.startswith("%md"):
        cell_type, src = "markdown", stripped[3:].lstrip("\n")
        stripped = src.lstrip()
    first = stripped.split(None, 1)[0].lower() if stripped else ""
    python = cell_type == "code" and default_lang == "python" and first not in NON_PYTHON_MAGICS
    return {"type": cell_type, "src": src, "title": title or "", "python": python}


def read_notebook(path) -> list:
    """Cells of a notebook (.ipynb, or .py in Databricks source format) as dicts:
    type ('code' | 'markdown'), src, title, python (True for Python code cells)."""
    path = Path(path)
    if path.suffix == ".ipynb":
        nb = json.loads(path.read_text())
        nb_meta = (nb.get("metadata") or {}).get("application/vnd.databricks.v1+notebook") or {}
        lang = nb_meta.get("language", "python")
        cells = []
        for c in nb.get("cells", []):
            src = "".join(c.get("source", [])) if isinstance(c.get("source"), list) else c.get("source", "")
            meta = (c.get("metadata") or {}).get("application/vnd.databricks.v1+cell") or {}
            cells.append(_cell(c.get("cell_type", "code"), src, meta.get("title", ""), lang))
        return cells
    text = path.read_text()
    body = text.split("\n", 1)[1] if text.startswith(SOURCE_HEADER) else text
    cells = []
    for chunk in re.split(r"\n# COMMAND ----------\n", body):
        lines = chunk.strip("\n").splitlines()
        title = ""
        if lines and lines[0].startswith("# DBTITLE"):
            title = lines[0].split(",", 1)[-1].strip()
            lines = lines[1:]
        if lines and all(l.startswith("# MAGIC") for l in lines if l.strip()):
            lines = [l[8:] if l.startswith("# MAGIC ") else l[7:] for l in lines]
        cells.append(_cell("code", "\n".join(lines), title, "python"))
    return cells


def python_code(cell: dict) -> str:
    """Python source of a cell with magic (%) and shell (!) lines blanked, ready for ast.parse."""
    return "\n".join("" if l.lstrip().startswith(("%", "!")) else l for l in cell["src"].splitlines())


def notebook_python(path) -> str:
    return "\n".join(python_code(c) for c in read_notebook(path) if c["python"])


def notebook_widgets(path) -> set:
    return set(WIDGET_RX.findall(notebook_python(path)))


def operators_exports() -> set:
    """Names in src/operators/__init__.py __all__."""
    tree = ast.parse((SRC / "operators" / "__init__.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "__all__" for t in node.targets):
            return set(ast.literal_eval(node.value))
    return set()


# ---------- jobs ----------

def job_files() -> list:
    return sorted(JOBS.glob("*.yml")) if JOBS.is_dir() else []


def job_stem(path: Path) -> str:
    name = path.name
    return name[: -len(".job.yml")] if name.endswith(".job.yml") else path.stem


def job_wave(path: Path):
    m = re.match(r"^(wave_\d{2})_", path.name)
    return m.group(1) if m else None


def jobs_in(path: Path) -> dict:
    return ((load_yaml(path).get("resources") or {}).get("jobs")) or {}


def all_job_keys() -> set:
    return {k for f in job_files() for k in jobs_in(f)}


def resolve_notebook(job_file: Path, notebook_path: str):
    """Resolve a notebook_task.notebook_path (relative to the YAML file) to an existing file, else None."""
    p = (job_file.parent / notebook_path).resolve()
    candidates = [p] if p.suffix else [p.with_suffix(".ipynb"), p.with_suffix(".py")]
    return next((c for c in candidates if c.is_file()), None)


# ---------- git (branch rules: conventions.md, Git and environments) ----------

MAIN = "origin/main"
# Toolkit a wave branch may change for its wave (conventions.md, Branch-local toolkit). conventions.md holds the
# acceptance criteria, so it is not toolkit: it changes only on a shared branch with separate approval.
TOOLKIT_GLOBS = [".claude/skills/*/SKILL.md", ".claude/skills/*/references/*", ".claude/skills/*/scripts/*",
                 "tests/unit/scripts/*"]
NOT_TOOLKIT = {".claude/skills/talend-wave-migration/references/conventions.md"}


def is_toolkit(path: str) -> bool:
    import fnmatch
    return path not in NOT_TOOLKIT and any(fnmatch.fnmatch(path, g) for g in TOOLKIT_GLOBS)


_STAMP = r"(?P<stamp>\d{8}-\d{4})"  # branch creation time, UTC; several sessions may continue one branch
MIGRATE_RX = re.compile(rf"^migrate/(?P<wave>wave_\d{{2}})/{_STAMP}$")
SHARED_RX = re.compile(rf"^shared/(?P<topic>[a-z0-9][a-z0-9-]{{0,39}})/{_STAMP}$")


def parse_branch(name: str):
    """Regex match for a valid migrate/ or shared/ branch name with a real UTC timestamp, else None."""
    m = MIGRATE_RX.match(name or "") or SHARED_RX.match(name or "")
    if not m:
        return None
    try:
        datetime.datetime.strptime(m.group("stamp"), "%Y%m%d-%H%M")
    except ValueError:
        return None
    return m


def git(*args):
    """stdout of a git command in the bundle root, or None if git is unavailable or the command fails."""
    try:
        r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def current_branch():
    """Current branch, or None outside a git checkout. In GitHub Actions HEAD is detached, so fall back
    to the PR head branch (GITHUB_HEAD_REF) or the pushed branch (GITHUB_REF_NAME)."""
    branch = git("rev-parse", "--abbrev-ref", "HEAD")
    if branch == "HEAD":
        branch = os.environ.get("GITHUB_HEAD_REF") or os.environ.get("GITHUB_REF_NAME") or "HEAD"
    return branch


def shared_base(branch: str) -> str:
    """What a branch's own changes are measured against: the unmerged shared/... branch (local or origin)
    merged into it - the closest one that is an ancestor of HEAD and ahead of main - else origin/main.
    PRs are not stacked (all target main); this only keeps merged-in shared commits out of ownership checks."""
    refs = git("for-each-ref", "--format=%(refname:short)", "refs/heads/shared", "refs/remotes/origin/shared") or ""
    best, best_ahead = MAIN, 0
    for ref in refs.splitlines():
        name = ref.removeprefix("origin/")
        if not ref or name == branch or git("merge-base", "--is-ancestor", ref, "HEAD") is None:
            continue
        ahead = int(git("rev-list", "--count", f"{MAIN}..{ref}") or 0)
        if ahead > best_ahead:
            best, best_ahead = ref, ahead
    return best
