use laravel::event::Event;
use laravel::testing::prelude::*;
use laravel::workflow::{Run, workflow};
use serde_json::json;

#[derive(Event)]
#[event(broadcast(private = "workflow.{label}"))]
struct WorkflowFinished {
    pub label: String,
    pub result: String,
}

#[derive(laravel::queue::Queueable)]
struct PersistedWorkflow {
    label: String,
}

#[workflow]
impl PersistedWorkflow {
    async fn handle(self, run: &Run) -> laravel::Result<String> {
        let label = self.label;
        let prepared = label.clone();
        run.step("prepare", async move {
            Ok::<_, laravel::Error>(format!("prepared:{prepared}"))
        })
        .await?;
        let decision: String = run.wait_for("approval").await?;
        run.step("finish", async move {
            let result = format!("{decision}:done");
            WorkflowFinished {
                label,
                result: result.clone(),
            }
            .dispatch()
            .await?;
            Ok::<_, laravel::Error>(result)
        })
        .await
    }
}

#[laravel::test]
async fn workflow_persists_and_broadcasts_only_after_resume(app: Application) {
    let broadcasts = laravel::broadcast::fake();
    let workflow = app
        .workflow(PersistedWorkflow { label: "kata".into() })
        .claim("approval")
        .await;
    workflow.assert_waiting_for("approval");
    broadcasts.assert_nothing_broadcasted();
    app.assert_database_has("workflow_runs", json!({ "status": "waiting" }))
        .await;
    workflow.resume("approval", "approved".to_string()).await;
    workflow.assert_completed_with("approved:done");
    broadcasts.assert_broadcasted_times::<WorkflowFinished>(1);
    broadcasts.assert_broadcasted_where::<WorkflowFinished>(|event| {
        event.channels == ["private-workflow.kata"] && event.payload["result"] == "approved:done"
    });
    app.assert_database_has("workflow_runs", json!({ "status": "completed" }))
        .await;
    app.assert_database_has("workflow_steps", json!({ "name": "finish", "status": "completed" }))
        .await;
}
