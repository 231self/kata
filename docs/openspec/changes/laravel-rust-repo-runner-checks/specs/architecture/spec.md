## ADDED Requirements

### Requirement: Repository, runner, and check-isolation parity
Kata SHALL preserve project and workspace registration, Git/jj discovery, sealed candidates, runner selection and isolation, model configuration, live runner stream events, isolated offline Docker checks, patch application, jj commit handoff, and draft PR publication in Rust.

#### Scenario: Candidate is sealed without moving source branches
- **WHEN** a runner edit or repair completes
- **THEN** the candidate is sealed in the private repository with only regular allowed-path changes and source workspaces remain under their existing branch semantics

#### Scenario: Checks run offline and safely
- **WHEN** project checks execute
- **THEN** they run in an isolated Docker container without network access or secrets and their bounded output is recorded

#### Scenario: Handoffs enforce repository rules
- **WHEN** an operator applies, commits, or publishes a verified patch
- **THEN** checksum, conflict, clean-workspace, branch, jj selector, and GitHub configuration rules are enforced
