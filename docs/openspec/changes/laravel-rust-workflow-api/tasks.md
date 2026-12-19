## 1. Dashboard API contract

- [ ] Add and wire Laravel Rust routes for health, projects, workspace discovery/registration, runners and models, feature flows, OpenSpec changes, and OpenSpec requirement reading/preview [requirement:1]
- [ ] Add persisted run routes for starting a feature, listing and showing runs, history, lineage/chain, events and live stream, artifacts, feedback, outcome, and spec progress [requirement:1]
- [ ] Add action routes for flow validation/saving, recovery proceed and retry, stop, discard changes, finished-run deletion, verified feature patch download, and approval decisions with handoff validation [requirement:1]
- [ ] Add real HTTP integration tests against a disposable SQLite database and deterministic runner/check fixture that execute a complete feature run through approval and handoff, inspect persisted state, cover conflicts/recovery/deletion, and fail without the real routes [requirement:1]
