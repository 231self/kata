## 1. Database parity

- [ ] Audit and update workflow models, migrations, queries, and transactions to use the configured Laravel Rust database connection with portable SQLite/PostgreSQL behavior; remove direct SQLite/file persistence and committed database files [requirement:1]
- [ ] Make the PostgreSQL check and test bootstrap honor `KATA_TEST_POSTGRES_URL`, assert the actual driver and database via a live query, and run migrations and HTTP tests against the disposable database [requirement:1]
- [ ] Document the disposable PostgreSQL verification setup and keep the default offline SQLite checks and browser check working [requirement:1]
- [ ] Verify the workflow API lifecycle on SQLite by configured checks and add PostgreSQL-compatible tests/assertions that exercise persisted models, JSON responses, conflicts, and cleanup on the configured driver [requirement:1]
