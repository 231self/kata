# Laravel Rust delivery workflow and run-state parity

## Why

The Laravel Rust foundation has runtime primitives, but Kata’s delivery behavior must move from Python actions, DBOS workflows, and SQLAlchemy models to Rust workflows and ORM models.

## What Changes

- Define migrations and models for runs, steps, events, artifacts, approvals, feedback, feature flows, workspace registrations, lineage, and spec progress.
- Port feature, Bugfix, and demo graphs, OpenSpec intake, planning, implementation, isolated checks, parallel reviews, repair budgets, God mode recovery, approvals, and handoffs.
- Preserve run history, deletion, outcome reporting, artifacts, events, live-output contracts, and replay-safe continuation semantics.
- Keep runner and repository effects behind adapters supplied by the repository/runner change.
