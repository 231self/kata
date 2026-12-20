pub mod demo;
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};

pub const MAX_REPAIR_VISITS: u32 = 6;
pub const MAX_GOD_ATTEMPTS: u32 = 3;
pub const MAX_NO_PROGRESS: u32 = 3;

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Running,
    WaitingRepair,
    WaitingDecision,
    WaitingApproval,
    Failed,
    Stopped,
    Completed,
    Deleted,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Step {
    pub name: String,
    pub status: String,
    pub evidence: Value,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Event {
    pub sequence: u64,
    pub kind: String,
    pub data: Value,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Implementation {
    pub commit: String,
    pub changed_paths: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Run {
    pub id: String,
    pub kind: String,
    pub status: Status,
    pub baseline: String,
    #[serde(default)]
    pub inputs: Value,
    #[serde(default)]
    pub implementation: Option<Implementation>,
    pub steps: Vec<Step>,
    pub events: Vec<Event>,
    pub artifacts: Vec<Value>,
    pub lineage: Vec<String>,
    pub repair_budget: u32,
    pub approvals: Vec<String>,
    pub spec_progress: Vec<String>,
    pub handoff: Option<String>,
    #[serde(default)]
    pub planned_specs: Vec<String>,
    #[serde(default)]
    pub god_mode: bool,
    #[serde(default)]
    pub god_attempts: u32,
    #[serde(default)]
    pub god_last_failure: Option<String>,
    #[serde(default)]
    pub no_progress: u32,
    #[serde(default)]
    pub outcome_ready: bool,
    #[serde(default)]
    pub outcome_approved: bool,
    #[serde(default)]
    pub approved_outcome: Option<u64>,
    #[serde(default)]
    pub approved_outcome_id: Option<String>,
    #[serde(default)]
    pub outcome_id: Option<String>,
    #[serde(default)]
    pub last_failure: Option<String>,
    #[serde(skip)]
    persistence_root: Option<PathBuf>,
}

impl Run {
    pub fn new(id: impl Into<String>, kind: impl Into<String>, baseline: impl Into<String>) -> Self {
        let mut run = Self {
            id: id.into(),
            kind: kind.into(),
            status: Status::Running,
            baseline: baseline.into(),
            inputs: Value::Null,
            implementation: None,
            steps: vec![],
            events: vec![],
            artifacts: vec![],
            lineage: vec![],
            repair_budget: MAX_REPAIR_VISITS,
            approvals: vec![],
            spec_progress: vec![],
            handoff: None,
            planned_specs: vec![],
            god_mode: false,
            god_attempts: 0,
            god_last_failure: None,
            no_progress: 0,
            outcome_ready: false,
            outcome_approved: false,
            approved_outcome: None,
            approved_outcome_id: None,
            outcome_id: None,
            last_failure: None,
            persistence_root: None,
        };
        run.event("started", Value::Null);
        run
    }

    pub fn with_inputs(mut self, inputs: Value) -> Self {
        self.inputs = inputs;
        self
    }

    pub fn with_requirements(self, requirements: &[&str]) -> Self {
        self.with_inputs(json!({ "requirements": requirements }))
    }

    fn event(&mut self, kind: &str, data: Value) {
        let sequence = self.events.iter().map(|e| e.sequence).max().unwrap_or(0) + 1;
        self.events.push(Event {
            sequence,
            kind: kind.into(),
            data,
        });
    }

    fn persist(&self) {
        if let Some(root) = &self.persistence_root {
            let _ = save_run(run_path(root, &self.id), self);
        }
    }

    fn requirements(&self) -> Option<Vec<String>> {
        let items = self.inputs.get("requirements")?.as_array()?;
        if items.is_empty() {
            return None;
        }
        let mut result = Vec::new();
        for item in items {
            let value = item.as_str()?;
            if value.trim().is_empty() {
                return None;
            }
            result.push(value.to_string());
        }
        Some(result)
    }

    fn intake_valid(&self) -> bool {
        if !matches!(self.kind.as_str(), "feature" | "bugfix" | "demo")
            || self.id.trim().is_empty()
            || self.baseline.trim().is_empty()
            || self.requirements().is_none()
        {
            return false;
        }
        if self.kind == "bugfix" {
            let keys = ["parent_run", "test_path"];
            if keys.iter().any(|key| {
                self.inputs
                    .get(*key)
                    .and_then(Value::as_str)
                    .is_none_or(|value| value.trim().is_empty())
            }) {
                return false;
            }
        }
        true
    }

    fn planning_valid(&self, requirements: &[String]) -> bool {
        if self.planned_specs.is_empty() {
            return false;
        }
        let unique: BTreeSet<&String> = self.planned_specs.iter().collect();
        unique.len() == self.planned_specs.len()
            && self
                .planned_specs
                .iter()
                .all(|spec| !spec.trim().is_empty() && requirements.contains(spec))
    }

    fn implementation_valid(&self) -> bool {
        self.implementation.as_ref().is_some_and(|evidence| {
            !evidence.commit.trim().is_empty()
                && evidence.commit != self.baseline
                && !evidence.changed_paths.is_empty()
                && evidence
                    .changed_paths
                    .iter()
                    .all(|path| !path.trim().is_empty())
        })
    }

    fn fail_stage(&mut self, stage: &str, evidence: Value) {
        self.steps.push(Step {
            name: stage.into(),
            status: "failed".into(),
            evidence: evidence.clone(),
        });
        self.event(stage, json!({ "passed": false, "evidence": evidence }));
        let attempts = self
            .artifacts
            .iter()
            .filter(|artifact| {
                artifact.get("type").and_then(Value::as_str) == Some("blocker")
                    && artifact.get("stage").and_then(Value::as_str) == Some(stage)
            })
            .count() as u32;
        self.artifacts.push(json!({
            "type": "blocker",
            "stage": stage,
            "check": stage,
            "evidence": evidence,
            "status": "open",
            "attempts": attempts,
        }));
        let signature = format!("{}:{}", stage, evidence);
        self.last_failure = Some(signature);
        self.event(
            "repair_required",
            json!({ "stage": stage, "evidence": evidence, "repair_budget": self.repair_budget }),
        );
        if self.repair_budget == 0 {
            self.status = Status::Failed;
            self.event("repair_budget_exhausted", Value::Null);
        } else {
            self.status = Status::WaitingRepair;
        }
    }

    pub fn wait_for_approval(&mut self) {
        if self.status == Status::Running {
            self.status = Status::WaitingApproval;
            self.event("approval_requested", Value::Null);
            self.persist();
        }
    }

    pub fn record_implementation(&mut self, commit: &str, changed_paths: &[String]) -> bool {
        let valid = !commit.trim().is_empty()
            && commit != self.baseline
            && !changed_paths.is_empty()
            && changed_paths.iter().all(|path| !path.trim().is_empty());
        if !valid || self.status == Status::Deleted {
            return false;
        }
        self.implementation = Some(Implementation {
            commit: commit.into(),
            changed_paths: changed_paths.to_vec(),
        });
        self.event(
            "implementation_recorded",
            json!({ "commit": commit, "changed_paths": changed_paths }),
        );
        self.persist();
        true
    }

    pub fn plan_specs(&mut self, specs: &[String]) {
        if self.status == Status::Deleted {
            return;
        }
        self.planned_specs = specs
            .iter()
            .filter(|spec| !spec.trim().is_empty())
            .cloned()
            .collect();
        self.event(
            "planned",
            json!({ "planned_specs": self.planned_specs }),
        );
        self.persist();
    }

    pub fn execute(&mut self, checks_pass: bool, reviews: &[bool]) -> bool {
        let result = self.execute_inner(checks_pass, reviews);
        self.persist();
        result
    }

    fn execute_inner(&mut self, checks_pass: bool, reviews: &[bool]) -> bool {
        if self.status != Status::Running || self.outcome_ready || self.outcome_approved {
            return false;
        }
        if !self.intake_valid() {
            self.fail_stage(
                "intake",
                json!({ "stage": "intake", "error": "invalid_inputs", "kind": self.kind }),
            );
            return false;
        }
        let requirements = self.requirements().unwrap_or_default();
        self.steps.push(Step {
            name: "intake".into(),
            status: "completed".into(),
            evidence: json!({
                "run_id": self.id,
                "kind": self.kind,
                "baseline": self.baseline,
                "requirements": requirements,
            }),
        });
        self.event("intake", json!({ "passed": true }));

        if !self.planning_valid(&requirements) {
            self.fail_stage(
                "planning",
                json!({
                    "stage": "planning",
                    "planned_specs": self.planned_specs,
                    "requirements": requirements,
                }),
            );
            return false;
        }
        self.steps.push(Step {
            name: "planning".into(),
            status: "completed".into(),
            evidence: json!({
                "planned_specs": self.planned_specs,
                "requirements": requirements,
            }),
        });
        self.event("planning", json!({ "passed": true }));

        if !self.implementation_valid() {
            self.fail_stage(
                "implementation",
                json!({
                    "stage": "implementation",
                    "error": "missing_or_invalid_implementation_evidence",
                    "baseline": self.baseline,
                }),
            );
            return false;
        }
        self.steps.push(Step {
            name: "implementation".into(),
            status: "completed".into(),
            evidence: json!({
                "implementation": self.implementation,
                "planned_specs": self.planned_specs,
            }),
        });
        self.event("implementation", json!({ "passed": true }));

        if !checks_pass {
            self.fail_stage(
                "checks",
                json!({ "stage": "checks", "passed": false }),
            );
            return false;
        }
        self.steps.push(Step {
            name: "checks".into(),
            status: "completed".into(),
            evidence: json!({ "passed": true }),
        });
        self.event("checks", json!({ "passed": true }));

        if reviews.len() != 2 {
            self.fail_stage(
                "independent_reviews",
                json!({
                    "stage": "independent_reviews",
                    "error": "review_evidence_invalid",
                    "review_count": reviews.len(),
                    "reviews": reviews,
                }),
            );
            return false;
        }
        if reviews[0] != reviews[1] {
            self.steps.push(Step {
                name: "independent_reviews".into(),
                status: "needs_decision".into(),
                evidence: json!({ "reviews": reviews }),
            });
            self.artifacts.push(json!({
                "type": "needs_decision",
                "stage": "independent_reviews",
                "reviews": reviews,
                "status": "open",
            }));
            self.status = Status::WaitingDecision;
            self.event("needs_decision", json!({ "reviews": reviews }));
            return false;
        }
        if !reviews[0] {
            self.fail_stage(
                "independent_reviews",
                json!({
                    "stage": "independent_reviews",
                    "passed": false,
                    "reviews": reviews,
                }),
            );
            return false;
        }
        self.steps.push(Step {
            name: "independent_reviews".into(),
            status: "completed".into(),
            evidence: json!({ "reviews": reviews }),
        });
        self.event("independent_reviews", json!({ "passed": true }));

        for artifact in &mut self.artifacts {
            if artifact.get("type").and_then(Value::as_str) == Some("blocker")
                && matches!(
                    artifact.get("status").and_then(Value::as_str),
                    Some("open" | "repair_attempted")
                )
            {
                artifact["status"] = Value::String("resolved".into());
                artifact["resolution_verified_by"] = Value::String("rerun".into());
            }
            if artifact.get("type").and_then(Value::as_str) == Some("needs_decision") {
                artifact["status"] = Value::String("resolved".into());
            }
        }
        self.event("blockers_resolved", Value::Null);

        let outcome_id = format!("{}:{}", self.id, self.events.len() + 1);
        self.outcome_ready = true;
        self.outcome_approved = false;
        self.approved_outcome = None;
        self.approved_outcome_id = None;
        self.outcome_id = Some(outcome_id.clone());
        self.artifacts.push(json!({
            "type": "outcome",
            "status": "awaiting_approval",
            "baseline": self.baseline,
            "id": outcome_id,
        }));
        self.status = Status::WaitingApproval;
        self.event("outcome", json!({ "outcome_id": outcome_id }));
        true
    }

    pub fn resolve_disagreement(&mut self, decision: &str) -> bool {
        let result = if self.status == Status::WaitingDecision && decision == "repair" {
            let reviews = self
                .artifacts
                .iter()
                .rev()
                .find(|a| a.get("type").and_then(Value::as_str) == Some("needs_decision"))
                .and_then(|a| a.get("reviews"))
                .cloned()
                .unwrap_or_else(|| json!([]));
            self.fail_stage(
                "independent_reviews",
                json!({
                    "stage": "independent_reviews",
                    "error": "reviewers_disagreed",
                    "reviews": reviews,
                }),
            );
            true
        } else {
            false
        };
        self.persist();
        result
    }

    pub fn repair(&mut self, evidence: Value) -> bool {
        let result = self.repair_inner(evidence);
        self.persist();
        result
    }

    fn repair_inner(&mut self, evidence: Value) -> bool {
        if self.status != Status::WaitingRepair || self.repair_budget == 0 {
            return false;
        }
        let Some(blocker_index) = self.artifacts.iter().rposition(|artifact| {
            artifact.get("type").and_then(Value::as_str) == Some("blocker")
                && artifact.get("status").and_then(Value::as_str) == Some("open")
        }) else {
            return false;
        };
        let stage = self.artifacts[blocker_index]
            .get("stage")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_string();
        let failed_evidence = self.artifacts[blocker_index]
            .get("evidence")
            .cloned()
            .unwrap_or(Value::Null);
        let check = evidence.get("check").and_then(Value::as_str);
        let resolution = evidence.get("resolution").and_then(Value::as_str);
        let changed_paths = evidence.get("changed_paths").and_then(Value::as_array);
        let attempts = self.artifacts[blocker_index]
            .get("attempts")
            .and_then(Value::as_u64)
            .unwrap_or(0);
        let strategy_valid = attempts < 3
            || evidence
                .get("root_cause")
                .and_then(Value::as_str)
                .is_some_and(|value| !value.trim().is_empty());
        let valid = check == Some(stage.as_str())
            && evidence.get("failure_evidence") == Some(&failed_evidence)
            && resolution.is_some_and(|value| !value.trim().is_empty())
            && resolution != Some(failed_evidence.to_string().as_str())
            && changed_paths.is_some_and(|paths| {
                !paths.is_empty()
                    && paths.iter().all(|path| {
                        path.as_str().is_some_and(|value| !value.trim().is_empty())
                    })
            })
            && strategy_valid;
        if !valid {
            self.event("repair_rejected", json!({ "stage": stage, "reason": "invalid_evidence" }));
            return false;
        }
        self.repair_budget -= 1;
        self.artifacts[blocker_index]["status"] = Value::String("repair_attempted".into());
        self.artifacts[blocker_index]["attempts"] = json!(attempts + 1);
        self.artifacts[blocker_index]["resolution"] =
            resolution.map(Value::from).unwrap_or(Value::Null);
        self.artifacts.push(json!({
            "type": "repair_evidence",
            "stage": stage,
            "evidence": evidence,
            "verified": false,
        }));
        self.status = Status::Running;
        self.event(
            "repair",
            json!({
                "stage": stage,
                "attempt": attempts + 1,
                "repair_budget": self.repair_budget,
                "requires_verified_rerun": true,
            }),
        );
        true
    }

    pub fn god_mode(&mut self) {
        if self.status == Status::Deleted || self.god_mode && self.status != Status::Failed {
            return;
        }
        self.god_mode = true;
        if self.status == Status::Failed {
            if self.god_attempts >= MAX_GOD_ATTEMPTS {
                self.status = Status::Stopped;
                self.event("god_mode_stopped", json!({ "reason": "attempt_limit" }));
                self.persist();
                return;
            }
            let signature = self.last_failure.clone();
            if signature.is_some() && self.god_last_failure == signature {
                self.status = Status::Stopped;
                self.event(
                    "god_mode_stopped",
                    json!({ "reason": "same_failure_after_attempt" }),
                );
                self.persist();
                return;
            }
            self.god_last_failure = signature;
            self.god_attempts += 1;
            self.repair_budget = MAX_REPAIR_VISITS;
            self.status = Status::WaitingRepair;
            self.event(
                "god_mode_recovery_started",
                json!({
                    "from": "failed",
                    "attempt": self.god_attempts,
                    "max_attempts": MAX_GOD_ATTEMPTS,
                    "repair_budget": self.repair_budget,
                    "preserved_blocker": self
                        .artifacts
                        .iter()
                        .rev()
                        .find(|a| a.get("type").and_then(Value::as_str) == Some("blocker")),
                    "requires_verified_repair": true,
                }),
            );
        } else {
            self.event(
                "god_mode_enabled",
                json!({ "max_attempts": MAX_GOD_ATTEMPTS, "repair_budget": self.repair_budget }),
            );
        }
        self.persist();
    }

    pub fn progress(&mut self, made_progress: bool) -> bool {
        let result = if self.status == Status::Deleted {
            false
        } else if made_progress {
            self.no_progress = 0;
            self.event("progress", Value::Null);
            true
        } else {
            self.no_progress += 1;
            if self.no_progress >= MAX_NO_PROGRESS {
                self.status = Status::Stopped;
                self.event("no_progress_stop", Value::Null);
                false
            } else {
                true
            }
        };
        self.persist();
        result
    }

    fn handoff_allowed(&self, name: &str) -> bool {
        match self.kind.as_str() {
            "feature" => match name {
                "merge" => {
                    self.inputs.get("clean_workspace").and_then(Value::as_bool) == Some(true)
                }
                "create-pr" => self
                    .inputs
                    .get("github_repo")
                    .and_then(Value::as_str)
                    .is_some_and(|repo| !repo.trim().is_empty()),
                "archive" => true,
                _ => false,
            },
            "bugfix" => match name {
                "merge" => {
                    self.inputs.get("clean_workspace").and_then(Value::as_bool) == Some(true)
                }
                "create-pr" => self
                    .inputs
                    .get("github_repo")
                    .and_then(Value::as_str)
                    .is_some_and(|repo| !repo.trim().is_empty()),
                _ => false,
            },
            "demo" => name == "archive",
            _ => false,
        }
    }

    pub fn handoff(&mut self, name: &str, specs: &[String]) -> bool {
        let result = self.handoff_inner(name, specs);
        self.persist();
        result
    }

    fn handoff_inner(&mut self, name: &str, specs: &[String]) -> bool {
        if self.status != Status::WaitingApproval
            || !self.outcome_ready
            || !self.outcome_approved
            || !self.approvals.contains(&self.baseline)
            || self.approved_outcome != self.outcome_index().map(|index| index as u64)
            || self.outcome_id.is_none()
            || self.approved_outcome_id != self.outcome_id
            || self
                .artifacts
                .iter()
                .rev()
                .find(|artifact| artifact.get("type").and_then(Value::as_str) == Some("outcome"))
                .and_then(|artifact| artifact.get("status"))
                .and_then(Value::as_str)
                != Some("ready")
            || !self.handoff_allowed(name)
            || specs.is_empty()
        {
            return false;
        }
        let requirements = self.requirements().unwrap_or_default();
        let planned: BTreeSet<&String> = self.planned_specs.iter().collect();
        let progress: BTreeSet<&String> = self.spec_progress.iter().collect();
        let unique: BTreeSet<&String> = specs.iter().collect();
        if unique.len() != specs.len()
            || specs.iter().any(|spec| {
                !planned.contains(spec)
                    || !requirements.contains(spec)
                    || progress.contains(spec)
            })
        {
            return false;
        }
        self.handoff = Some(name.into());
        self.spec_progress.extend(specs.iter().cloned());
        self.status = Status::Completed;
        if let Some(artifact) = self
            .artifacts
            .iter_mut()
            .rev()
            .find(|artifact| artifact.get("type").and_then(Value::as_str) == Some("outcome"))
        {
            artifact["status"] = Value::String("handed_off".into());
        }
        self.event("handoff_accepted", json!({ "handoff": name, "specs": specs }));
        self.event("completed", Value::Null);
        true
    }

    pub fn approve(&mut self, baseline: &str) -> bool {
        let result = self.approve_inner(baseline);
        self.persist();
        result
    }

    fn approve_inner(&mut self, baseline: &str) -> bool {
        if self.status == Status::Deleted || self.status == Status::Completed || baseline != self.baseline {
            return false;
        }
        if self.outcome_ready {
            if !matches!(self.status, Status::WaitingApproval | Status::Running) {
                return false;
            }
            if self.outcome_approved
                && self.approved_outcome == self.outcome_index().map(|index| index as u64)
                && self.approved_outcome_id == self.outcome_id
            {
                return true;
            }
            let Some(index) = self.outcome_index() else {
                return false;
            };
            if !self.approvals.contains(&self.baseline) {
                self.approvals.push(self.baseline.clone());
            }
            self.outcome_approved = true;
            self.approved_outcome = Some(index as u64);
            self.approved_outcome_id = self.outcome_id.clone();
            if let Some(artifact) = self
                .artifacts
                .iter_mut()
                .rev()
                .find(|artifact| artifact.get("type").and_then(Value::as_str) == Some("outcome"))
            {
                artifact["status"] = Value::String("ready".into());
            }
            self.event(
                "outcome_approved",
                json!({
                    "artifact_index": index,
                    "outcome_id": self.outcome_id,
                    "baseline": self.baseline,
                }),
            );
            return true;
        }
        if !matches!(self.status, Status::Running | Status::WaitingApproval) {
            return false;
        }
        if self.approvals.contains(&self.baseline) {
            return true;
        }
        self.approvals.push(self.baseline.clone());
        self.event("approved", json!({ "baseline": self.baseline }));
        true
    }

    fn outcome_index(&self) -> Option<usize> {
        self.artifacts
            .iter()
            .rposition(|artifact| artifact.get("type").and_then(Value::as_str) == Some("outcome"))
    }

    pub fn delete(&mut self) {
        if self.status != Status::Deleted {
            self.status = Status::Deleted;
            self.event("deleted", Value::Null);
            self.persist();
        }
    }

    pub fn continuation(&self, id: impl Into<String>) -> Self {
        assert!(
            matches!(self.status, Status::Failed | Status::Stopped),
            "run is not continuable"
        );
        let mut next = self.clone();
        next.id = id.into();
        next.status = Status::Running;
        let offset = next.events.len() as u64;
        next.approvals.clear();
        next.spec_progress.clear();
        next.handoff = None;
        next.outcome_ready = false;
        next.outcome_approved = false;
        next.approved_outcome = None;
        next.approved_outcome_id = None;
        next.outcome_id = None;
        next.repair_budget = MAX_REPAIR_VISITS;
        next.no_progress = 0;
        next.steps
            .iter_mut()
            .for_each(|step| step.status = format!("lineage:{}", step.status));
        next.lineage.push(self.id.clone());
        next.artifacts
            .retain(|artifact| artifact.get("type").and_then(Value::as_str) != Some("outcome"));
        next.event(
            "continued",
            json!({ "parent": self.id, "parent_event_offset": offset }),
        );
        next
    }
}

fn run_path(root: &Path, id: &str) -> PathBuf {
    let name: String = id
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '_'
            }
        })
        .collect();
    root.join(format!("{name}.json"))
}

