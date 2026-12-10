# Starting and watching wave sessions in Omnigent

Omnigent's in-session tools, checked against [Programmatic Usage](https://omnigent.ai/docs/programmatic) and their definitions in the open-source code (`omnigent/tools/builtins/spawn.py` and `timer.py` in `omnigent-ai/omnigent`, `main`, 2026-12-10).

## What the orchestrator session needs

* **Private, or shared read-only.** Omnigent refuses independent placements from a session shared with Edit access - share the orchestrator with Read only.
* **Orchestration enabled, and a sandbox provider configured** on the Omnigent server - both are required for `placement: managed`.
* **The wave agent's `agent_id`,** from `sys_agent_list` - independent placements accept `agent_id` only, not `config_path`.

## Start a wave session

`sys_session_create` with:

| Argument | Value |
| --- | --- |
| `placement` | `managed` - a new sandbox from the server's default provider (`sandbox_provider` / `sandbox_profile_id` only if the server needs them). The other values are `child` (default: a sub-agent on your runner), `same_host` and `host` |
| `agent_id` | the coding agent the wave sessions run on |
| `title` | `migrate wave_NN` |
| `message` | `Clone https://github.com/aaronpan811127/talend_migration, then migrate wave_NN.` |
| `permission_mode` | optional; modes that skip approval (`bypassPermissions`, `full-access`) are refused |

It returns the new session's `conversation_id` (its link is `<server-url>/c/<conversation_id>`). The session is independent: it doesn't send its replies back to you, so follow it through its status and the wave's checkpoint, and use `sys_session_message` - not `sys_session_send`, which only reaches children - if a person asks you to pass something on.

## Live sessions

`sys_session_list` with `created_by_this_session: true` lists the sessions you started, each with `status`, runner connectivity, `created_at` and `last_activity_at` (Unix seconds); `sys_session_get_info` gives one session's status, last activity and outstanding approval prompts (`include_usage: true` adds cost and tokens). A wave is running while its `migrate wave_NN` session's status says it is still working - pass those waves to `wave_status.py --running`. A session waiting on an approval prompt is stuck until a person answers it: report it.

## Waiting between cycles

`sys_timer_set` with the cycle interval and `repeat: true`; each firing arrives as a `[System: timer ... fired]` message, which starts the next cycle. In a top-level session a timer of 2 minutes or more is kept on the server, so it survives the runner going idle. Cancel it with `sys_timer_cancel` when every wave is done.

## The Sandbox needs

* Push access to the GitHub repo and `gh` for the PRs, and Databricks auth for `bundle validate` (and deploys when the wave's `may_deploy` is `true`). Credentials come from the Sandbox or session setup - never from the repo or the prompt.
* Nothing else: the wave session clones, resumes and hands over by itself.

## Verify on first use

The tool definitions above are checked; their behaviour on our Omnigent server isn't yet. With the first wave, check and correct this file (on a shared branch):

* The `status` values `sys_session_list` / `sys_session_get_info` return for a working, waiting and finished session - the code passes them through from the server and the docs don't list them.
* That orchestration and a sandbox provider are enabled, and which `agent_id` to use.
* That a managed session can clone, push and open a PR with the credentials it gets.
