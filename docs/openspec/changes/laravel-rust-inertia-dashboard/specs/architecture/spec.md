## ADDED Requirements

### Requirement: React dashboard parity through Inertia
Kata SHALL provide the existing dashboard workflows as React pages rendered by Inertia from the Laravel Rust application, including feature intake, OpenSpec selection, graph execution, inspector tabs, recovery, flow editing, run history, approvals/handoffs, outcome, spec progress, and live output.

#### Scenario: Operator completes a feature flow in the browser
- **WHEN** an operator selects a project and OpenSpec requirements, starts a run, watches the graph, inspects evidence, and approves a handoff
- **THEN** the Inertia dashboard supports every action and displays current status/evidence from the Rust API on the same origin

#### Scenario: History and outcome views remain complete
- **WHEN** an operator checks run history, lineage/chain, outcome requirements, changed file diffs, spec progress, or deletes finished runs
- **THEN** the Rust Inertia UI provides the same information and controls without standalone frontend server routes

#### Scenario: Dashboard verification runs offline
- **WHEN** Kata runs the configured dashboard checks with networking disabled
- **THEN** the frontend builds from the dependencies declared in `laravel-rust/package.json` and locked in `laravel-rust/package-lock.json`, using dependencies already installed in the check image
