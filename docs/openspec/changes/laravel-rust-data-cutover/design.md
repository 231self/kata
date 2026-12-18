## Design

The cutover command snapshots the old database and configuration before writing. It maps existing tables into the Rust schema, preserves identifiers where possible, and emits a verification report with counts and missing references. The release removes old Python/Vite runtime code only after fresh and migrated Rust tests pass. Operators back up and stop old processes, run migration, start Rust, and verify representative run/handoff flows.
