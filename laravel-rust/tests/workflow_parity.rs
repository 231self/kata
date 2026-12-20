use app::workflows::{MAX_REPAIR_VISITS, Run, RunStore, Status, load_run, save_run};
use serde_json::json;

fn feature_run(id: &str) -> Run {
    Run::new(id, "feature", "base-1").with_inputs(json!({
        "requirements": ["spec-a", "spec-b"],
        "clean_workspace": true,
        "github_repo": "231self/kata"
    }))
}

fn bugfix_run(id: &str) -> Run {
    Run::new(id, "bugfix", "base-1").with_inputs(json!({
        "requirements": ["fix-a"],
        "parent_run": "parent-1",
        "test_path": "tests/test_regression.py",
        "clean_workspace": true,
        "github_repo": "231self/kata"
    }))
}

fn prepared(mut run: Run) -> Run {
    run.plan_specs(&["spec-a".into()]);
    assert!(run.record_implementation("commit-1", &["laravel-rust/src/lib.rs".into()]));
    run
}

fn repair_evidence(stage: &str, failure: &serde_json::Value) -> serde_json::Value {
    json!({
        "check": stage,
        "failure_evidence": failure,
        "resolution": "changed the affected implementation",
        "changed_paths": ["laravel-rust/src/workflows/mod.rs"]
    })
}

#[test]
fn stages_are_input_driven_and_failures_route_to_repair() {
    let mut missing = Run::new("r", "feature", "base-1");
    assert!(!missing.execute(true, &[true, true]));
    assert_eq!(missing.status, Status::WaitingRepair);
    assert_eq!(missing.steps.last().unwrap().name, "intake");
    assert_eq!(missing.steps.last().unwrap().status, "failed");

    let mut unplanned = prepared(feature_run("r2"));
    unplanned.planned_specs = vec!["not-a-requirement".into()];
    assert!(!unplanned.execute(true, &[true, true]));
    assert_eq!(unplanned.status, Status::WaitingRepair);
    assert_eq!(unplanned.steps.last().unwrap().name, "planning");

    let mut missing_impl = feature_run("r3");
    missing_impl.plan_specs(&["spec-a".into()]);
    assert!(!missing_impl.execute(true, &[true, true]));
    assert_eq!(missing_impl.status, Status::WaitingRepair);
    assert_eq!(missing_impl.steps.last().unwrap().name, "implementation");
    assert!(!missing_impl.outcome_ready);
}

#[test]
fn failed_checks_route_to_repair_and_require_a_real_rerun() {
    let mut run = prepared(feature_run("r"));
    assert!(!run.execute(false, &[true, true]));
    assert_eq!(run.status, Status::WaitingRepair);
    assert!(!run.outcome_ready);
    let blocker = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap();
    let failure = blocker["evidence"].clone();
    let budget_before = run.repair_budget;

    assert!(!run.repair(json!({
        "check": "independent_reviews",
        "failure_evidence": failure,
        "resolution": "wrong stage",
        "changed_paths": ["a.rs"]
    })));
    assert!(!run.repair(json!({
        "check": "checks",
        "failure_evidence": {"stage": "checks", "passed": true},
        "resolution": "wrong failure",
        "changed_paths": ["a.rs"]
    })));
    assert!(!run.repair(json!({
        "check": "checks",
        "failure_evidence": failure,
        "resolution": "fixed without changing files"
    })));
    assert!(run.repair(repair_evidence("checks", &failure)));
    assert_eq!(run.repair_budget, budget_before - 1);
    assert_eq!(run.status, Status::Running);
    assert!(!run.outcome_ready);
    assert!(
        run.artifacts
            .iter()
            .any(|a| a["type"] == "repair_evidence" && a["verified"] == false)
    );
}

