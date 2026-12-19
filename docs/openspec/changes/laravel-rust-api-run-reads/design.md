## Design

Use Laravel Rust models and migrations on the configured database connection. Do not add `rusqlite`, open SQLite files directly, or keep workflow state in JSON files. SQL schemas and queries must remain valid on PostgreSQL as well as SQLite; use typed model columns and framework query/transaction APIs. Consult `/opt/starter/.agents/skills/database-and-models` and `/opt/cargo-vendor/laravel-rust/docs/models.md`, `migrations.md`, and `testing.md`.

Select one requirement per run. Start with run records and list/detail/history. Introduce companion records when their requirement needs them. Lifecycle owns durable step execution; operations owns saved flow revisions. JSON columns may be text or framework JSON values, but responses return JSON objects or arrays.

Read endpoints preserve the existing status codes: 200 for found resources, 404 with a JSON error for unknown runs or unavailable resources, and 422 for invalid queries. `/events` returns persisted workflow events ordered by ID. `/runner-output` follows runner output with server-sent events, heartbeats, and an end event for terminal runs; it resumes using `Last-Event-ID`. Test the two sources separately.

Tests use the isolated SQLite test application and framework factories or model creation to seed data. They call the real routes, confirm values and ordering, then rebuild the application against the same test database to prove persistence. Do not scan route source files in tests.