/// Persist a complete run snapshot atomically so restarts retain inspectable workflow history.
pub fn save_run(path: impl AsRef<Path>, run: &Run) -> std::io::Result<()> {
    let path = path.as_ref();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let temp = path.with_extension(format!("tmp-{}", std::process::id()));
    std::fs::write(&temp, serde_json::to_vec(run).map_err(std::io::Error::other)?)?;
    std::fs::rename(temp, path)
}

pub fn load_run(path: impl AsRef<Path>) -> std::io::Result<Run> {
    serde_json::from_slice(&std::fs::read(path)?).map_err(std::io::Error::other)
}

/// Durable run repository: lifecycle callers persist by run id and can reload after restart.
/// Loaded runs keep their repository root so mutations commit automatically.
pub struct RunStore {
    root: PathBuf,
}

impl RunStore {
    pub fn new(root: impl Into<PathBuf>) -> Self {
        Self { root: root.into() }
    }

    fn path(&self, id: &str) -> PathBuf {
        run_path(&self.root, id)
    }

    pub fn create(&self, mut run: Run) -> std::io::Result<Run> {
        run.persistence_root = Some(self.root.clone());
        save_run(self.path(&run.id), &run)?;
        Ok(run)
    }

    pub fn persist(&self, run: &Run) -> std::io::Result<()> {
        save_run(self.path(&run.id), run)
    }

