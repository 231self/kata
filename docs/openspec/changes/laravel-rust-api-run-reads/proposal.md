# Laravel Rust durable run reads

## Why

After discovery, the dashboard needs to list runs, inspect a selected run, follow its events and output, and read evidence, approvals, outcomes, and spec progress. The Rust workflow library currently writes JSON snapshots to files and has no HTTP read routes.

## What Changes

- Add framework ORM models and forward migrations for durable run state and workspace registrations.
- Implement the run read and event-stream endpoints from the configured database connection.
- Add HTTP tests that seed disposable SQLite state and verify every read route, ordering, unknown-run behavior, and persistence across app recreation.
