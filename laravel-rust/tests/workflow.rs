use laravel::testing::prelude::*;
use laravel::workflow::{Run, workflow};
use serde_json::json;

#[derive(laravel::queue::Queueable)]
struct PersistedWorkflow {
    label: String,
}

#[workflow]
impl PersistedWorkflow {
    async fn handle(self, run: &Run) -> laravel::Result<String> {
        run.step("prepare", async move {
            Ok::<_, laravel::Error>(format!("prepared:{}", self.label))
        })
        .await?;
        let decision: String = run.wait_for("approval").await?;
        run.step("finish", async move {
            Ok::<_, laravel::Error>(format!("{decision}:done"))
        })
        .await
    }
}

#[laravel::test]
async fn workflow_persists_and_resumes_from_sqlite(app: Application) {
    let workflow = app
        .workflow(PersistedWorkflow {
            label: "kata".into(),
        })
        .claim("approval")
        .await;
    workflow.assert_waiting_for("approval");
    app.assert_database_has("workflow_runs", json!({ "status": "waiting" }))
        .await;
    workflow.resume("approval", "approved".to_string()).await;
    workflow.assert_completed_with("approved:done");
    app.assert_database_has("workflow_runs", json!({ "status": "completed" }))
        .await;
    app.assert_database_has("workflow_steps", json!({ "name": "finish", "status": "completed" }))
        .await;
}
