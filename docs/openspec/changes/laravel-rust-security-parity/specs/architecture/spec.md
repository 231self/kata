## ADDED Requirements

### Requirement: Host configuration defaults safely and rejects untrusted hosts
The Laravel Rust application SHALL validate host configuration and preserve localhost-safe defaults and an allowed-host list.

#### Scenario: Requests outside allowed hosts are rejected
- **WHEN** a browser request uses a host not listed in the allowed-host configuration
- **THEN** the Rust application rejects it without exposing internal details, while an HTTP test confirms allowed hosts remain usable

### Requirement: Workspace, artifact, and approval targets remain within configured boundaries
The Laravel Rust application SHALL validate configured roots and reject unsafe workspace, artifact, and approval targets.

#### Scenario: Runner and artifact boundaries are enforced
- **WHEN** tests exercise valid paths, traversal, symlinks, out-of-root paths, or an inconsistent approval target
- **THEN** valid operations work and invalid requests are rejected without reading or mutating out-of-scope files or state

### Requirement: Runner and check isolation protect secrets and bound execution
The Laravel Rust application SHALL filter runner environments, enforce configured timeouts and offline checks, and redact diagnostic output.

#### Scenario: Diagnostics are safe
- **WHEN** a runner, check, or provider fails
- **THEN** logs and browser responses redact secrets and avoid raw prompts, credentials, or unbounded command output
- **AND** tests with a synthetic secret and disposable runner/check processes prove the environment, timeout, and network rules
