## Design

Use `laravel/rust` as the single application and build system. Keep the Rust project at the repository root with `src/`, `resources/`, `public/`, `database/`, `tests/`, and a Vite configuration for React assets. Provider configuration stays in environment variables. The smoke path proves one process serves an Inertia page and persists/replays a minimal durable workflow.
