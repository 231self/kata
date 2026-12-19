## 1. Repository and runner adapters

- [x] Port project/workspace registry and discovery with allowed-path and work-root enforcement [requirement:1]
- [x] Port sealed private repositories, candidate commits, diffs, patch verification/application, jj:@- commit, and draft PR publication [requirement:1]
- [x] Port runner catalogs, model discovery/settings, filtered environments, timeouts, retries, and live event streaming [requirement:1]
- [x] Port offline Docker check isolation, bounded output capture, and work-root artifact layout [requirement:1]
- [x] Add tests for candidate sealing, path conflicts, runner env isolation, check isolation, and handoff rules [requirement:1]

<!-- kata:spec-progress:start -->
## Kata delivery progress

_Recorded from accepted, applied Kata runs. Requirement text is unchanged._

- [x] Requirement 1 — Repository, runner, and check-isolation parity — verified and applied; run `6b76c712-f2ff-4925-988f-dfbadcd5c369`, candidate `1baea9e1`.
<!-- kata:spec-progress:state {"entries": [{"candidate": "1baea9e16f9b0487352cc94c27102393e2a1d46f", "handoff": "commit", "id": 1, "name": "Repository, runner, and check-isolation parity", "run_id": "6b76c712-f2ff-4925-988f-dfbadcd5c369", "updated_at": "2026-12-19T10:00:43.843016+00:00"}]} -->
<!-- kata:spec-progress:end -->
