# Laravel Rust application foundation

## Why

Kata needs one full-stack Rust application instead of the current Python backend and standalone React/Vite server. Start with the application shell and runtime primitives everything else builds on.

## What Changes

- Before writing application code, install and verify the pinned Rust/Cargo toolchain and the frontend and database tooling required by the official Laravel Rust scaffold. Prove that the scaffold builds and starts.
- Prepare Kata's isolated check image with the pinned tools and dependencies so it can build and test the Rust application offline.
- Create the official Laravel Rust application structure with routes, validation, configuration, and local start/test commands.
- Serve an Inertia React page with Vite-built assets from the same origin.
- Add SQLite and PostgreSQL ORM/migration foundations.
- Add durable workflow, queue, scheduled-task, and live-event infrastructure using Laravel Rust facilities, not a hand-written Axum substitute.