    fn mutate<T>(&self, id: &str, f: impl FnOnce(&mut Run) -> T) -> std::io::Result<(Run, T)> {
        let mut run = self.inspect(id)?;
        let result = f(&mut run);
        save_run(self.path(&run.id), &run)?;
        Ok((run, result))
    }

    pub fn execute(
        &self,
        id: &str,
        checks_pass: bool,
        reviews: &[bool],
    ) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.execute(checks_pass, reviews))
    }

    pub fn approve(&self, id: &str, baseline: &str) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.approve(baseline))
    }

    pub fn repair(&self, id: &str, evidence: Value) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.repair(evidence))
    }

    pub fn handoff(
        &self,
        id: &str,
        name: &str,
        specs: &[String],
    ) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.handoff(name, specs))
    }

    pub fn god_mode(&self, id: &str) -> std::io::Result<Run> {
        self.mutate(id, Run::god_mode).map(|(run, ())| run)
    }

    pub fn plan_specs(&self, id: &str, specs: &[String]) -> std::io::Result<Run> {
        self.mutate(id, |run| run.plan_specs(specs))
            .map(|(run, ())| run)
    }

    pub fn record_implementation(
        &self,
        id: &str,
        commit: &str,
        changed_paths: &[String],
    ) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.record_implementation(commit, changed_paths))
    }

    pub fn wait_for_approval(&self, id: &str) -> std::io::Result<Run> {
        self.mutate(id, Run::wait_for_approval).map(|(run, ())| run)
    }

    pub fn progress(&self, id: &str, made_progress: bool) -> std::io::Result<(Run, bool)> {
        self.mutate(id, |run| run.progress(made_progress))
    }

    pub fn inspect(&self, id: &str) -> std::io::Result<Run> {
        let mut run = load_run(self.path(id))?;
        run.persistence_root = Some(self.root.clone());
        Ok(run)
    }

    pub fn continue_run(&self, parent: &str, id: impl Into<String>) -> std::io::Result<Run> {
        let id = id.into();
        if let Ok(existing) = self.inspect(&id) {
            if existing.lineage.contains(&parent.to_string()) {
                return Ok(existing);
            }
            return Err(std::io::Error::new(
                std::io::ErrorKind::AlreadyExists,
                "run id already exists",
            ));
        }
        let parent_run = self.inspect(parent)?;
        let mut child = parent_run.continuation(id);
        child.persistence_root = Some(self.root.clone());
        save_run(self.path(&child.id), &child)?;
        Ok(child)
    }

    pub fn delete(&self, id: &str) -> std::io::Result<Run> {
        let mut run = self.inspect(id)?;
        run.delete();
        save_run(self.path(&run.id), &run)?;
        Ok(run)
    }
}
pub mod delivery;
