## 1. Inertia React pages

- [ ] Create Inertia layout and pages for intake, OpenSpec import/selection, project/workspace/model configuration, and flow editor [requirement:1]
- [ ] Port graph canvas, execution inspector tabs, artifacts/approvals, live output, recovery forms, and approval handoff controls [requirement:1]
- [ ] Port run history drawer, lineage/chain tab, outcome requirements/file diffs, spec-progress display, and deletion controls [requirement:1]
- [ ] Extend the configured Playwright browser check to run a complete same-origin workflow against the compiled Rust app and disposable SQLite: project and OpenSpec selection, run start, graph status, evidence, history, chain, recovery controls, approval/handoff, outcome, spec progress, downloads, deletion, and visible error states [requirement:1]
- [ ] Remove or replace source-string dashboard tests that can pass while HTTP routes are missing; browser tests must not intercept API requests or mock responses, and the configured browser check must fail if no real workflow test runs [requirement:1]
- [ ] Verify the frontend build using check-image dependencies from the committed npm lockfile, with networking disabled [requirement:1]
