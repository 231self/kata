# Laravel Rust React/Inertia dashboard parity

## Why

The Rust application must replace the standalone Vite React dashboard with the same operator workflows served through Inertia.

## What Changes

- Move the dashboard React UI into Inertia pages built by the Rust application.
- Depend on the completed `laravel-rust-api-discovery-config`, `laravel-rust-api-discovery-openspec`, `laravel-rust-api-run-reads`, `laravel-rust-api-run-lifecycle`, `laravel-rust-api-operations`, and `laravel-rust-api-postgres-parity` changes so every dashboard action uses real same-origin Rust HTTP routes and durable state.
- Preserve intake and OpenSpec selection, model settings, graph visualization, execution inspector tabs, recovery actions, flow editor, approvals and handoff dialog, run history, outcome, spec progress, and live output.
- Keep same-origin API, downloads, and live event updates without separate frontend server configuration.
- Prove the workflow in an offline Playwright browser check against the compiled application, without intercepting API requests or replacing browser coverage with source-string assertions.
