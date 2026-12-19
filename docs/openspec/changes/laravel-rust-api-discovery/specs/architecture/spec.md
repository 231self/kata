## ADDED Requirements

### Requirement: Discovery routes return configured project, OpenSpec, runner, model, workspace, and flow data
Kata's Laravel Rust application SHALL serve the dashboard discovery endpoints from real configured state on the same origin.

#### Scenario: Project and workspace discovery reads configuration
- **WHEN** a client requests `GET /api/health`, `GET /api/feature-projects`, `GET /api/feature-projects/{project}/run-options`, `GET /api/feature-workspaces/config`, or `GET /api/feature-workspaces/directories?path=...`
- **THEN** the application returns readiness, registered projects `{id,name,draft_pr}`, computed `base_ref`, `base_sha`, `default_run_in`, workspace options, configured roots, or a bounded directory listing from the real registry and checkouts
- **AND** unknown projects return 404, invalid paths return 422, and missing or invalid configuration returns 503 instead of placeholder data

#### Scenario: OpenSpec listing and requirement digests are real
- **WHEN** a client requests `GET /api/feature-projects/{project}/openspec`, `GET /api/feature-projects/{project}/openspec/{change}`, or `POST /api/feature-spec/openspec-preview`
- **THEN** the application returns sorted change names and parsed requirements with `id`, `path`, `operation`, `name`, `markdown`, and the same SHA-256 `digest` as `backend/sdlc_graph/openspec_import.py`
- **AND** unknown changes return 404, malformed or oversized OpenSpec input returns 422, and symlinks are not followed

#### Scenario: Runner, model, flow, and workspace contracts are exposed
- **WHEN** a client requests `GET /api/config`, `GET /api/graphs`, `GET /api/graphs/{graph_id}`, `GET /api/feature-runners`, or `GET /api/feature-runners/{runner}/models`
- **THEN** the application returns configured runners with real availability, model options for available runners, and feature flow definitions from configured state
- **AND** unknown graphs or unavailable runners return 404 or 409 rather than empty placeholder values

#### Scenario: Discovery tests use real HTTP requests
- **WHEN** the integration tests run with temporary project configuration and checkout fixtures in a disposable database
- **THEN** they request every new endpoint through the Laravel Rust router and assert response status, shape, computed values, and error cases without scanning source text or sharing a live project directory
