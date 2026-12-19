## 1. Durable storage and reads

- [ ] Add Laravel Rust models and forward migrations for runs, steps, events, artifacts, approvals, feedback, feature flows, workspaces, lineage, and spec progress using the configured database connection on SQLite and PostgreSQL [requirement:1]
- [ ] Implement `POST /api/feature-workspaces` validation and persistence, replacing ad hoc registries only where appropriate while preserving configured roots and error responses [requirement:1]
- [ ] Implement run read routes: `GET /api/runs`, `/api/runs/history`, `/api/runs/{run_id}`, `/chain`, `/events`, `/runner-output`, `/artifacts`, `/approvals`, `/feedback`, and `/outcome`, including titles, ordering, JSON shapes, 404 responses, and SSE behavior [requirement:1]
- [ ] Add real HTTP tests against disposable SQLite and model factories verifying all read routes, ordering, persistence across app recreation, workspace registration, SSE events, and unknown/invalid cases [requirement:1]
