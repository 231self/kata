## 1. Laravel Rust application foundation

- [ ] Scaffold the single Laravel Rust application with Inertia React, Vite assets, routing, validation, configuration, and local development commands [requirement:1]
- [ ] Define migrations and ORM models for runs, steps, events, artifacts, approvals, feedback, feature flows, and workspace registrations for SQLite and PostgreSQL [requirement:2]
- [ ] Implement durable workflow, queue, scheduled-task, and live-event infrastructure with replay-safe execution and stop handling [requirement:1]

## 2. Delivery and infrastructure parity

- [ ] Port feature, Bugfix, and demo workflow graphs, node budgets, parallel reviews, repair routing, God mode recovery, and approval waits [requirement:2]
- [ ] Port runner discovery, model settings, filtered subprocess environments, timeouts, and live runner streams [requirement:3]
- [ ] Port Git/jj project registration, workspaces, sealed candidates, patch application, jj commit handoff, Docker checks, and draft PR publication [requirement:3]
- [ ] Port OpenSpec import, feature intake, artifact/event/approval/outcome/history APIs, and spec-progress recording [requirement:2]

## 3. Inertia React dashboard

- [ ] Move the dashboard to Inertia React pages for intake, OpenSpec selection, run graph, inspector tabs, recovery, flow editor, approval handoff, history, outcome, and spec progress [requirement:4]
- [ ] Preserve same-origin downloads, live updates, error states, and host configuration behavior in the Rust application [requirement:6]

## 4. Big-bang data migration and cutover

- [ ] Add a backup-first migration command from the existing Kata database and work root with verification of run, artifact, approval, and lineage references [requirement:5]
- [ ] Port and run parity tests against a fresh database and migrated existing data, including workflow recovery, approvals, checks, runners, and UI flows [requirement:5]
- [ ] Remove Python backend, standalone Vite server, old runtime dependencies, scripts, and documentation; document the single Rust start and operating path [requirement:5]
- [ ] Verify localhost and allowed-host boundaries, workspace/path enforcement, redaction, and offline Docker check behavior in the Rust runtime [requirement:6]
