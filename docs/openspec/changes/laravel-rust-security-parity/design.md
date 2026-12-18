## Design

Centralize Rust configuration loading and validation at startup and request time where policy files may change. Apply allowed-host middleware to all routes. Resolve paths without following symlinks and enforce configured roots on registration, checks, and artifacts. Use allowlisted child-process environments and fixed diagnostic messages. Tests cover each boundary with synthetic secrets and paths.
