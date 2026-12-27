# Deliver a feature from the browser

1. [Configure the service](../laravel-rust/CUTOVER.md#switch-and-rollback) and sign in. Select a registered project or register an existing checkout under an approved root. Browser registrations cannot publish pull requests.
2. Review the project contract. Commit `.kata/project.json` to the configured base before launching. The host defines baseline checks and the offline image. The contract defines stack guidance, file limits, stop rules and protected checks for the proposed changes.
3. Choose an OpenSpec change and one requirement. Repository changes can contain 250 requirements. Pasted Markdown supports 12. Review the selected text, base revision, flow and models.
4. Start the run. Pi defaults to file access only. Enable Docker commands only when the project has a prepared image. Plan, implementation, and repair run in one continuing agent session, with a fresh fallback session if resuming fails. Reviews run in separate fresh sessions and receive the spec, candidate diff, and check results. Follow the graph and activity log. Use Outcome for evidence and file changes, and Chain for related runs.
5. If a runner was interrupted, inspect its work before explicitly retrying the saved step. A review disagreement requires a decision and fresh verification. A specification change requires a new run. Split planning is available only in a saved custom flow that adds the optional `split_plan` node.
6. Check the exact revision, all configured checks and both reviews. Approve the intended handoff separately. If a handoff was interrupted, inspect the destination before starting a fresh run.

For local `jj:@-` apply or commit, start with a clean, undescribed working copy without bookmarks. After handoff, verify the changed files and mapped OpenSpec tasks.
