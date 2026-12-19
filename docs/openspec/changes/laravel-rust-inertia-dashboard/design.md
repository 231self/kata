## Design

Reuse existing React components where practical under Inertia page entry points. Keep view state local and fetch snapshot/event/artifact endpoints from the Rust routes. Use one Vite build output referenced by the application layout. Preserve status indicators, error states, accessibility labels, and responsive behavior.

The check image preinstalls the locked Laravel Rust npm dependencies and system Chromium (`/usr/bin/chromium`). Browser verification can use Playwright with that executable and a local Laravel Rust server backed by disposable SQLite. Exercise the same-origin Rust routes for the successful flow; a build or a browser test that mocks those routes does not establish workflow parity.
