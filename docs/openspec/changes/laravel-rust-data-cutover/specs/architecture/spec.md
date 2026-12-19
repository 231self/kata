## ADDED Requirements

### Requirement: Backup-first data migration can be rehearsed and restored
Kata SHALL provide a backup-first migration from the existing database and work root into the Rust application.

#### Scenario: Existing data is migrated and readable
- **WHEN** the migration command runs on an existing Kata database and work root
- **THEN** a backup is written before mutation, run/step/event/artifact/approval/feedback/lineage records remain readable, and the verification report detects broken references
- **AND** tests on disposable SQLite and explicitly configured disposable PostgreSQL verify preserved IDs, record counts, representative continuation, and restoration from backup

### Requirement: One authorized cutover replaces the old runtime
Kata SHALL switch to one Rust application and remove the old runtime only after rehearsal succeeds and the operator authorizes cutover.

#### Scenario: Old runtime is removed
- **WHEN** the Rust replacement is started from the documented command
- **THEN** no Python API, Python workflow runtime, or standalone Vite process is needed or launched, and old runtime entry points/dependencies are removed
- **AND** CI verifies the replacement and migration fixtures, and the documented cutover includes a backup, Rust smoke checks, and restoration steps
