//! Exercise the compiled server, durable queue and real local handoffs.
mod api;
mod fixture;

use api::{Feature, Supervisor};
use fixture::{CHANGE, Fixture};
use serde_json::json;
use std::fs;

#[test]
fn rejects_invalid_grants_and_incomplete_or_stale_snapshots() {
    let f = Fixture::new();
    let payload = json!(f.payload());
    // Deliberately corrupt the wire body so the server must reject it.
    for (key, value) in [
        ("authorization", json!(null)),
        ("handoff", json!("pr")),
        ("execution", json!("docker")),
    ] {
        let mut body = payload.clone();
        body[key] = value;
        f.api.reject(&body, 422);
    }
    for ids in [json!([1]), json!([2, 1]), json!([1, 1])] {
        let mut body = payload.clone();
        body["openspec"]["requirements"] = ids;
        f.api.reject(&body, 422);
    }
    let mut stale = payload.clone();
    stale["openspec"]["digest"] = json!("invalid");
    f.api.reject(&stale, 409);
    let mut wrong_base = payload;
    wrong_base["expected_base_sha"] = json!("0".repeat(40));
    f.api.reject(&wrong_base, 409);

    assert_eq!(f.git(&["rev-parse", "HEAD"]), f.base);
    assert_eq!(f.git(&["status", "--porcelain"]), "");
}

#[test]
fn queued_stop_prevents_delivery_and_overlapping_grants() {
    let f = Fixture::new();
    let owner = f.start();
    f.api.reject(&f.payload(), 409);
    f.api.stop(&owner);
    f.drain(&[]);

    assert_eq!(f.api.supervisor(&owner).status, "stopped");
    assert_eq!(f.git(&["rev-parse", "HEAD"]), f.base);
}

fn assert_blocked(f: &Fixture, owner: &str) -> Supervisor {
    let parent = f.api.supervisor(owner);
    assert_eq!(parent.status, "failed", "{:?}", parent.error);
    assert!(parent.steps.is_empty());
    assert_eq!(f.git(&["rev-parse", "HEAD"]), f.base);
    parent
}

#[test]
fn refuses_changed_spec_before_dispatch() {
    let f = Fixture::new();
    let owner = f.start();
    let spec = f.repo.join(CHANGE).join("specs/display/spec.md");
    let changed = fs::read_to_string(&spec).unwrap().replace("readable", "unreadable");
    fs::write(spec, changed).unwrap();
    f.drain(&[]);

    assert_blocked(&f, &owner);
}

#[test]
fn refuses_changed_policy_after_dispatch() {
    let f = Fixture::new();
    let owner = f.start();
    f.drain(&["--max-jobs=1"]);
    f.change_project("name", "Changed project");
    f.drain(&[]);

    let parent = assert_blocked(&f, &owner);
    assert!(parent.plan[1].run_id.is_none());
    let child = f.api.feature(parent.plan[0].run_id.as_ref().unwrap());
    assert!(child.approvals.is_empty());
}

fn assert_manual_review(f: &Fixture, id: &str) -> Feature {
    let child = f.api.feature(id);
    assert_eq!(child.status, "waiting_approval");
    assert!(child.supervisor_id.is_none());
    child
}

#[test]
fn ordinary_feature_cannot_inherit_a_grant_or_spoof_the_supervisor() {
    let f = Fixture::new();
    let mut single = f.payload();
    single.openspec.requirements = vec![1];
    let manual = f.api.manual(&single);
    f.drain(&[]);
    let pending = assert_manual_review(&f, &manual.id);
    f.api.reject_approval(&pending, "kata-supervisor:fake");

    let owner = f.start();
    f.drain(&[]);
    let parent = f.api.supervisor(&owner);
    assert_eq!(parent.status, "succeeded", "{:?}", parent.error);
    assert_manual_review(&f, &manual.id);
}

#[test]
fn safety_blocker_stops_without_a_commit() {
    let f = Fixture::new();
    let owner = f.imported("safety-stop");
    f.drain(&[]);

    let parent = assert_blocked(&f, &owner);
    let feature = f.api.feature(parent.plan[0].run_id.as_ref().unwrap());
    assert_eq!(feature.status, "failed");
    assert!(feature.steps.iter().any(|step| step.node_id == "acceptance"));
}

#[test]
fn interrupted_checks_transfer_ownership_once_then_stop() {
    let f = Fixture::new();
    let owner = f.imported("interrupted");
    f.drain(&[]);

    let parent = assert_blocked(&f, &owner);
    let chain = f.api.chain(&owner);
    assert_eq!(chain.runs.len(), 3, "{:?}", parent.error);
    assert_eq!(chain.runs[0].id, owner);
    assert_eq!(parent.plan[0].run_id.as_ref(), Some(&chain.runs[2].id));
    for run in &chain.runs[1..] {
        assert_eq!(f.api.feature(&run.id).status, "failed");
    }
}

fn assert_cancelled(f: &Fixture, child: &str) {
    let feature = f.api.feature(child);
    assert_eq!(feature.status, "stopped");
    assert!(feature.approvals.iter().all(|a| a.status != "approved"));
    assert_eq!(f.git(&["rev-parse", "HEAD"]), f.base);
}

#[test]
fn stopping_active_work_cancels_the_child() {
    let f = Fixture::new();
    let owner = f.imported("stop-active");
    let child = f.intervene(&owner, || f.api.stop(&owner));

    assert_eq!(f.api.supervisor(&owner).status, "stopped");
    assert_cancelled(&f, &child);
}

