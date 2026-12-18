## Design

### Tooling prerequisite

Verify the official Laravel Rust source and pin the scaffold release or revision before writing application code. Record the supported Rust/Cargo toolchain and the required Node.js, package manager, and SQLite/PostgreSQL tooling. Install them in the development environment used by the Kata run. Generate the official scaffold, build and start it, and confirm that its starter route responds. Record the source, versions, commands, and results. If the source cannot be verified or a prerequisite cannot be installed or run, stop and report the exact blocker before scaffolding Kata.

Prepare the isolated check image with the same pinned tools and the dependencies needed by the locked build. Fetch dependencies when building the image so candidate checks can run without network access. Configure Kata to build the frontend assets and run the Rust build and tests against the candidate. Verify the checks against the official scaffold before application work begins.

### Application foundation

Use the pinned official Laravel Rust scaffold as the application base. Keep the Rust project at the repository root with `src/`, `resources/`, `public/`, `database/`, `tests/`, and a Vite configuration for React assets. Provider configuration stays in environment variables. The smoke path proves one process serves an Inertia page and persists and replays a minimal durable workflow.
