## 1. Feature lifecycle

- [ ] Implement `POST /api/features` input validation, OpenSpec resolution, base/policy/flow/node-model checks, persisted run creation, and workflow advancement through the Rust workflow engine [requirement:1]
- [ ] Add an explicit test-only deterministic runner, check, and handoff fixture dependency for integration tests while production routes use configured adapters or fail explicitly [requirement:1]
- [ ] Implement `POST /api/runs/{run_id}/approvals/{approval_id}` decision persistence, handoff validation, stale-state conflicts, outcome state, and mapped OpenSpec task progress updates without changing requirement text [requirement:1]
- [ ] Add real HTTP integration tests with disposable SQLite proving a complete feature run from start through waiting approval, approval and handoff, persisted history/evidence/outcome/spec progress, and conflict/not-found cases [requirement:1]
