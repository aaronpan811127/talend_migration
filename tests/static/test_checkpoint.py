"""Static checks on migration/<wave>/progress/checkpoint.yml - the wave's progress, shared by every session
that works on its branch. Rules: .claude/skills/talend-wave-migration/references/conventions.md#checkpoint
"""
import datetime
import re

import pytest

from project import CHECKPOINT, COMPONENTS, MAIN, STEPS, current_branch, git, is_toolkit, inventory_rows, load_yaml, parse_branch, wave_dirs, shared_base, warn

REQUIRED = {"wave", "branch", "depends_on", "prs", "step", "updated", "done", "next", "sessions", "attempts", "max_attempts",
            "toolkit", "may_deploy"}
# The effective toolkit (conventions, Branch-local toolkit): main's version adopted + branch-local changes.
TOOLKIT_FIELDS = {"base", "adopted_at", "changes"}
TOOLKIT_CHANGE_FIELDS = {"path", "commit", "by", "at", "why", "revalidated"}
FIELDS = REQUIRED | {"blocked_on", "notes"}
RETRY_LIMIT_PREFIX = "retry limit reached"
# Usage an agent session reports (conventions, Cost and performance); numbers may be null if the harness doesn't say.
USAGE_COUNTS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "cost_usd")
USAGE_FIELDS = {"started", "duration_min", *USAGE_COUNTS}
# Session ids are kept so a later session can be resumed (claude --resume) or forked (omnigent run --fork).
SESSION_IDS = ("omnigent_session_id", "claude_session_id")
SESSION_REQUIRED = {*SESSION_IDS, "harness", "by", "at", "summary"}
SESSION_FIELDS = SESSION_REQUIRED | {"host", "url", "usage", "instructions"}
# The instruction commit a session ran on (conventions, Instruction changes): an abbreviated or full git sha.
SHA_RX = re.compile(r"^[0-9a-f]{7,40}$")
NO_ID_HARNESSES = {"genie-code", "manual"}  # sessions with nothing to resume
TIME_FMT = "%Y-%m-%dT%H:%MZ"
PR_RX = re.compile(r"^(#?\d+|https://github\.com/[^/\s]+/[^/\s]+/pull/\d+)$")


def _instructions_problems(i, s, folder) -> list:
    """An agent session records the instruction commit it ran on; an unknown commit only warns (unpushed branch)."""
    sha = s.get("instructions")
    if sha is None:
        return [f"entry {i}: agent sessions record instructions - the instruction commit they ran on "
                f"(git log -1 --format=%h -- .claude/skills AGENTS.md CLAUDE.md; conventions, Instruction changes)"]
    if not SHA_RX.match(str(sha)):
        return [f"entry {i}: instructions must be a git commit sha (7-40 hex characters), got {sha!r}"]
    if git("rev-parse", "--verify", "--quiet", f"{sha}^{{commit}}") is None:
        warn(f"{folder.name} sessions entry {i}: instructions commit {sha} is not in this clone (fetch, or an unpushed branch?)")
    return []


