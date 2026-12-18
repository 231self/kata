## Design

Model each workflow graph and execution step in the Rust ORM. Durable Laravel Rust workflows execute nodes; parallel review forks are child workflows/jobs joined deterministically. All external effects carry idempotency keys and write events/artifacts transactionally. Validation and routing rules port the existing graph, review ledger, repair, God mode, and approval behavior.
