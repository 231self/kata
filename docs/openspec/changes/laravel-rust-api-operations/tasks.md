## 1. Operator operations

- [ ] Implement `POST /api/feature-flows/validate` and `POST /api/feature-flows` with graph validation, 128 KiB bound, optimistic versions, persistence, and 409 conflicts [requirement:1]
- [ ] Implement `POST /api/runs/{run_id}/proceed`, `/retry-feature`, `/stop`, `/discard-changes`, `DELETE /api/runs/{run_id}`, `POST /api/runs/delete`, and `/feedback` with durable state, lineage, ownership/conflict checks, and explicit errors [requirement:1]
- [ ] Implement `GET /api/runs/{run_id}/feature-patch` with candidate/digest validation and explicit 404/409 responses [requirement:1]
- [ ] Add real HTTP integration tests with disposable SQLite and deterministic fixtures covering every operation, persisted rows and lineage, flow conflicts, invalid transitions, patch validation, and rejection cases [requirement:1]
