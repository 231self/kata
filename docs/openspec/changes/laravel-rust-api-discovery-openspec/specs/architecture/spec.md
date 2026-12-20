## ADDED Requirements

### Requirement: OpenSpec listing, reading, preview, and digests match the importer with bounded symlink-safe file access
Kata's Laravel Rust application SHALL list, parse, and digest OpenSpec requirements through real HTTP routes with exact field ordering, limits, error statuses, and Python-importer-compatible SHA-256 values.

#### Scenario: Change listing is sorted and excludes archived changes
- **WHEN** a client requests `GET /api/feature-projects/{project}/openspec` for the configured fixture checkout
- **THEN** the application returns `{"changes":["demo-change","second-change"]}` from `openspec/changes` and/or `docs/openspec/changes`
- **AND** `archive` is excluded, unknown projects return 404, and missing/invalid project registry or checkout returns 503

#### Scenario: Reading a change returns exact requirements and digest
- **WHEN** a client requests `GET /api/feature-projects/{project}/openspec/demo-change` for the fixture checkout
- **THEN** the application returns `{digest, requirements, source}` with `source = "docs/openspec/changes/demo-change"` and requirements exactly matching `tests/fixtures/discovery/expected-openspec.json`
- **AND** the digest equals `70c8bebcb104a5c508a98cb99321c9c8a99962caa6b3caff2925527fd8f794bf` and preserves non-ASCII text in `markdown`
- **AND** unknown changes return 404 and malformed, oversized, or symlinked paths return 422

#### Scenario: Preview parses Markdown and uses preview digest rules
- **WHEN** a client posts `{markdown:"..."}` from the fixture `spec.md` to `POST /api/feature-spec/openspec-preview`
- **THEN** the application returns requirements with path `provided Markdown` and digest `dd032311f5f10104028211419b679454d9c49b7443bb2a94b3d2a68f8a22e194` exactly matching `expected-openspec.json`
- **AND** missing or extra fields, malformed JSON, empty Markdown, invalid UTF-8, oversized Markdown, or more than 12 requirements return 422

#### Scenario: OpenSpec limits and symlink rules are enforced
- **WHEN** a repository change contains up to 250 requirements within the byte and path limits
- **THEN** all requirements retain their source-order IDs and the digest covers the whole change; delivery selects one requirement per run
- **AND** a repository change with 251 requirements returns 422

#### Scenario: Unsafe change paths are rejected
- **WHEN** a change contains symlinked checkout components, change directories, capability directories, or `spec.md`, or exceeds directory/file/requirement limits
- **THEN** the application returns 422 without following links or silently skipping invalid entries
- **AND** hashing runs inside the application without invoking Python, `sha256sum`, or other external hashing commands

#### Scenario: OpenSpec routes are verified through real HTTP tests
- **WHEN** integration tests use temporary copies of `tests/fixtures/discovery/checkout` with `SDLC_FEATURE_PROJECTS` configured
- **THEN** they assert sorted listing, exact response objects and both fixed digests, non-ASCII preservation, size/count limits, symlink rejection, and 404/422/503 responses through the real Laravel Rust router without source-text checks