#[test]
fn successful_rerun_resolves_blockers_and_creates_approval_gated_outcome() {
    let mut run = prepared(feature_run("r"));
    assert!(!run.execute(false, &[true, true]));
    let failure = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
    assert!(run.repair(repair_evidence("checks", &failure)));
    assert!(!run.execute(false, &[true, true]));
    // a failed rerun creates a new blocker; it never accepts the supplied repair evidence as proof
    let blocker = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap();
    let failure = blocker["evidence"].clone();
    assert!(run.repair(repair_evidence("checks", &failure)));
    assert!(run.execute(true, &[true, true]));
    assert_eq!(run.status, Status::WaitingApproval);
    assert!(run.outcome_ready);
    assert!(
        run.artifacts
            .iter()
            .filter(|a| a["type"] == "blocker")
            .all(|a| a["status"] == "resolved")
    );
    assert_eq!(
        run.artifacts.iter().rev().find(|a| a["type"] == "outcome").unwrap()["status"],
        "awaiting_approval"
    );
}

#[test]
fn reviews_handle_invalid_evidence_blocks_and_disagreement() {
    let mut invalid = prepared(feature_run("invalid"));
    assert!(!invalid.execute(true, &[true]));
    assert_eq!(invalid.status, Status::WaitingRepair);
    let blocker = invalid.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap();
    assert_eq!(blocker["evidence"]["error"], "review_evidence_invalid");

    let mut blocked = prepared(feature_run("blocked"));
    assert!(!blocked.execute(true, &[false, false]));
    assert_eq!(blocked.status, Status::WaitingRepair);
    let failure = blocked.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
    assert!(blocked.repair(repair_evidence("independent_reviews", &failure)));
    assert!(blocked.execute(true, &[true, true]));

    let mut disagree = prepared(feature_run("disagree"));
    assert!(!disagree.execute(true, &[true, false]));
    assert_eq!(disagree.status, Status::WaitingDecision);
    assert!(disagree.resolve_disagreement("repair"));
    assert_eq!(disagree.status, Status::WaitingRepair);
    assert!(
        disagree
            .artifacts
            .iter()
            .any(|a| a["type"] == "blocker" && a["evidence"]["error"] == "reviewers_disagreed")
    );
}

#[test]
fn approval_handoff_and_spec_progress_are_strictly_controlled() {
    let mut run = prepared(feature_run("r"));
    assert!(run.approve("base-1"));
    assert!(run.approve("base-1"));
    assert_eq!(run.approvals.len(), 1);
    assert!(run.execute(true, &[true, true]));
    assert_eq!(run.status, Status::WaitingApproval);
    assert!(!run.handoff("merge", &["spec-a".into()]));
    assert!(run.artifacts.iter().rev().find(|a| a["type"] == "outcome").unwrap()["status"] == "awaiting_approval");
    assert!(!run.approve("stale"));
    assert!(run.approve("base-1"));
    let approvals = run.approvals.len();
    assert!(!run.handoff("merge", &["not-planned".into()]));
    assert!(!run.handoff("unknown", &["spec-a".into()]));
    assert!(run.spec_progress.is_empty());
    assert!(run.handoff("create-pr", &["spec-a".into()]));
    assert_eq!(run.spec_progress, vec!["spec-a"]);
    assert_eq!(run.status, Status::Completed);
    assert!(run.approvals.len() == approvals);
    assert!(!run.handoff("create-pr", &["spec-a".into()]));
    assert!(!run.handoff("create-pr", &["spec-b".into()]));
}

#[test]
fn handoffs_use_kind_specific_rules() {
    let mut bug = prepared(bugfix_run("b"));
    bug.plan_specs(&["fix-a".into()]);
    assert!(bug.execute(true, &[true, true]));
    assert!(bug.approve("base-1"));
    assert!(!bug.handoff("archive", &["fix-a".into()]));
    assert!(bug.handoff("merge", &["fix-a".into()]));
    let mut no_repo = prepared(feature_run("n"));
    no_repo.inputs["github_repo"] = json!("");
    assert!(no_repo.execute(true, &[true, true]));
    assert!(no_repo.approve("base-1"));
    assert!(!no_repo.handoff("create-pr", &["spec-a".into()]));
}

