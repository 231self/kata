# Laravel Rust workflow HTTP API

## Why

The workflow engine and repository primitives exist mostly as library code and tests. The Inertia dashboard cannot discover a project, start a run, inspect evidence, or approve a handoff until the Rust application serves those actions through real HTTP routes backed by durable state.

## What Changes

- Expose the dashboard's project, model, flow, and OpenSpec discovery endpoints from Laravel Rust.
- Wire run creation, inspection, lineage, history, events, artifacts, approvals, outcomes, spec progress, recovery, deletion, and verified patch downloads to the workflow engine and SQLite/PostgreSQL persistence.
- Require real HTTP integration tests with disposable state and deterministic runner/check fixtures. Source-string checks and intercepted browser requests do not prove these routes work.
