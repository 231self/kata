## Design

Model each workflow graph and execution step in the Rust ORM. Durable Laravel Rust workflows execute nodes; parallel review forks are child workflows/jobs joined deterministically. All external effects carry idempotency keys and write events/artifacts transactionally. Validation and routing rules port the existing graph, review ledger, repair, God mode, and approval behavior.

This change owns engine behavior and durable step execution. Run read models and HTTP views belong to `laravel-rust-api-run-reads`; feature intake, approval decisions, handoff and task progress belong to `laravel-rust-api-run-lifecycle`; operator mutations and patch download belong to `laravel-rust-api-operations`. Verify existing engine code before replacing it.
