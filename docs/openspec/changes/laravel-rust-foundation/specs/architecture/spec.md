## ADDED Requirements

### Requirement: Laravel Rust full-stack foundation
Kata SHALL provide a single official Laravel Rust application that serves an Inertia React page, exposes HTTP routes, supports SQLite and PostgreSQL migrations, and runs durable workflow, queue, scheduled-task, and live-event infrastructure.

#### Scenario: Required tooling is installed and verified before application work
- **WHEN** work on the Laravel Rust foundation begins
- **THEN** the run SHALL first verify and pin the official scaffold source and install its supported Rust/Cargo, frontend, and database tooling
- **AND** the official scaffold SHALL build, start, and serve its starter route before Kata application code is written
- **AND** Kata's isolated check policy SHALL build the frontend assets and run the Rust build and tests with pinned tools and dependencies available offline

#### Scenario: Offline checks use an isolated SQLite database
- **WHEN** Kata checks the official scaffold or runs the foundation's default Rust test suite
- **THEN** the test application SHALL boot with the SQLite driver and a fresh, disposable SQLite database, apply its migrations there, and run without network access
- **AND** the test configuration SHALL explicitly select SQLite and SHALL NOT inherit a development or production database URL or fall back to PostgreSQL
- **AND** the isolated check image SHALL include the locked SQLite dependencies so the build and tests can run offline

#### Scenario: PostgreSQL compatibility is verified separately
- **WHEN** PostgreSQL-specific migrations or runtime behavior are verified
- **THEN** those checks SHALL explicitly opt in and use a disposable PostgreSQL database separate from development and production

#### Scenario: A tooling prerequisite is unavailable
- **WHEN** the official scaffold source cannot be verified or a required tool, dependency, or scaffold check fails
- **THEN** the run SHALL stop before writing application code and report the exact missing prerequisite or failing command and its error

#### Scenario: Application starts and serves same-origin Inertia UI
- **WHEN** the operator starts the Laravel Rust application
- **THEN** an Inertia React page and its API routes load from the same origin using the Vite-built assets

#### Scenario: Durable runtime primitives work
- **WHEN** a minimal workflow or queued job is started
- **THEN** its state persists in the configured database and can be replayed or resumed by the Laravel Rust runtime

#### Scenario: No substitute framework
- **WHEN** the application manifest and routes are inspected
- **THEN** the application uses Laravel Rust for its HTTP, frontend, and durable workflow foundation rather than a bare Axum-only server
