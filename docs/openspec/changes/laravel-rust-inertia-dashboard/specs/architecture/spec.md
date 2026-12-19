## ADDED Requirements

### Requirement: Inertia feature intake starts a run through the Rust API
Kata SHALL render intake in Inertia React, with project, workspace, runner/model, and OpenSpec selection.

#### Scenario: Operator completes a feature flow in the browser
- **WHEN** Playwright selects a project and OpenSpec requirement and submits intake
- **THEN** the real same-origin Rust API persists the run and the browser opens it

### Requirement: The run graph and inspector display real execution evidence
Kata SHALL show graph state, inspector evidence, and live runner output for the selected run.

#### Scenario: Execution updates are visible
- **WHEN** Playwright watches a run backed by a deterministic runner fixture
- **THEN** the graph shows its changing state and the inspector shows evidence and live output from the real Rust routes

### Requirement: Operators can decide an approval and receive a handoff in the browser
Kata SHALL provide approval, decline, handoff selection, and verified downloads for the selected run.

#### Scenario: The selected approval controls the handoff
- **WHEN** Playwright opens a pending approval and chooses a valid handoff
- **THEN** the Rust API records it for that run and the browser shows its result; for patch handoff it can download the verified patch

### Requirement: Run history and outcome remain complete
Kata SHALL provide run history, lineage, outcome, file diffs, spec progress, and finished-run deletion.

#### Scenario: History and outcome views remain complete
- **WHEN** Playwright opens a finished run through history, inspects lineage, outcome, diffs, and spec progress, and deletes it
- **THEN** the Rust Inertia UI provides the same information and controls without standalone frontend server routes

### Requirement: Flow editing and recovery surface saved results and errors
Kata SHALL provide flow editing and recovery controls with actionable error messages that preserve the selected run.

#### Scenario: Recovery and flow changes use real routes
- **WHEN** Playwright saves a flow, starts a recovery, or submits a request that the Rust API rejects
- **THEN** the page shows saved flow or linked-run state for success and a visible error without losing the selected run on failure

### Requirement: Offline browser verification proves the full dashboard workflow
Kata SHALL require its configured offline browser check to exercise the dashboard through the compiled Rust application.

#### Scenario: Dashboard verification runs offline
- **WHEN** Kata runs the configured dashboard checks with networking disabled
- **THEN** the frontend builds from the dependencies declared in `laravel-rust/package.json` and locked in `laravel-rust/package-lock.json`, using dependencies already installed in the check image

#### Scenario: Browser checks exercise the real Rust workflow
- **WHEN** the configured browser check runs against a fresh candidate
- **THEN** it starts the compiled Laravel Rust application with a disposable SQLite database and uses the browser to select a project and OpenSpec requirement, start a feature run, observe its status and evidence, load history and lineage, record an approval with a handoff, inspect outcome and spec progress, and delete a finished run
- **AND** all application requests use the real same-origin Rust HTTP routes; only the runner, checks, and git handoff effects may use a deterministic fixture
- **AND** browser tests do not intercept API requests, mock API responses, or substitute source-text assertions for browser coverage
- **AND** the configured check fails when the browser suite is absent, skipped, or cannot complete the workflow

