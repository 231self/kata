## 1. Migration and cutover

- [ ] Add backup-first database/work-root migration with identifier preservation, counts, and artifact/reference verification [requirement:1]
- [ ] Test migrated history, approvals, outcomes, spec progress, and representative workflow continuation on SQLite and PostgreSQL [requirement:1]
- [ ] Remove Python backend, standalone frontend server, old dependencies/scripts, and document the single Rust start and operating path [requirement:1]
- [ ] Update CI to build, lint, and test the Rust application plus migration fixtures [requirement:1]
