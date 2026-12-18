## ADDED Requirements

### Requirement: Data migration and old-runtime removal
Kata SHALL provide a backup-first data migration from the existing Python Kata database and work root into the Rust application, and SHALL remove the Python backend and standalone frontend runtime in the cutover so one Rust application is required to operate Kata.

#### Scenario: Existing data is migrated and readable
- **WHEN** the migration command runs on an existing Kata database and work root
- **THEN** a backup is written before mutation, run/step/event/artifact/approval/feedback/lineage records remain readable, and the verification report detects broken references

#### Scenario: Old runtime is removed
- **WHEN** the Rust replacement is started from the documented command
- **THEN** no Python API, Python workflow runtime, or standalone Vite process is needed or launched, and old runtime entry points/dependencies are removed
