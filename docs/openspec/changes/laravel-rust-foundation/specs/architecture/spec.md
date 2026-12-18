## ADDED Requirements

### Requirement: Laravel Rust full-stack foundation
Kata SHALL provide a single official Laravel Rust application that serves an Inertia React page, exposes HTTP routes, supports SQLite and PostgreSQL migrations, and runs durable workflow, queue, scheduled-task, and live-event infrastructure.

#### Scenario: Application starts and serves same-origin Inertia UI
- **WHEN** the operator starts the Laravel Rust application
- **THEN** an Inertia React page and its API routes load from the same origin using the Vite-built assets

#### Scenario: Durable runtime primitives work
- **WHEN** a minimal workflow or queued job is started
- **THEN** its state persists in the configured database and can be replayed or resumed by the Laravel Rust runtime

#### Scenario: No substitute framework
- **WHEN** the application manifest and routes are inspected
- **THEN** the application uses Laravel Rust for its HTTP, frontend, and durable workflow foundation rather than a bare Axum-only server
