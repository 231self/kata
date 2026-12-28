# Deliver a feature from the browser

1. [Configure the service](../laravel-rust/CUTOVER.md#switch-and-rollback) and sign in. Select a registered project or register an existing checkout under an approved root. Browser registrations cannot publish pull requests.
2. Review the project contract. Commit `.kata/project.json` to the configured base before launching. The host defines baseline checks and the offline image. The contract defines stack guidance, file limits, stop rules and protected checks for the proposed changes.
3. Choose an OpenSpec change and one requirement. Repository changes can contain 250 requirements. Pasted Markdown supports 12. Review the selected text, base revision, flow and models.
4. Start the run. Pi defaults to file access only. Enable Docker commands only when the project has a prepared image. Plan, implementation, and repair run in one continuing agent session, with a fresh fallback session if resuming fails. Reviews run in separate fresh sessions and receive the spec, candidate diff, and check results. Follow the graph and activity log. Use Outcome for evidence and file changes, and Chain for related runs.
5. If a runner was interrupted, inspect its work before explicitly retrying the saved step. A review disagreement requires a decision and fresh verification. A specification change requires a new run. Split planning is available only in a saved custom flow that adds the optional `split_plan` node.
6. Check the exact revision, all configured checks and both reviews. Approve the intended handoff separately. If a handoff was interrupted, inspect the destination before starting a fresh run.

For local `jj:@-` apply or commit, start with a clean, undescribed working copy without bookmarks. After handoff, verify the changed files and mapped OpenSpec tasks.

## Delegate an entire OpenSpec

For a new run, choose **Supervisor · entire OpenSpec** in Workflow, not the repair-only Super God Mode checkbox. Review the parsed order before confirming: this is a sequence, not parallel jobs. Each requirement must be independently deliverable on the preceding commit. Use a clean registered project on its configured local branch or `jj:@-`, with checks and a committed contract. Browser-added checkouts and network-enabled Docker execution are not eligible. Use only a trusted host with authenticated operator access.

The authenticated **POST /api/supervisors** endpoint accepts the normal feature runner, optional node models and current standard flow version, plus a complete selection and explicit grant. Example for a two-requirement preview:

```json
{
  "project": "messages",
  "runner": "pi",
  "flow_id": "feature-bootstrap",
  "flow_version": 2,
  "expected_base_sha": "<current project base>",
  "openspec": {
    "change": "message",
    "digest": "<preview digest>",
    "requirements": [1, 2]
  },
  "authorization": "verified-local-commits"
}
```

For pasted Markdown, use `change: "imported-spec"` and include the exact previewed `markdown` in `openspec`. All IDs must match the preview in order. The grant covers local commits for this plan only. No changes to the installed service, check limits, review policy, existing decisions or other runs are implied. Do not launch a second controller for the same checkout.

The response contains the parent ID. **GET /api/runs/{id}** lists each requirement, child ID, status and delivered commit under `plan`. Follow child links for logs, evidence, repair decisions and exact approval actors. The source-selection digest, active owner, base, checkout, project policy, checks, both reviewer verdicts, candidate and approval expiry are checked again before handoff. The next job is dispatched only after the child has a verified local commit. Standard explicitly mapped `[requirement:N]` task updates still apply. Unmapped tasks and external rollout work are not marked complete.

**POST /api/runs/{id}/stop** stops the plan, not prior commits. An in-flight local handoff holds the delivery lock; refresh if a stop conflicts. On a genuine blocker, inspect the child. A changed specification or new authority needs a new handoff, not an answer fabricated by the Supervisor. If a commit may have been interrupted, inspect the actual checkout first. Never replay an uncertain effect.

From `laravel-rust`, run `cargo test --locked --offline --test supervisor` after building the frontend. The Rust tests exercise the compiled server and real database workers against disposable repositories. Node runs only the test doubles for the external runner and Docker CLI. Add `-- --include-ignored` on a host with jj to exercise two sequential local jj handoffs too.
