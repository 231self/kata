## 1. Required tooling

- [x] Verify and pin the official Laravel Rust scaffold source and install its supported Rust/Cargo toolchain and required frontend and SQLite/PostgreSQL tooling in the Kata run environment [requirement:1]
- [x] Enable the SQLite driver for the scaffold tests, configure a disposable test database with no fallback to a live database, and include the locked SQLite dependencies in the offline check image [requirement:1]
- [x] Build and start the official scaffold and verify its starter route responds; record the source, versions, commands, and results [requirement:1]
- [x] Prepare Kata's isolated check image with the pinned tools and locked dependencies; verify the check policy builds frontend assets and runs the Rust build and tests against the scaffold offline before starting application work [requirement:1]

## 2. Application foundation

- [x] Scaffold the official Laravel Rust full-stack application with routes, validation, configuration, and a documented start/test command [requirement:1]
- [x] Add Inertia React and Vite asset delivery served from the Rust application [requirement:1]
- [x] Add SQLite and PostgreSQL migration/ORM foundation plus a persisted durable workflow/queue/schedule/broadcast smoke path [requirement:1]
- [x] Add tests for startup, Inertia page delivery, database migrations, and durable job replay [requirement:1]
- [x] Verify PostgreSQL-specific behavior separately against an explicitly configured disposable PostgreSQL database [requirement:1]