#[test]
fn switching_branches_at_the_same_sha_invalidates_authority() {
    let f = Fixture::new();
    let owner = f.imported("stop-active");
    let child = f.intervene(&owner, || {
        f.git(&["switch", "-qc", "other"]);
    });

    assert_eq!(f.api.supervisor(&owner).status, "failed");
    assert_cancelled(&f, &child);
}

fn assert_dispatch(f: &Fixture, owner: &str, completed: usize) -> String {
    let parent = f.api.supervisor(owner);
    assert_eq!(parent.status, "running", "{:?}", parent.error);
    assert_eq!(parent.step_count, completed);
    let child = parent.active_child.unwrap();
    assert_eq!(parent.plan[completed].run_id.as_ref(), Some(&child));
    assert_eq!(f.api.feature(&child).status, "queued");
    child
}

fn assert_verified(f: &Fixture, owner: &str, child: &Feature, candidate: &str) {
    assert_eq!(child.supervisor_id.as_deref(), Some(owner));
    assert_eq!(child.status, "succeeded");
    assert_eq!(child.handoff.as_deref(), Some("commit"));
    assert_eq!(child.candidate.as_deref(), Some(candidate));
    assert_eq!(child.checks.len(), 2);
    assert_eq!(
        child.reviews.keys().map(String::as_str).collect::<Vec<_>>(),
        ["acceptance", "maintainability"]
    );
    for receipt in child.checks.iter().chain(child.reviews.values()) {
        assert!(receipt.passed);
        assert_eq!(receipt.candidate, candidate);
    }
    assert_eq!(child.approvals.len(), 1);
    let approval = &child.approvals[0];
    assert_eq!(approval.actor, Some(format!("kata-supervisor:{owner}")));
    assert_eq!(approval.status, "approved");
    assert_eq!(approval.candidate, candidate);
    f.api.reject_approval(child, "operator");
}

#[test]
fn commits_in_order_across_worker_restarts_and_protects_evidence() {
    let f = Fixture::new();
    let owner = f.start();
    f.drain(&["--max-jobs=1"]);
    let first = assert_dispatch(&f, &owner, 0);
    f.drain(&["--max-jobs=1"]);
    let second = assert_dispatch(&f, &owner, 1);
    let progress = f.api.supervisor(&owner);
    assert_eq!(progress.plan[0].run_id.as_ref(), Some(&first));
    assert_eq!(progress.plan[0].commit, Some(f.git(&["rev-parse", "HEAD"])));
    f.api.reject_delete(&first);
    f.drain(&["--concurrency=2"]);

    let parent = f.api.supervisor(&owner);
    assert_eq!(parent.status, "succeeded", "{:?}", parent.error);
    assert_eq!(parent.step_count, 2);
    assert!(parent.active_child.is_none());
    assert_eq!(parent.plan.len(), 2);
    let mut head = &f.base;
    for (index, id) in [first, second].iter().enumerate() {
        let item = &parent.plan[index];
        assert_eq!(item.run_id.as_ref(), Some(id));
        let commit = item.commit.as_ref().unwrap();
        assert_eq!(item.base.as_ref(), Some(head));
        assert_eq!(&f.git(&["rev-parse", &format!("{commit}^")]), head);
        let feature = f.api.feature(id);
        assert_eq!(feature.requirements(), [index as u32 + 1]);
        assert_verified(&f, &owner, &feature, item.candidate.as_ref().unwrap());
        head = commit;
    }
    assert_eq!(parent.commit.as_ref(), Some(head));
    assert_eq!(&f.git(&["rev-parse", "HEAD"]), head);
    assert_eq!(fs::read_to_string(f.repo.join("src/message")).unwrap(), "second\n");
    let tasks = fs::read_to_string(f.repo.join(CHANGE).join("tasks.md")).unwrap();
    assert_eq!(tasks.matches("[x]").count(), 2);
    assert_eq!(f.git(&["status", "--porcelain"]), "");
}

#[test]
fn repair_requires_fresh_checks_and_approval_on_the_new_candidate() {
    let f = Fixture::new();
    let owner = f.imported("supervised");
    f.drain(&[]);

    let parent = f.api.supervisor(&owner);
    assert_eq!(parent.status, "succeeded", "{:?}", parent.error);
    let item = &parent.plan[0];
    let feature = f.api.feature(item.run_id.as_ref().unwrap());
    assert!(feature.steps.iter().any(|step| step.node_id == "repair"));
    assert_eq!(feature.steps.iter().filter(|step| step.node_id == "checks").count(), 2);
    assert_verified(&f, &owner, &feature, item.candidate.as_ref().unwrap());
}

#[test]
#[ignore = "requires jj on PATH"]
fn jj_preserves_dirty_work_then_commits_two_requirements() {
    let f = Fixture::new();
    f.configure_jj();
    let pending = f.repo.join("local-work");
    fs::write(&pending, "uncommitted\n").unwrap();
    f.api.reject(&f.payload(), 409);
    assert_eq!(fs::read_to_string(&pending).unwrap(), "uncommitted\n");
    fs::remove_file(pending).unwrap();
    let owner = f.start();
    f.drain(&[]);

    let parent = f.api.supervisor(&owner);
    assert_eq!(parent.status, "succeeded", "{:?}", parent.error);
    let rev = |id| f.jj(&["log", "--no-graph", "-r", id, "-T", "commit_id"]);
    assert_eq!(Some(rev("@-")), parent.commit);
    assert_eq!(rev("@---"), f.base);
    assert_eq!(f.jj(&["diff", "--summary"]), "");
    assert_eq!(fs::read_to_string(f.repo.join("src/message")).unwrap(), "second\n");
}
