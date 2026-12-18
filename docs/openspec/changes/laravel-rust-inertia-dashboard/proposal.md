# Laravel Rust React/Inertia dashboard parity

## Why

The Rust application must replace the standalone Vite React dashboard with the same operator workflows served through Inertia.

## What Changes

- Move the dashboard React UI into Inertia pages built by the Rust application.
- Preserve intake and OpenSpec selection, model settings, graph visualization, execution inspector tabs, recovery actions, flow editor, approvals and handoff dialog, run history, outcome, spec progress, and live output.
- Keep same-origin API, downloads, and live event updates without separate frontend server configuration.
