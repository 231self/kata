## ADDED Requirements

### Requirement: Same-origin Rust workflow API
Kata SHALL serve the dashboard's workflow API from the Laravel Rust application on the same origin, with real HTTP routes backed by durable SQLite or PostgreSQL state and the Laravel Rust workflow engine.

#### Scenario: Discovery uses registered project and OpenSpec state
- **WHEN** the dashboard requests projects, run options, OpenSpec changes, OpenSpec requirements, runners, models, or feature flows
- **THEN** the Rust application returns the configured project and workspace data, current base revision, OpenSpec requirement digest, and flow definitions from real routes on the same origin

#### Scenario: A feature run and approval traverse the Rust API
- **WHEN** an operator starts a feature run through the Rust API, reads its status, history, chain, events, artifacts, outcome, and spec progress, and records an approval with a valid handoff
- **THEN** the run, its lineage, events, evidence, approval decision, outcome, and spec progress are persisted and returned by the corresponding Rust routes
- **AND** invalid transitions, stale base revisions, changed flow versions, and unknown runs return an explicit conflict or not-found response without overwriting state

#### Scenario: Recovery and cleanup use real durable operations
- **WHEN** an operator requests flow validation or saving, recovery proceed or retry, stop, discard changes, deletion of a finished run, or a verified feature patch
- **THEN** the Rust application applies the same ownership, conflict, and persistence rules and returns the updated or downloaded result through those routes

#### Scenario: HTTP integration tests prove route and persistence behavior
- **WHEN** integration tests start the Laravel Rust application with a disposable SQLite database and a deterministic runner/check fixture
- **THEN** they perform discovery, complete a feature run through approval and handoff, inspect persisted history and evidence, exercise recovery and error responses, and delete a finished run using real HTTP requests
- **AND** the tests do not pass by scanning source text, mocking the HTTP routes, or sharing a development database
