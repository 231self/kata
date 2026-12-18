## ADDED Requirements

### Requirement: Host configuration and security parity
The Laravel Rust application SHALL preserve Kata host configuration and security boundaries: environment-based project and workspace policies, localhost-safe defaults, allowed-host checks, runner environment filtering and timeout settings, redacted diagnostics, safe artifact paths, and no secret exposure in browser responses or logs.

#### Scenario: Requests outside allowed hosts are rejected
- **WHEN** a browser request uses a host not listed in the allowed-host configuration
- **THEN** the Rust application rejects it without exposing internal details

#### Scenario: Runner and artifact boundaries are enforced
- **WHEN** a runner process starts or an artifact path is resolved
- **THEN** only configured safe environment variables are passed and paths outside approved workspace/work roots are rejected

#### Scenario: Diagnostics are safe
- **WHEN** a runner, check, or provider fails
- **THEN** logs and browser responses redact secrets and avoid raw prompts, credentials, or unbounded command output
