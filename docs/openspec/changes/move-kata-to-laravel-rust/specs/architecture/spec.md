## ADDED Requirements

### Requirement: Single Laravel Rust full-stack runtime
Kata SHALL run as one Laravel Rust application that serves the dashboard and HTTP API, hosts Inertia React pages, and runs durable workflows, queues, scheduled tasks, and live events.

#### Scenario: One application serves dashboard and API
- **WHEN** an operator starts Kata
- **THEN** one Rust application serves the dashboard, static assets, API routes, and live updates on the same origin

#### Scenario: Background work runs in Rust
- **WHEN** a feature or Bugfix workflow is started
- **THEN** durable workflow and queue execution is handled by the Rust application without the Python backend

### Requirement: Delivery workflow and run-state parity
The Rust application SHALL preserve Kata workflow behavior: feature, Bugfix, and demo graphs; OpenSpec intake; planning, implementation, isolated checks, independent reviews, repair budgets, God mode recovery, approvals, handoffs, outcomes, spec progress, history, deletion, artifacts, events, and live runner output.

#### Scenario: Feature run persists and resumes
- **WHEN** a feature run reaches a gate, failure, stop, or approval wait
- **THEN** its run state, events, artifacts, and recovery evidence persist and can be inspected or continued according to the existing rules

#### Scenario: Approval handoff remains controlled
- **WHEN** an operator approves an outcome with patch, apply, commit, or draft pull request handoff
- **THEN** the verified candidate is handed off with the same safety checks and spec-progress recording as before

### Requirement: Repository, runner, and check-isolation parity
Kata SHALL preserve project registration, Git/jj workspace discovery, sealed candidates, runner selection and process isolation, model configuration, Docker isolated checks, patch application, jj commit handoff, and draft pull request publication in the Rust implementation.

#### Scenario: Candidates are sealed and checked offline
- **WHEN** implementation or repair produces a candidate
- **THEN** it is committed in the private repository and project checks run in isolated Docker containers with no network access

#### Scenario: Workspace boundaries are enforced
- **WHEN** a runner edits files or a handoff applies a patch
- **THEN** allowed paths, workspace roots, repository state, and host configuration boundaries are enforced by the Rust application

### Requirement: React dashboard parity through Inertia
The Rust application SHALL render the existing Kata dashboard flows with React and Inertia, including feature intake, OpenSpec selection, graph visualization, execution inspector tabs, recovery actions, flow editor, run history, outcome view, and spec-progress display.

#### Scenario: Operator completes a run through the browser
- **WHEN** an operator submits a feature, watches execution, reviews evidence, and approves a handoff
- **THEN** all required actions and status updates work through Inertia pages served by the Rust application

### Requirement: Data migration and old runtime removal
Kata SHALL migrate existing runs, flows, workspaces, events, artifacts metadata, approvals, feedback, and lineage to the Rust application schema, and SHALL remove the Python backend and standalone frontend runtime in the same cutover.

#### Scenario: Migrated data is usable
- **WHEN** the migration command runs against an existing Kata database and work root
- **THEN** run history, approvals, artifacts, and lineage remain readable and a backup is recorded before mutation

#### Scenario: Old runtime is gone
- **WHEN** the Rust replacement is built and started
- **THEN** no Python API process, Python workflow runtime, or standalone Vite server is required to use Kata

### Requirement: Host configuration and security parity
The Rust application SHALL preserve host-level configuration and security behavior: environment-based project and workspace configuration, localhost defaults, allowed-host checks, filtered runner environments, redacted diagnostics, safe artifact paths, and no secret exposure in the browser or logs.

#### Scenario: Host policy is enforced
- **WHEN** a browser request or runner execution crosses a configured host, workspace, path, or secret boundary
- **THEN** the Rust application rejects or redacts it according to the existing Kata security rules
