## ADDED Requirements

### Requirement: Workflow API persistence works with the configured SQLite and PostgreSQL database drivers
Kata's Laravel Rust workflow API SHALL use the framework's configured database connection and portable models/migrations so the same routes and persisted state work on SQLite and PostgreSQL.

#### Scenario: Workflow code uses framework persistence only
- **WHEN** workflow routes, models, migrations, or domain actions are inspected
- **THEN** they use Laravel Rust database models, schema builders, queries, and transactions rather than direct SQLite connections, hardcoded SQLite files, or SQLite-only SQL
- **AND** the application contains no committed database files or ad hoc JSON run store in the API path

#### Scenario: Default verification stays offline SQLite
- **WHEN** the normal configured checks run with networking disabled
- **THEN** they use a fresh disposable file-backed SQLite database, apply migrations, and pass without requiring PostgreSQL or a live database

#### Scenario: PostgreSQL verification is explicit and disposable
- **WHEN** a verifier sets `KATA_TEST_POSTGRES_URL` to a separate disposable PostgreSQL database and runs the opt-in PostgreSQL check
- **THEN** the script rejects non-PostgreSQL URLs and runs migrations plus the HTTP integration workflow suite against that database
- **AND** the test bootstrap honors the opt-in connection and asserts through a live query that the actual driver and database are PostgreSQL and the intended disposable database; selecting SQLite makes the PostgreSQL check fail
- **AND** it does not fall back to a development or production database, and the workflow start, approval, read, recovery, and deletion responses match the SQLite behavior
