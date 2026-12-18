# Move Kata to a Laravel Rust full-stack application

## Why

Kata currently runs as two runtime architectures: a Python FastAPI/DBOS backend and a separate React/Vite frontend served by its own preview process. This split duplicates routing, process lifecycle, configuration, and deployment concerns, and makes the UI depend on a separate server and API URL.

Laravel Rust provides one full-stack Rust application with routing, Inertia React frontends, an ORM and schema migrations, queues, scheduled tasks, durable workflows, and broadcasting. Moving Kata to it gives one executable application for the dashboard, API, durable orchestration, runner coordination, and live updates.

## What Changes

- Replace the Python backend and standalone frontend server with one Laravel Rust application.
- Port Kata's feature, Bugfix, demo, and God mode workflows to Laravel Rust durable workflows, queues, and database models.
- Rebuild the dashboard as Inertia React pages served by the Rust application while preserving the existing user-facing workflows.
- Port Git/jj repository handling, isolated Docker checks, model runner invocation, approvals, handoffs, artifacts, events, history, and outcome reporting to Rust.
- Migrate existing Kata data and artifact references to the Rust application schema.
- Remove the Python backend, standalone Vite server, and old runtime entry points after the Rust replacement passes parity checks.
- Provide one documented start command and one CI build/test path for the Rust application.

## Impact

This is a breaking big-bang replacement with no long-lived dual runtime. Existing local data must be backed up and migrated before cutover. Runner CLIs, Docker check images, Git/jj workspaces, and project policy files remain external contracts; the application that orchestrates them changes completely.
