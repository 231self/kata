## 1. OpenSpec discovery

- [x] Implement `GET /api/feature-projects/{project}/openspec`, `GET /api/feature-projects/{project}/openspec/{change}`, and `POST /api/feature-spec/openspec-preview` with typed validation, exact requirement parsing, canonical source paths, operation/name/markdown extraction, and 404/422/503 responses [requirement:1]
- [x] Implement Python-importer-compatible canonical JSON and SHA-256 digesting inside Rust matching both fixed digests in `tests/fixtures/discovery/expected-openspec.json`, with no external hashing commands [requirement:1]
- [x] Enforce non-symlink path traversal, 250-entry, 32 KiB file/preview, 128 KiB change, 250 repository requirements and 12 preview requirements, including non-ASCII preservation and malformed input handling [requirement:1]
- [x] Add real HTTP feature tests using temporary copies of `tests/fixtures/discovery/checkout` and `SDLC_FEATURE_PROJECTS` covering listing, exact parsed objects, both digest values, preview validation, symlink cases, limits, and 404/422/503 errors [requirement:1]
