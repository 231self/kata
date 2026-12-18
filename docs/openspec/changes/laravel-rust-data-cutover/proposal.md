# Laravel Rust data migration and old-runtime cutover

## Why

A big-bang replacement cannot lose existing Kata history, workspace registrations, artifacts, or operating procedures.

## What Changes

- Add a backup-first migration command from existing Kata SQLite/PostgreSQL data and work-root metadata to the Rust schema.
- Verify migrated run IDs, steps, events, artifacts, approvals, feedback, lineage, and file references.
- Replace Python backend and standalone Vite server runtime, dependencies, scripts, and documentation with the single Rust start path and CI gates.
