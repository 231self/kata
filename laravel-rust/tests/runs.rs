use laravel::db;
use laravel::testing::prelude::*;
use serde_json::json;

#[laravel::test]
async fn run_read_routes_return_persisted_documents(app: Application) {
    if let Ok(url) = std::env::var("KATA_TEST_POSTGRES_URL") {
        let rows = db::query!("SELECT current_database() AS db_name, version() AS engine")
            .select()
            .await
            .unwrap();
        assert!(rows[0].try_get::<String>("engine").unwrap().starts_with("PostgreSQL "));
        let db_name = rows[0].try_get::<String>("db_name").unwrap();
        let prefix = format!("{}_", url.rsplit('/').next().unwrap());
        assert!(
            db_name
                .strip_prefix(&prefix)
                .is_some_and(|n| n.parse::<u32>().is_ok_and(|v| v > 0))
        );
    }
    let id = "00000000-0000-4000-8000-000000000001";
    let created = "2026-12-20T00:00:00Z";
    let payload = json!({
        "id": id,
        "graph_id": "feature-bootstrap",
        "graph_name": "Feature delivery",
        "graph_version": 2,
        "mode": "feature",
        "status": "queued",
        "step_count": 0,
        "created_at": created,
        "updated_at": created,
        "inputs": {"_sdlc_feature": {
            "project": "invoices",
            "runner": "pi",
            "base_sha": "a".repeat(40),
            "spec": {"title": "Export CSV", "brief": "Export", "acceptance": ["Works"]}
        }},
        "events": [],
        "artifacts": [],
        "approvals": [],
        "chain": [id]
    });
    let raw = payload.to_string();
    db::query!(
        "INSERT INTO kata_runs (id, created_at, updated_at, payload) VALUES ({id}, {created}, {created}, {raw})"
    )
    .insert()
    .await
    .unwrap();

    app.get("/api/runs").await.assert_ok().assert_json(json!([{
        "id": id,
        "graph_id": "feature-bootstrap",
        "graph_name": "Feature delivery",
        "graph_version": 2,
        "mode": "feature",
        "status": "queued",
        "step_count": 0,
        "created_at": created,
        "updated_at": created
    }]));
    app.get("/api/runs/history?limit=5")
        .await
        .assert_ok()
        .assert_json(json!([{
            "id": id,
            "graph_id": "feature-bootstrap",
            "graph_name": "Feature delivery",
            "graph_version": 2,
            "mode": "feature",
            "status": "queued",
            "step_count": 0,
            "created_at": created,
            "updated_at": created,
            "error": null,
            "project": {"id": "invoices", "name": "invoices"},
            "title": "Export CSV",
            "run_title": null,
            "runner": "pi",
            "planner_model": null,
            "node_models": {},
            "base_sha": "a".repeat(40),
            "acceptance_count": 1,
            "openspec_change": null,
            "lineage": null,
            "handoff": null,
            "approvals": [],
            "artifact_count": 0,
            "god_mode": false,
            "god_attempts": 0
        }]));
    app.get(&format!("/api/runs/{id}")).await.assert_ok();
    app.get(&format!("/api/runs/{id}/chain"))
        .await
        .assert_ok()
        .assert_json(json!({
            "root": id,
            "runs": [{
                "id": id,
                "graph_id": "feature-bootstrap",
                "graph_name": "Feature delivery",
                "graph_version": 2,
                "mode": "feature",
                "status": "queued",
                "step_count": 0,
                "created_at": created,
                "updated_at": created
            }]
        }));
    app.get(&format!("/api/runs/{id}/events"))
        .await
        .assert_ok()
        .assert_json(json!([]));
    app.get(&format!("/api/runs/{id}/artifacts"))
        .await
        .assert_ok()
        .assert_json(json!([]));
    app.get(&format!("/api/runs/{id}/approvals"))
        .await
        .assert_ok()
        .assert_json(json!([]));
    app.get(&format!("/api/runs/{id}/feedback"))
        .await
        .assert_ok()
        .assert_json(json!([]));
    app.get(&format!("/api/runs/{id}/outcome")).await.assert_status(404);
    app.get("/api/runs/unknown").await.assert_status(404);
    app.get("/api/runs?limit=0").await.assert_status(422);
}
