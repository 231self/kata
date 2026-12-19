## Design

Reuse existing React components where practical under Inertia page entry points. Keep view state local and fetch snapshot/event/artifact endpoints from the Rust routes. Use one Vite build output referenced by the application layout. Preserve status indicators, error states, accessibility labels, and responsive behavior.

The check image preinstalls the locked Laravel Rust npm dependencies and system Chromium (`/usr/bin/chromium`). The project's `Laravel Rust browser` check builds the compiled Rust application and runs `./node_modules/.bin/playwright test tests/browser` offline. Playwright starts the compiled binary with a fresh disposable SQLite database and drives it at `http://127.0.0.1:8000`.

The browser suite must use the real same-origin Rust HTTP routes and durable SQLite state. It may use deterministic runner, check, and handoff fixtures so the test is repeatable offline, but it must not call `page.route` or intercept or replace API responses. Source-string scans of React files are not browser coverage, and the browser check must fail if the workflow test does not run or cannot complete. The baseline browser smoke test only proves the Inertia page and assets load; the dashboard change must replace it with workflow coverage while keeping the same configured check.

Complete the `laravel-rust-api-discovery-config`, `laravel-rust-api-discovery-openspec`, `laravel-rust-api-run-reads`, `laravel-rust-api-run-lifecycle`, `laravel-rust-api-operations`, and `laravel-rust-api-postgres-parity` changes before starting this change. A page that displays controls but calls routes the Rust application does not serve is not parity.
