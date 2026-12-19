## ADDED Requirements

### Requirement: Workflow graph execution resumes without repeating completed effects
Kata SHALL execute validated graphs in Laravel Rust with deterministic branch joins, step budgets, stop handling, durable replay, and idempotent effects.

#### Scenario: Feature run reaches a gate and resumes
- **WHEN** a workflow pauses at a gate or is restarted before completion
- **THEN** the engine resumes the saved step, preserves ordering, honors stop and step budgets, and does not repeat completed effects

### Requirement: Review and repair routing preserve candidate-bound evidence
Kata SHALL route check and review results, blocker ledgers, bounded repairs, and God mode recovery through the Rust workflow engine.

#### Scenario: Review and recovery rules match
- **WHEN** checks or reviews fail, reviewers disagree, review evidence is invalid, or God mode continues a failed run
- **THEN** repair routing, blocker ledgers, budgets, partial evidence rules, stuck escalation, and no-progress stops behave like the current system

### Requirement: Feature, Bugfix, and demo actions use the Rust workflow graph
Kata SHALL execute the feature, Bugfix, and demo action definitions through the engine with the appropriate intake, plan, implementation, check, and review adapters.

#### Scenario: Each mode reaches its defined gate
- **WHEN** deterministic fixtures execute each workflow mode
- **THEN** they exercise the mode-specific actions and expose the expected evidence or failure state without performing a production handoff