def _usage_problems(i, s, folder) -> list:
    """An agent session's usage: started/duration always, tokens and cost as numbers or null (null warns)."""
    usage = s.get("usage")
    if not isinstance(usage, dict):
        return [f"entry {i}: agent sessions report usage {sorted(USAGE_FIELDS)} (conventions, Cost and performance)"]
    problems = []
    if set(usage) != USAGE_FIELDS:
        problems.append(f"entry {i}: usage needs exactly {sorted(USAGE_FIELDS)}, got {sorted(usage)}")
    try:
        started = datetime.datetime.strptime(str(usage.get("started")), TIME_FMT)
        at = datetime.datetime.strptime(str(s.get("at")), TIME_FMT)
        if started > at:
            problems.append(f"entry {i}: usage.started is after the hand-over time at")
    except ValueError:
        problems.append(f"entry {i}: usage.started must be UTC YYYY-MM-DDTHH:MMZ, got {usage.get('started')!r}")
    dur = usage.get("duration_min")
    if isinstance(dur, bool) or not isinstance(dur, (int, float)) or dur < 0:
        problems.append(f"entry {i}: usage.duration_min must be minutes (a number >= 0), got {dur!r}")
    unknown = []
    for k in USAGE_COUNTS:
        v = usage.get(k)
        if v is None:
            unknown.append(k)
        elif isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
            problems.append(f"entry {i}: usage.{k} must be a number >= 0 or null, got {v!r}")
    if unknown:
        warn(f"{folder.name} sessions entry {i}: usage {unknown} unknown - fill them in from Omnigent if you can")
    used = [usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens")]
    if (s.get("harness") == "claude-code" and usage.get("cache_read_input_tokens") == 0
            and any(isinstance(v, (int, float)) and v > 0 for v in used)):
        warn(f"{folder.name} sessions entry {i}: no prompt-cache reads - caching is probably off "
             f"(DISABLE_PROMPT_CACHING set, or a prefix that changes every turn); conventions, Cost and performance")
    return problems


def _statuses(wave):
    return {r["status"] for r in inventory_rows() if r["wave"] == wave}


def _load(folder):
    path = folder / CHECKPOINT
    if not path.is_file():
        started = _statuses(folder.name) - {"not_started"}
        assert not started, f"checkpoint.yml is required once work has started (jobs.csv statuses: {sorted(started)})"
        pytest.skip("no checkpoint.yml yet (wave not started)")
    return load_yaml(path)


@pytest.mark.parametrize("folder", wave_dirs(), ids=lambda p: p.name)
class TestCheckpoint:
    def test_fields(self, folder):
        cp = _load(folder)
        assert not (REQUIRED - set(cp)), f"missing fields {sorted(REQUIRED - set(cp))}"
        assert not (set(cp) - FIELDS), f"unknown fields {sorted(set(cp) - FIELDS)}"
        assert cp["wave"] == folder.name, "wave must match the folder"
        assert cp["step"] in STEPS, f"step must be one of {STEPS}"
        for key in ("done", "next", "blocked_on"):
            items = cp.get(key) or []
            assert isinstance(items, list) and all(isinstance(i, str) and i.strip() for i in items), \
                f"{key} must be a list of short sentences"
        if cp["step"] != "done":
            assert cp.get("next"), "next must say what the next session does first (empty only when step is done)"

    def test_branch_and_depends_on(self, folder):
        cp = _load(folder)
        branch, dep = cp.get("branch"), cp.get("depends_on")
        if branch is not None:
            m = parse_branch(branch)
            assert m and branch.startswith(f"migrate/{folder.name}/"), \
                f"branch must be migrate/{folder.name}/<YYYYMMDD-HHMM> or null, got {branch!r}"
        assert dep is None or (str(dep).startswith("shared/") and parse_branch(dep)), \
            f"depends_on must be null or a shared/<topic>/<YYYYMMDD-HHMM> branch, got {dep!r}"
        if cp["step"] not in ("setup", "analyze", "spec") and branch is None:
            warn(f"{folder.name}: step {cp['step']} but no migration branch recorded in checkpoint.yml")

    def test_prs(self, folder):
        prs = _load(folder).get("prs") or {}
        assert isinstance(prs, dict) and set(prs) <= {"shared", "migration"}, "prs has keys shared and migration"
        for k, v in prs.items():
            assert v is None or PR_RX.match(str(v)), f"prs.{k} must be null, a PR number or a GitHub PR URL, got {v!r}"
        cp = _load(folder)
        if cp["step"] in ("pr_review", "done"):
            assert prs.get("migration"), f"step {cp['step']} needs prs.migration"
        if cp.get("depends_on") and cp["step"] in ("pr_review", "done"):
            assert prs.get("shared"), "depends on an unmerged shared branch, so prs.shared (its PR) is needed too"

    def test_updated(self, folder):
        upd = _load(folder).get("updated") or {}
        assert isinstance(upd, dict) and upd.get("by"), "updated.by (session name or person) is required"
        try:
            at = datetime.datetime.strptime(str(upd.get("at")), TIME_FMT)
        except ValueError:
            pytest.fail(f"updated.at must be UTC YYYY-MM-DDTHH:MMZ, got {upd.get('at')!r}")
        now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        assert at <= now + datetime.timedelta(minutes=10), "updated.at is in the future"

    def test_sessions(self, folder):
        """Hand-over log: complete entries with resumable session ids, oldest first, none later than `updated`."""
        cp = _load(folder)
        sessions = cp.get("sessions")
        assert isinstance(sessions, list) and sessions, "sessions must list at least the session that created the checkpoint"
        times, problems = [], []
        for i, s in enumerate(sessions, 1):
            if not isinstance(s, dict):
                problems.append(f"entry {i} must be a mapping")
                continue
            missing, unknown = SESSION_REQUIRED - set(s), set(s) - SESSION_FIELDS
            if "id" in s:
                problems.append(f"entry {i}: `id` was replaced by omnigent_session_id, claude_session_id and harness")
            elif missing or unknown:
                problems.append(f"entry {i}: missing {sorted(missing)} unknown {sorted(unknown)}")
            if any(not str(s.get(k) or "").strip() for k in ("harness", "by", "at", "summary")):
                problems.append(f"entry {i}: harness, by, at and summary must be non-empty")
            ids = {k: s.get(k) for k in SESSION_IDS}
            for k, v in ids.items():
                if v is not None and not re.fullmatch(r"\S+", str(v)):
                    problems.append(f"entry {i}: {k} must be null or a single id without spaces, got {v!r}")
            harness = str(s.get("harness") or "")
            if harness == "claude-code" and not ids["claude_session_id"]:
                problems.append(f"entry {i}: a claude-code session must record claude_session_id (needed for claude --resume)")
            if harness and harness not in NO_ID_HARNESSES and not any(ids.values()):
                problems.append(f"entry {i}: {harness} session records no session id, so it can't be resumed or forked")
            if ids["claude_session_id"] and not s.get("host"):
                warn(f"{folder.name} sessions entry {i}: claude_session_id without host - claude --resume only works there")
            if harness and harness not in NO_ID_HARNESSES:
                problems += _usage_problems(i, s, folder)
                problems += _instructions_problems(i, s, folder)
            if s.get("url") and not str(s["url"]).startswith("https://"):
                problems.append(f"entry {i}: url must be an https link to the session")
            try:
                times.append(datetime.datetime.strptime(str(s.get("at")), TIME_FMT))
            except ValueError:
                problems.append(f"entry {i}: at must be UTC YYYY-MM-DDTHH:MMZ, got {s.get('at')!r}")
        assert not problems, problems
        assert times == sorted(times), "sessions must be oldest first (append new entries at the end)"
        try:
            updated = datetime.datetime.strptime(str((cp.get("updated") or {}).get("at")), TIME_FMT)
        except ValueError:
            return  # reported by test_updated
        assert times[-1] <= updated, "the last sessions entry is later than updated.at - update both at hand-over"

    def test_retry_limit(self, folder):
        """attempts counts Phase 2 sessions without progress; at max_attempts the wave says so in blocked_on."""
        cp = _load(folder)
        attempts, limit = cp.get("attempts"), cp.get("max_attempts")
        assert isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= 10, \
            f"max_attempts must be a whole number from 1 to 10 (default 3), got {limit!r}"
        assert isinstance(attempts, int) and not isinstance(attempts, bool) and 0 <= attempts <= limit, \
            f"attempts must be a whole number from 0 to max_attempts ({limit}), got {attempts!r}"
        flagged = any(str(b).lower().startswith(RETRY_LIMIT_PREFIX) for b in cp.get("blocked_on") or [])
        if attempts == limit:
            assert flagged, f"attempts reached max_attempts ({limit}): add '{RETRY_LIMIT_PREFIX}: <why>' to blocked_on"
        elif flagged:
            warn(f"{folder.name}: blocked_on says the retry limit was reached but attempts is {attempts} of {limit}")

    def test_may_deploy(self, folder):
        """may_deploy (true/false) says whether sessions may deploy and run the wave in dev; set by a person
        (conventions, Deploying). It replaces the deploy line the wave's prompt used to carry."""
        v = _load(folder).get("may_deploy")
        assert isinstance(v, bool), f"may_deploy must be true or false (set by a person), got {v!r}"

    def test_toolkit(self, folder):
        """toolkit: base (a commit), adopted_at (UTC), changes - each a recorded toolkit file with provenance and
        the validation rerun after it."""
        tk = _load(folder).get("toolkit")
        assert isinstance(tk, dict) and set(tk) == TOOLKIT_FIELDS, \
            f"toolkit must have exactly {sorted(TOOLKIT_FIELDS)} (conventions, Branch-local toolkit), got {tk!r}"
        problems = []
        if not SHA_RX.match(str(tk.get("base"))):
            problems.append(f"toolkit.base must be the commit of main's toolkit you adopted, got {tk.get('base')!r}")
        elif git("rev-parse", "--verify", "--quiet", f"{tk['base']}^{{commit}}") is None:
            warn(f"{folder.name}: toolkit.base {tk['base']} is not in this clone (fetch?)")
        try:
            datetime.datetime.strptime(str(tk.get("adopted_at")), TIME_FMT)
        except ValueError:
            problems.append(f"toolkit.adopted_at must be UTC YYYY-MM-DDTHH:MMZ, got {tk.get('adopted_at')!r}")
        changes = tk.get("changes")
        if not isinstance(changes, list):
            problems.append("toolkit.changes must be a list (empty if none)")
            changes = []
        times = []
        for j, c in enumerate(changes, 1):
            if not isinstance(c, dict) or set(c) != TOOLKIT_CHANGE_FIELDS:
                problems.append(f"toolkit.changes[{j}] needs exactly {sorted(TOOLKIT_CHANGE_FIELDS)}")
                continue
            if not is_toolkit(str(c["path"])):
                problems.append(f"toolkit.changes[{j}]: {c['path']} is not a toolkit file - acceptance criteria and "
                                f"shared defaults change only on a shared branch")
            if not SHA_RX.match(str(c["commit"])):
                problems.append(f"toolkit.changes[{j}]: commit must be a git sha, got {c['commit']!r}")
            if not str(c["by"] or "").strip() or not str(c["why"] or "").strip():
                problems.append(f"toolkit.changes[{j}]: by and why are required (provenance)")
            rv = c["revalidated"]
            if not (isinstance(rv, list) and rv and all(isinstance(x, str) and x.strip() for x in rv)):
                problems.append(f"toolkit.changes[{j}]: revalidated must list the checks rerun after the change")
            try:
                times.append(datetime.datetime.strptime(str(c["at"]), TIME_FMT))
            except ValueError:
                problems.append(f"toolkit.changes[{j}]: at must be UTC YYYY-MM-DDTHH:MMZ, got {c['at']!r}")
        assert not problems, problems
        assert times == sorted(times), "toolkit.changes must be oldest first (append new changes at the end)"

    def test_step_matches_jobs_csv(self, folder):
        cp, statuses = _load(folder), _statuses(folder.name)
        if cp["step"] == "done":
            assert statuses == {"done"}, f"step done but jobs.csv statuses are {sorted(statuses)}"
        if statuses & {"ready_for_review", "done"}:
            assert cp["step"] in ("pr_review", "done"), \
                f"jobs.csv has {sorted(statuses & {'ready_for_review', 'done'})} but checkpoint step is {cp['step']}"

    def test_blocked_on_components(self, folder):
        cp = _load(folder)
        comps_path = folder / COMPONENTS
        open_items = set()
        if comps_path.is_file():
            open_items = {c.get("name") for c in load_yaml(comps_path).get("components") or [] if c.get("status") == "needs_input"}
        listed = set(cp.get("blocked_on") or [])
        missing = sorted(open_items - listed)
        if missing:
            warn(f"{folder.name}: needs_input components not listed in checkpoint blocked_on: {missing}")

    def test_checkpoint_belongs_to_current_branch(self, folder):
        """On a migration branch, its wave's checkpoint must name that branch and the shared branch merged into it."""
        branch = current_branch()
        m = parse_branch(branch) if branch else None
        if not (m and branch.startswith("migrate/") and m.group("wave") == folder.name):
            pytest.skip(f"not on a migrate/{folder.name}/... branch")
        cp = _load(folder)
        assert cp.get("branch") == branch, \
            f"checkpoint.yml branch is {cp.get('branch')!r} but you are on {branch} - update the checkpoint"
        base = shared_base(branch)
        expected = None if base == MAIN else base.removeprefix("origin/")
        assert cp.get("depends_on") == expected, (
            f"checkpoint.yml depends_on is {cp.get('depends_on')!r} but {branch} has "
            + (f"merged in unmerged {expected}" if expected else "no unmerged shared branch merged in (use null)")
        )
