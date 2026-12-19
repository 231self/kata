# Laravel Rust feature run lifecycle API

## Why

The dashboard can inspect stored runs after durable reads exist, but operators still need to start a feature run and complete its approval and handoff through the Rust API. The workflow library must be wired to real persisted routes.

## What Changes

- Implement `POST /api/features` to validate project, runner, flow, OpenSpec selection, expected base, and execution policy, then persist and advance a feature run through the workflow engine.
- Implement `POST /api/runs/{run_id}/approvals/{approval_id}` with decision, handoff validation, outcome, and mapped spec-progress persistence.
- Add HTTP integration tests with disposable SQLite and an explicit deterministic runner/check/handoff fixture proving the full start-to-approval workflow while keeping all requests and state real.
