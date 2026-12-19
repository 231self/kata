# Laravel Rust delivery workflow and run-state parity

## Why

The Laravel Rust foundation has runtime primitives, but Kata’s delivery behavior must move from Python actions, DBOS workflows, and SQLAlchemy models to Rust workflows and ORM models.

## What Changes

- Verify durable step execution, graph validation, fork/join behavior, and replay-safe continuation.
- Verify the feature, Bugfix, and demo actions and the checks, reviews, repair budgets, and God mode routing that drive them.
- Leave HTTP contracts and their persistence models to the API changes listed in the design.
- Keep runner and repository effects behind adapters supplied by the repository/runner change.
