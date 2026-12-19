## ADDED Requirements

### Requirement: Feature intake validates and persists a queued run
Kata SHALL create a durable queued feature run through `POST /api/features`.

#### Scenario: Starting a feature validates inputs and persists a run
- **WHEN** a client sends `POST /api/features` with a registered project, valid runner and selected feature flow, current expected base revision, and a valid spec or OpenSpec selection
- **THEN** the application returns 202 `{id}` and persists the run with its graph, baseline, inputs, lineage, and initial events
- **AND** unknown projects, unavailable runners, changed flows, stale base revisions, invalid OpenSpec digests, unsupported execution modes, and invalid node models return 404, 409, or 422 without creating a run
- **AND** real HTTP tests verify the persisted run and that rejected requests create no run

### Requirement: A queued feature run executes to pending approval
Kata SHALL advance a queued feature run through the Rust workflow engine using configured adapters and persist its step results and evidence.

#### Scenario: The run advances through the workflow engine to a gate
- **WHEN** the run uses the test-only deterministic runner/check fixture and the application advances it
- **THEN** persisted steps, events, artifacts, checks, and independent review results follow the existing intake, planning, implementation, checks, review, repair, and outcome rules
- **AND** after successful checks and reviews the run is `waiting_approval` with an explicit pending approval and outcome evidence
- **AND** an HTTP integration test asserts the checks and both independent reviews refer to the exact candidate; failed or incomplete evidence cannot open the approval

### Requirement: A pending outcome can be declined or approved for verified patch handoff
Kata SHALL record outcome decisions through `POST /api/runs/{run_id}/approvals/{approval_id}` and bind accepted patch handoff to the verified candidate.

#### Scenario: Approval and handoff are recorded transactionally
- **WHEN** a real HTTP test posts `{approved, actor, reason, handoff}` to the approval route for a pending outcome approval, selecting `patch` for approval
- **THEN** the decision and valid handoff are persisted and the run reaches the corresponding completed or declined state
- **AND** stale baseline or project policy, invalid handoff, unknown run or approval, and already-decided approvals return 404 or 409 without overwriting state
- **AND** a patch handoff does not write to the source checkout or advance OpenSpec tasks

### Requirement: Apply and commit handoffs record only mapped OpenSpec task progress
Kata SHALL use the repository handoff adapter after preflight and only record mapped OpenSpec progress after a successful approved `apply` or `commit`.

#### Scenario: Both local handoffs preserve requirement text
- **WHEN** real HTTP tests approve each handoff against disposable checkouts
- **THEN** they verify the correct repository result and only the mapped task checkboxes change; a failed handoff records no completed tasks

### Requirement: Draft PR handoff uses the configured repository
Kata SHALL publish a draft PR only for an approved, currently verified outcome with a configured repository.

#### Scenario: Publication is gated and recorded
- **WHEN** a real HTTP test uses a deterministic publication adapter
- **THEN** the approved candidate and returned draft URL are recorded, and an unconfigured repository or stale candidate is rejected before publication
