## ADDED Requirements

### Requirement: Flow editing, recovery, stop, deletion, feedback, and verified patch routes enforce durable workflow rules
Kata's Laravel Rust application SHALL provide the operator action routes used by the dashboard with the existing validation, status, persistence, and conflict semantics.

#### Scenario: Flow editing validates and versions definitions
- **WHEN** a client posts a graph to `POST /api/feature-flows/validate` or posts `{graph, expected_version}` to `POST /api/feature-flows`
- **THEN** validation returns the checked graph or 422 for an invalid graph, and saving stores version `expected_version + 1`
- **AND** stale versions return 409, oversized or malformed payloads return 422, and saved flows persist for later discovery reads

#### Scenario: Recovery creates linked durable runs
- **WHEN** a client posts valid recovery requests to `POST /api/runs/{run_id}/proceed` or `POST /api/runs/{run_id}/retry-feature`
- **THEN** the application returns 202 `{id}`, creates a persisted continuation with lineage to the source run, and requires fresh checks and reviews
- **AND** missing candidates, invalid source status, stale policy or base, unknown runs, and invalid input return 404, 409, or 422 without creating a run

#### Scenario: Stop, discard, delete, and feedback preserve state rules
- **WHEN** a client calls `POST /api/runs/{run_id}/stop`, `POST /api/runs/{run_id}/discard-changes`, `DELETE /api/runs/{run_id}`, `POST /api/runs/delete`, or `POST /api/runs/{run_id}/feedback`
- **THEN** active runs stop and cancel pending approvals, stopped runs can be discarded, only terminal runs are deleted with deleted/skipped results, and valid feedback persists with 201
- **AND** invalid state transitions, unknown runs, and rejected input return explicit 404, 409, or 422 responses without overwriting existing state

#### Scenario: Verified patch download checks content
- **WHEN** a client requests `GET /api/runs/{run_id}/feature-patch`
- **THEN** the application returns only a stored patch whose candidate and digest validate, and returns 404 or 409 when the run, candidate, or patch is unavailable or inconsistent

#### Scenario: Operations are covered through real HTTP
- **WHEN** integration tests use disposable SQLite and deterministic fixture state
- **THEN** they exercise every operation, response, persisted effect, lineage, and rejection case through the real router without source-string assertions or mocked HTTP responses
