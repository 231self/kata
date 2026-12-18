# Laravel Rust application foundation

## Why

Kata needs one full-stack Rust application instead of the current Python backend and standalone React/Vite server. Start with the application shell and runtime primitives everything else builds on.

## What Changes

- Create the official Laravel Rust application structure with routes, validation, configuration, and local start/test commands.
- Serve an Inertia React page with Vite-built assets from the same origin.
- Add SQLite and PostgreSQL ORM/migration foundations.
- Add durable workflow, queue, scheduled-task, and live-event infrastructure using Laravel Rust facilities, not a hand-written Axum substitute.
