## ADDED Requirements

### Requirement: Configured project, workspace, graph, runner, model, config, and health routes use pinned configuration sources
Kata's Laravel Rust application SHALL serve configuration discovery from explicit configured files and environment values with deterministic status responses and no placeholder or process-directory defaults.

#### Scenario: Project registry and run options use the configured checkout
- **WHEN** a client requests `GET /api/feature-projects` or `GET /api/feature-projects/{project}/run-options` while `SDLC_FEATURE_PROJECTS` points to the fixture registry
- **THEN** the application returns projects `{id,name,draft_pr}` from that registry and run options `{base_ref,base_sha,default_run_in,options}` computed from the project checkout and base branch
- **AND** `draft_pr` is true only when `github_repo` is non-null, and base resolution supports normal branches, packed refs, and linked worktrees
- **AND** unknown projects return 404, invalid registry entries or missing/relative/unreadable configuration return 503, and failed base resolution returns 503

#### Scenario: Workspace roots and directory browsing are bounded
- **WHEN** a client requests `GET /api/feature-workspaces/config` or `GET /api/feature-workspaces/directories?path=...` with `SDLC_FEATURE_WORKSPACE_ROOTS` configured
- **THEN** the application returns the configured absolute roots and bounded sorted directory metadata `{path,parent,folders,is_checkout,limited}` containing no hidden or symlink entries
- **AND** unset roots produce an empty root list and 409 for browsing, invalid roots produce 503, and traversal, hidden path components, symlinks, non-directories, or out-of-root paths produce 422

#### Scenario: Runner, model, flow, config, and health data come from configured sources
- **WHEN** a client requests `GET /api/config`, `GET /api/graphs`, `GET /api/graphs/{graph_id}`, `GET /api/feature-runners`, or `GET /api/feature-runners/{runner}/models`
- **THEN** the application returns modes/planners, exact flows, `{default,runners}`, and model lists from `KATA_DISCOVERY_CONFIG`, and `/api/health` reports configured database readiness
- **AND** unknown graphs and runners return 404, unavailable runners return 409, and missing or malformed discovery configuration returns 503 instead of empty placeholders

#### Scenario: Configured discovery is verified through real HTTP tests
- **WHEN** integration tests run with the fixed fixtures under `laravel-rust/tests/fixtures/discovery/` copied or configured for a temporary checkout
- **THEN** they call every route above through the Laravel Rust router and assert response shape, configured values, computed base SHA, workspace bounds, and every 404/409/422/503 case without source scans or live project directories
