## 1. Configured discovery

- [x] Implement `GET /api/health`, `GET /api/config`, `GET /api/graphs`, `GET /api/graphs/{graph_id}`, `GET /api/feature-runners`, and `GET /api/feature-runners/{runner}/models` from `KATA_DISCOVERY_CONFIG` and configured database readiness with exact 404/409/503 responses [requirement:1]
- [x] Implement `GET /api/feature-projects`, `GET /api/feature-projects/{project}/run-options`, `GET /api/feature-workspaces/config`, and `GET /api/feature-workspaces/directories` from `SDLC_FEATURE_PROJECTS` and `SDLC_FEATURE_WORKSPACE_ROOTS`, including packed/worktree ref resolution and bounded non-symlink path handling [requirement:1]
- [x] Add real HTTP feature tests using `tests/fixtures/discovery/projects.template.json`, `discovery-config.json`, and temporary checkouts/directories covering configured values, computed SHA, hidden/symlink/truncated listings, and every specified error status [requirement:1]
