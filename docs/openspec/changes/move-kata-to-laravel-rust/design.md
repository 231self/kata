## Architecture

```text
Browser
  │  Inertia / HTTP / event stream
  ▼
Laravel Rust application
  ├── routes + controllers + validation
  ├── Inertia React pages and Vite assets
  ├── ORM models + migrations (SQLite / PostgreSQL)
  ├── durable workflows + queues + scheduled maintenance
  ├── run, artifact, approval, and history services
  ├── runner process adapter and model discovery
  ├── Git/jj worktree and patch adapter
  └── Docker isolated-check adapter
        │
        ├── Git/jj repositories and sealed candidates
        ├── runner CLIs (Pi, OpenCode, Codex, Claude Code)
        └── Docker check images
```

### Application boundary

One Rust executable starts the HTTP server, Inertia asset delivery, durable workflow worker, queue worker, scheduled tasks, and live-event broadcasting. Development may use separate worker processes if Laravel Rust requires them, but there is one Rust project and one configuration/start contract.

### Persistence

The Rust models replace the Python SQLAlchemy schema and DBOS tables. Migrations define runs, feature inputs, workflow snapshots, steps, events, artifacts, approvals, feedback, workspace registrations, saved feature flows, and related indexes. Existing SQLite and PostgreSQL data is copied by an explicit migration command with a backup and verification report before cutover. Artifact bodies and sealed Git repositories stay in the work root; their paths and identifiers are preserved or mapped.

### Workflow execution

Feature, Bugfix, demo, and self-improvement graphs become Laravel Rust durable workflows. Graph validation, edge conditions, node budgets, parallel review branches, approvals waiting for operator input, stop handling, and replay-safe steps must preserve current semantics. Long-running runner and Docker calls execute in isolated worker jobs and report bounded progress events.

### Frontend

React components from the current dashboard move into Inertia pages rendered by the Rust application. Vite builds client assets from the single repository. The browser talks to the same origin for API calls, downloads, approvals, history, and live updates. The graph, inspector tabs, recovery forms, flow editor, history drawer, and outcome/spec-progress views keep their current behavior.

### External contracts

Project policy JSON, environment variable names, runner CLI protocols, Docker check execution, Git/jj commands, and GitHub publication behavior remain compatible unless a security or correctness fix is required. No runner secrets or raw prompt content are exposed to the browser or logs.

### Cutover

Because this is a big-bang replacement, there is no production coexistence period:

1. Back up the existing database, work root metadata, and configuration.
2. Run the migration command and verify counts, IDs, and artifact references.
3. Build and test the Rust application against migrated data and a fresh database.
4. Stop the Python API and standalone frontend server.
5. Start the Rust application and verify a dashboard load, a durable workflow run, approval/handoff, history, and recovery.
6. Remove Python and standalone Vite runtime code, dependencies, scripts, and documentation references.
