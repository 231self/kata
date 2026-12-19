## ADDED Requirements

### Requirement: Feature runs start, reach approval, and complete handoff through Rust HTTP routes
Kata's Laravel Rust application SHALL create and advance durable feature runs through `POST /api/features` and SHALL record approval and handoff decisions through `POST /api/runs/{run_id}/approvals/{approval_id}`.

#### Scenario: Starting a feature validates inputs and persists a run
- **WHEN** a client sends `POST /api/features` with a registered project, valid runner and selected feature flow, current expected base revision, and a valid spec or OpenSpec selection
- **THEN** the application returns 202 `{id}` and persists the run with its graph, baseline, inputs, lineage, and initial events
- **AND** unknown projects, unavailable runners, changed flows, stale base revisions, invalid OpenSpec digests, unsupported execution modes, and invalid node models return 404, 409, or 422 without creating a run

#### Scenario: The run advances through the workflow engine to a gate
- **WHEN** the run uses the test-only deterministic runner/check fixture and the application advances it
- **THEN** persisted steps, events, artifacts, checks, and independent review results follow the existing intake, planning, implementation, checks, review, repair, and outcome rules
- **AND** after successful checks and reviews the run is `waiting_approval` with an explicit pending approval and outcome evidence

#### Scenario: Approval and handoff are recorded transactionally
- **WHEN** a client posts `{approved, actor, reason, handoff}` to the approval route for a pending outcome approval
- **THEN** the decision and valid handoff are persisted and the run reaches the corresponding completed or declined state
- **AND** stale baseline or project policy, invalid handoff, unknown run or approval, and already-decided approvals return 404 or 409 without overwriting state
- **AND** accepted `apply` and `commit` handoffs update only mapped OpenSpec task checkboxes and record outcome, spec progress, and handoff evidence readable through the existing endpoints

#### Scenario: Lifecycle tests use real HTTP and disposable state
- **WHEN** integration tests start the Laravel Rust application with disposable SQLite and the deterministic fixture
- **THEN** they complete a feature run from `POST /api/features` through approval and handoff, verify persisted status, history, evidence, outcome, and spec progress, and cover conflicts and not-found cases without source-text tests or mocked HTTP routes
