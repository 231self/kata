## Design

Use Laravel Rust models and migrations on the configured database connection. Do not add `rusqlite`, open SQLite files directly, or keep workflow state in JSON files. SQL schemas and queries must remain valid on PostgreSQL as well as SQLite; use typed model columns and framework query/transaction APIs. Consult `/opt/starter/.agents/skills/database-and-models` and `/opt/cargo-vendor/laravel-rust/docs/models.md`, `migrations.md`, and `testing.md`.

Persist runs with the fields the dashboard already consumes: id, graph id/name/version, mode, status, step count, timestamps, error, inputs, result, title components, and lineage. Persist ordered steps, events (monotonic id per run), artifacts including kind/name/data/uri, approvals, feedback, feature flows, workspace registrations, and spec progress. JSON columns may be text or framework JSON values, but responses must return JSON objects/arrays, not encoded strings.

Read endpoints preserve the existing status codes: 200 for found resources, 404 with a JSON error for unknown runs/graphs, 422 for invalid query values, and 409 only for state conflicts. `GET /api/runs/{id}/runner-output` is an SSE stream that emits persisted events after the optional cursor, heartbeats, and ends for terminal runs. `POST /api/feature-workspaces` validates a bounded path under configured roots and stores a workspace registration; duplicate or unsafe registrations return 422.

Tests use the isolated SQLite test application and framework factories or model creation to seed data. They call the real routes, confirm values and ordering, then rebuild the application against the same test database to prove persistence. Do not scan route source files in tests.