#[test]
fn repair_budget_exhaustion_and_god_mode_recovery_are_explicit() {
    let mut run = prepared(feature_run("r"));
    for attempt in 0..MAX_REPAIR_VISITS {
        assert!(!run.execute(false, &[true, true]));
        let failure = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
        let evidence = if attempt >= 3 {
            json!({
                "check": "checks",
                "failure_evidence": failure,
                "resolution": "root cause fixed",
                "changed_paths": ["src/lib.rs"],
                "root_cause": "stage did not rerun after repair"
            })
        } else {
            repair_evidence("checks", &failure)
        };
        if attempt < 3 {
            assert!(run.repair(evidence), "attempt {attempt}");
        } else {
            assert!(run.repair(evidence), "attempt {attempt}");
        }
    }
    assert_eq!(run.status, Status::Running);
    assert!(!run.execute(false, &[true, true]));
    assert_eq!(run.status, Status::Failed);
    assert_eq!(run.repair_budget, 0);
    run.god_mode();
    assert_eq!(run.god_attempts, 1);
    assert_eq!(run.status, Status::WaitingRepair);
    assert_eq!(run.repair_budget, MAX_REPAIR_VISITS);
    assert!(run.events.iter().any(|e| e.kind == "god_mode_recovery_started"));

    let failure = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
    assert!(run.repair(json!({
        "check": "checks",
        "failure_evidence": failure,
        "resolution": "root cause fixed after recovery",
        "changed_paths": ["src/lib.rs"],
        "root_cause": "stage did not rerun after repair"
    })));
    assert!(!run.execute(false, &[true, true]));
    while run.status == Status::WaitingRepair {
        let failure = run.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
        let evidence = json!({
            "check": "checks",
            "failure_evidence": failure,
            "resolution": "root cause fixed",
            "changed_paths": ["src/lib.rs"],
            "root_cause": "same failure"
        });
        if run.repair(evidence) {
            assert!(!run.execute(false, &[true, true]));
        } else {
            break;
        }
    }
    assert_eq!(run.status, Status::Failed);
    run.god_mode();
    assert_eq!(run.status, Status::Stopped);
    assert!(run.events.iter().any(|e| e.kind == "god_mode_stopped"));
}

#[test]
fn no_progress_and_deleted_runs_stop_mutations() {
    let mut run = prepared(feature_run("r"));
    assert!(run.progress(false));
    assert!(run.progress(false));
    assert!(!run.progress(false));
    assert_eq!(run.status, Status::Stopped);
    run.delete();
    let event_count = run.events.len();
    assert_eq!(run.status, Status::Deleted);
    run.plan_specs(&["spec-a".into()]);
    assert!(!run.record_implementation("commit-2", &["x.rs".into()]));
    assert!(run.repair(json!({"check":"checks"})) == false);
    assert_eq!(run.events.len(), event_count);
}

