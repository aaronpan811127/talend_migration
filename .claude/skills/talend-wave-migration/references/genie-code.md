# Running the wave migration in Genie Code

What differs from a coding-agent session. Everything else follows the skill and [conventions.md](conventions.md).

## Working copy and Git

* `<root>` is the user's own Git folder clone, not the reference checkout ([Working copy](conventions.md#working-copy)).
* Load the `git` skill and use `runGit` (`status`, `list_branches`, `checkout`, `pull`, `diff`, `commit_and_push`). Show the `diff` before committing, and pass `files` to `commit_and_push` so each commit holds only that branch's files.
* Phase 1: ask the user before creating a branch, committing or pushing. Phase 2: commit and push as the conventions say, without asking, and list what you committed in your summary.

## GitHub

Genie Code can't reach GitHub:

* During the resume, ask the user to paste the PR comments.
* Instead of `gh pr create`, give the user the compare links from [PRs](conventions.md#prs), with a PR body filled in from `.github/pull_request_template.md`.

## Checkpoint

Your `sessions` entry has `harness: genie-code`, `omnigent_session_id: null`, `claude_session_id: null` and `by: <user's email>`; there is no conversation to resume, so the next session starts from the checkpoint.

## Tools

* Notebooks: read them with `readAssetById`; load the `notebook-authoring` skill, then edit them with `editAsset`.
* Tests: run the `<root>/tests/run_tests` notebook with `scope` = `tests/static`, then `tests/waves/<wave>`. Or with `executeCode` language `python`: `sys.dont_write_bytecode = True` (`/Workspace` rejects `__pycache__` writes), `os.chdir("<root>")`, then `pytest.main(["tests/static", "tests/waves/<wave>", "-q", "-p", "no:cacheprovider"])`.
* Bundle: `bundle validate --strict --target dev` with `runDatabricksCli` and `workingDirectory=<root>`.
