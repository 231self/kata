## 1. Discovery contract

- [ ] Implement `GET /api/health`, `GET /api/config`, `GET /api/graphs`, `GET /api/graphs/{graph_id}`, `GET /api/feature-projects`, `GET /api/feature-projects/{project}/run-options`, `GET /api/feature-workspaces/config`, and `GET /api/feature-workspaces/directories` from configured project/workspace state and real checkouts [requirement:1]
- [ ] Implement OpenSpec listing, change reading, and `POST /api/feature-spec/openspec-preview` with bounded file access and digest parity with `backend/sdlc_graph/openspec_import.py` [requirement:1]
- [ ] Implement `GET /api/feature-runners`, `GET /api/feature-runners/{runner}/models`, and feature flow graph reads from configured runner/model/flow definitions with explicit availability and error responses [requirement:1]
- [ ] Add Laravel Rust HTTP feature tests with temporary configuration and checkout fixtures covering configured values, digest parity, bounded paths, and unknown/invalid/error responses; existing offline checks must remain green [requirement:1]
