## ADDED Requirements

### Requirement: Flow edits validate and save with version checks
Kata SHALL validate and persist feature-flow revisions.

#### Scenario: Flow editing validates and versions definitions
- **WHEN** a client posts a graph to `POST /api/feature-flows/validate` or posts `{graph, expected_version}` to `POST /api/feature-flows`
- **THEN** validation returns the checked graph or 422 for an invalid graph, and saving stores version `expected_version + 1`
- **AND** stale versions return 409, oversized or malformed payloads return 422, and saved flows persist for later discovery reads
- **AND** a real HTTP test verifies a stale write leaves the saved revision unchanged

### Requirement: Retry and proceed create idempotent linked runs
Kata SHALL persist recovery runs with lineage and fresh verification.

#### Scenario: Recovery creates linked durable runs
- **WHEN** a client posts valid recovery requests to `POST /api/runs/{run_id}/proceed` or `POST /api/runs/{run_id}/retry-feature`
- **THEN** the application returns 202 `{id}`, creates a persisted continuation with lineage to the source run, and requires fresh checks and reviews
- **AND** missing candidates, invalid source status, stale policy or base, unknown runs, and invalid input return 404, 409, or 422 without creating a run
- **AND** an HTTP test repeats the same request ID and verifies it returns the same child without creating another run

### Requirement: Stop cancels approvals and gates discard
Kata SHALL stop active runs, cancel pending approvals, and allow discard only after a run stops.

#### Scenario: Discard follows stop
- **WHEN** an HTTP test calls `/discard-changes` before and after `/stop` under `POST /api/runs/{run_id}`
- **THEN** discard before stop is rejected, pending approvals are cancelled, and discard after stop records the cleanup without deleting history

### Requirement: History deletion preserves active runs
Kata SHALL delete only terminal runs through `DELETE /api/runs/{run_id}` and `POST /api/runs/delete`.

#### Scenario: A mixed deletion preserves active runs
- **WHEN** an HTTP test submits active and finished runs to the deletion routes
- **THEN** terminal runs are removed, active runs remain, and single-run conflicts or bulk skipped results are returned

### Requirement: Verified patch downloads serve only candidate-bound content
Kata SHALL validate the stored candidate, patch path, size, and digest before returning patch bytes.

#### Scenario: Verified patch download checks content
- **WHEN** a client requests `GET /api/runs/{run_id}/feature-patch`
- **THEN** the application returns only a stored patch whose candidate and digest validate, and returns 404 or 409 when the run, candidate, or patch is unavailable or inconsistent
- **AND** a real HTTP test verifies the returned bytes and that a changed patch is refused

