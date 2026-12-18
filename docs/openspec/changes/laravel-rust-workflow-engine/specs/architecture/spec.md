## ADDED Requirements

### Requirement: Delivery workflow and run-state parity
Kata SHALL persist and execute feature, Bugfix, and demo workflows in Laravel Rust with OpenSpec intake, planning, implementation, checks, independent reviews, repair budgets, God mode recovery, approvals, handoffs, outcomes, spec progress, artifacts, events, history, deletion, and replay-safe continuations.

#### Scenario: Feature run reaches a gate and resumes
- **WHEN** a feature run waits at an approval, fails actionably, stops, or reaches an outcome
- **THEN** its run, step, event, artifact, approval, and lineage state persists and can be inspected or continued under existing rules

#### Scenario: Review and recovery rules match
- **WHEN** checks or reviews fail, reviewers disagree, review evidence is invalid, or God mode continues a failed run
- **THEN** repair routing, blocker ledgers, budgets, partial evidence rules, stuck escalation, and no-progress stops behave like the current system

#### Scenario: Approval and spec progress stay controlled
- **WHEN** an operator approves an outcome and selects a handoff
- **THEN** approval is recorded only for the current baseline and spec progress is written only through the accepted handoff flow
