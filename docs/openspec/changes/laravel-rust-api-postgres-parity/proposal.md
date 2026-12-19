# Laravel Rust workflow API PostgreSQL parity

## Why

The workflow API must use Kata's configured production database. A route implementation that opens SQLite files directly or relies on SQLite-only behavior cannot run with PostgreSQL and leaves migration/cutover unsafe.

## What Changes

- Audit all workflow models, migrations, queries, transactions, and routes to ensure they use the configured Laravel Rust database connection on both SQLite and PostgreSQL.
- Remove direct SQLite/file persistence from workflow API code and keep offline SQLite tests as the default.
- Add explicit opt-in PostgreSQL integration verification using a separate disposable database.