#[test]
fn continuations_clear_decisions_and_preserve_inspectable_history() {
    let mut parent = prepared(feature_run("parent"));
    parent.execute(false, &[true, true]);
    let failure = parent.artifacts.iter().rev().find(|a| a["type"] == "blocker").unwrap()["evidence"].clone();
    parent.repair(repair_evidence("checks", &failure));
    parent.execute(true, &[true, true]);
    parent.approve("base-1");
    parent.handoff("create-pr", &["spec-a".into()]);
    assert_eq!(parent.status, Status::Completed);
    assert!(std::panic::catch_unwind(|| parent.continuation("child")).is_err());

    let mut failed = prepared(feature_run("failed-parent"));
    failed.execute(true, &[true, true]);
    failed.approve("base-1");
    failed.status = Status::Failed;
    let parent_events = failed.events.clone();
    let child = failed.continuation("child");
    assert_eq!(child.lineage, vec!["failed-parent"]);
    assert!(child.approvals.is_empty());
    assert!(child.spec_progress.is_empty());
    assert!(child.handoff.is_none());
    assert!(!child.outcome_ready && !child.outcome_approved);
    assert!(child.artifacts.iter().all(|a| a["type"] != "outcome"));
    assert!(child.steps.iter().all(|s| s.status.starts_with("lineage:")));
    assert_eq!(
        child
            .events
            .iter()
            .take(parent_events.len())
            .map(|e| e.sequence)
            .collect::<Vec<_>>(),
        parent_events.iter().map(|e| e.sequence).collect::<Vec<_>>()
    );
    assert!(child.events.last().unwrap().sequence > parent_events.last().unwrap().sequence);

    let mut live = prepared(feature_run("live"));
    assert!(live.execute(true, &[true, true]));
    live.approve("base-1");
    live.handoff("create-pr", &["spec-a".into()]);
    assert!(std::panic::catch_unwind(|| live.continuation("c2")).is_err());
}

#[test]
fn store_persists_every_lifecycle_transition_across_restart() {
    let dir = std::env::temp_dir().join(format!("workflow-transactions-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let store = RunStore::new(&dir);
    let mut stored = store.create(prepared(feature_run("stored"))).unwrap();
    stored.plan_specs(&["spec-a".into()]);
    assert!(stored.execute(true, &[true, true]));
    assert_eq!(stored.status, Status::WaitingApproval);
    assert!(RunStore::new(&dir).inspect("stored").unwrap().outcome_ready);
    assert!(stored.approve("base-1"));
    let after_approve = RunStore::new(&dir).inspect("stored").unwrap();
    assert!(after_approve.outcome_approved);
    assert!(stored.handoff("create-pr", &["spec-a".into()]));
    assert_eq!(stored.spec_progress, vec!["spec-a"]);
    assert_eq!(RunStore::new(&dir).inspect("stored").unwrap().status, Status::Completed);

    // A run created by the store commits direct lifecycle mutations automatically.
    let mut direct = prepared(feature_run("direct"));
    direct.plan_specs(&["spec-a".into()]);
    let mut stored_direct = store.create(direct).unwrap();
    assert!(!stored_direct.execute(false, &[true, true]));
    assert_eq!(
        RunStore::new(&dir).inspect("direct").unwrap().status,
        Status::WaitingRepair
    );
    let _ = std::fs::remove_dir_all(dir);
}

#[test]
fn snapshot_round_trip_preserves_lineage_artifacts_and_events() {
    let mut run = prepared(feature_run("snapshot"));
    assert!(!run.execute(false, &[true, true]));
    let path = std::env::temp_dir().join(format!("workflow-{}.json", std::process::id()));
    save_run(&path, &run).unwrap();
    let restored = load_run(&path).unwrap();
    std::fs::remove_file(path).unwrap();
    assert_eq!(restored.id, run.id);
    assert_eq!(restored.events.len(), run.events.len());
    assert_eq!(restored.artifacts.len(), run.artifacts.len());
    assert_eq!(restored.steps.len(), run.steps.len());
}

#[test]
fn store_continuation_is_idempotent_and_preserves_parent_history() {
    let dir = std::env::temp_dir().join(format!("workflow-recovery-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let store = RunStore::new(&dir);
    let mut parent = prepared(feature_run("parent"));
    parent.approvals.push("base-1".into());
    parent.spec_progress.push("spec-a".into());
    parent.status = Status::Failed;
    store.create(parent).unwrap();
    let child = store.continue_run("parent", "child").unwrap();
    assert!(child.approvals.is_empty());
    assert!(child.spec_progress.is_empty());
    assert_eq!(child.lineage, vec!["parent"]);
    let again = store.continue_run("parent", "child").unwrap();
    assert_eq!(again.id, child.id);
    assert_eq!(again.lineage, vec!["parent"]);
    let _ = std::fs::remove_dir_all(dir);
}
