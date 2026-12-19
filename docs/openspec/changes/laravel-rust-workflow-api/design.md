## Design

Keep the existing Python API response shapes so the ported React pages can use the Laravel Rust routes on the same origin without an adapter server. Route handlers stay thin: validate input, load configuration, and call the workflow service, which persists run state through Laravel Rust models/migrations in SQLite or PostgreSQL.

Runner and check execution are dependencies of the workflow service. Production uses the configured runner and isolated check adapters. HTTP integration tests may select a deterministic local runner/check fixture, but requests still travel through the real router, handlers, persistence, and event records. A test must fail when a route is absent or its persisted state is wrong.

Use fresh temporary SQLite per test process with explicit SQLite settings and cleanup. PostgreSQL compatibility is tested only when explicitly opted in with a separate disposable database. Conflicts such as a stale flow version, changed base commit, unknown run, or duplicate approval remain visible as non-2xx responses; handlers do not silently overwrite state.

Error responses and status codes should match the existing API contract that the dashboard expects. Browser tests belong to the dashboard change and must use these routes without request interception.
