## ADDED Requirements

### Requirement: Durable workflow storage and run read routes
Kata's Laravel Rust application SHALL persist workflow state in the configured SQLite or PostgreSQL database through framework models and migrations, and SHALL serve the dashboard run read and event routes from that state.

#### Scenario: Persisted runs are listed and inspected
- **WHEN** a client requests `GET /api/runs`, `GET /api/runs/history`, `GET /api/runs/{run_id}`, `GET /api/runs/{run_id}/chain`, `GET /api/runs/{run_id}/events`, `GET /api/runs/{run_id}/artifacts`, `GET /api/runs/{run_id}/approvals`, `GET /api/runs/{run_id}/feedback`, or `GET /api/runs/{run_id}/outcome`
- **THEN** the application returns the persisted runs, ordered history, run detail with graph and title, lineage chain, ordered events, artifacts, approvals, feedback, outcome, and spec progress
- **AND** state survives application recreation and database-backed ordering is deterministic

#### Scenario: Live output reads persisted events
- **WHEN** a client opens `GET /api/runs/{run_id}/runner-output` with or without a cursor
- **THEN** the application streams persisted events after that cursor as server-sent events and closes the stream for terminal runs

#### Scenario: Unknown and invalid reads fail explicitly
- **WHEN** a client requests an unknown run, uses an invalid limit, or requests an outcome before one exists
- **THEN** the application returns 404 or 422 with a JSON error and does not return a partial success object

#### Scenario: Workspace registration persists safely
- **WHEN** a client sends `POST /api/feature-workspaces` for a valid path under configured roots
- **THEN** the application validates the path, stores the registration in the database, and returns the registered `{id,name,draft_pr}` object
- **AND** traversal, symlink, out-of-root, duplicate, and invalid inputs return an explicit 422 error

#### Scenario: Read routes are tested through real HTTP
- **WHEN** the integration tests seed disposable SQLite state and call each read route
- **THEN** they assert response data, ordering, SSE output, persistence across app recreation, and error responses without reading source text or using an external database
