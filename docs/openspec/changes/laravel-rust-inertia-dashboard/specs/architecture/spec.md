## ADDED Requirements

### Requirement: React dashboard parity through Inertia
Kata SHALL provide the existing dashboard workflows as React pages rendered by Inertia from the Laravel Rust application, including feature intake, OpenSpec selection, graph execution, inspector tabs, recovery, flow editing, run history, approvals/handoffs, outcome, spec progress, and live output.

#### Scenario: Operator completes a feature flow in the browser
- **WHEN** an operator selects a project and OpenSpec requirements, starts a run, watches the graph, inspects evidence, and approves a handoff
- **THEN** the Inertia dashboard supports every action and displays current status/evidence from the Rust API on the same origin

#### Scenario: History and outcome views remain complete
- **WHEN** an operator checks run history, lineage/chain, outcome requirements, changed file diffs, spec progress, or deletes finished runs
- **THEN** the Rust Inertia UI provides the same information and controls without standalone frontend server routes

#### Scenario: Dashboard verification runs offline
- **WHEN** Kata runs the configured dashboard checks with networking disabled
- **THEN** the frontend builds from the dependencies declared in `laravel-rust/package.json` and locked in `laravel-rust/package-lock.json`, using dependencies already installed in the check image

#### Scenario: Browser checks exercise the real Rust workflow
- **WHEN** the configured browser check runs against a fresh candidate
- **THEN** it starts the compiled Laravel Rust application with a disposable SQLite database and uses the browser to select a project and OpenSpec requirement, start a feature run, observe its status and evidence, load history and lineage, record an approval with a handoff, inspect outcome and spec progress, and delete a finished run
- **AND** all application requests use the real same-origin Rust HTTP routes; only the runner, checks, and git handoff effects may use a deterministic fixture
- **AND** browser tests do not intercept API requests, mock API responses, or substitute source-text assertions for browser coverage
- **AND** the configured check fails when the browser suite is absent, skipped, or cannot complete the workflow

#### Scenario: Unsupported browser state is reported
- **WHEN** a workflow action fails or a resource returns an error in the dashboard browser flow
- **THEN** the page shows the error without losing the selected run or reporting a successful action
