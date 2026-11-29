<!-- Title: "wave_NN: <summary>" for a migration PR, "shared: <topic>" for a shared PR. -->

## Depends on

<!-- Every PR targets main. Migration PR that merged in an unmerged shared branch: "Depends on #<shared PR> - merge that first" (its shared commits show here until then). Otherwise "None". -->
<!-- Shared PR: "Needed by #<migration PR(s)>", if any. -->

## What changed

* Wave / topic:
* Sessions: <!-- Omnigent session names or people who worked on this branch -->
* Checkpoint: <!-- step and next from migration/wave_NN/progress/checkpoint.yml -->
* Summary:

## Open items

<!-- Every needs_input / deferred component from migration/wave_NN/progress/components.yml, with its reason. "None" if none. -->

## Toolkit changes

<!-- Migration PR: list the checkpoint's toolkit.changes (path, why, revalidated) and toolkit.base. Reviewer (platform owner): check no acceptance criteria or shared defaults changed (conventions, Branch-local toolkit), and that validation.yml changes after the gate have a person's decision. "None" if none. -->

## Checks

- [ ] `pytest tests/static tests/waves/wave_NN` passes (paste the summary line)
- [ ] `databricks bundle validate --strict --target dev --var lane=wave_NN` passes
- [ ] Dev run URLs (if deployed):
- [ ] Reconciliation results (`migration/wave_NN/validation/results.md`), if validated
- [ ] Shared PR: unit tests for changed operators; every wave owner whose files it touches has approved
- [ ] Shared PR changing skills, conventions or AGENTS.md: tried in a fresh session that didn't write the change (conventions, Instruction changes) - session id and what it showed:

## Cost and performance

<!-- Migration PR: totals over the wave's `sessions` in progress/checkpoint.yml (conventions, Cost and performance), plus dev run durations from validation/results.md. Write "unknown" where values are null. -->

| Sessions | Duration (min) | Input tokens | Cache read tokens | Cache hit % | Output tokens | Cost (USD) |
| --- | --- | --- | --- | --- | --- | --- |
| | | | | | | |

<!-- Cache hit % = cache_read_input_tokens / (input_tokens + cache_read_input_tokens + cache_creation_input_tokens), summed over the sessions. -->

* Components by `converted_by`: operator <n>, script <n>, llm <n>
* Dev run durations (vs Talend, if known):

Agents open this PR; a human reviews and merges it - shared PRs before the migration PRs that depend on them.
