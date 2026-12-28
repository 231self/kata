use std::{collections::BTreeMap, time::Duration};

use reqwest::blocking::{Client, RequestBuilder};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::json;

#[derive(Serialize)]
pub struct Payload {
    project: &'static str,
    runner: &'static str,
    flow_id: &'static str,
    flow_version: u32,
    timeout_seconds: u32,
    expected_base_sha: String,
    authorization: &'static str,
    pub openspec: Selection,
}

#[derive(Serialize, Deserialize)]
pub struct Selection {
    change: String,
    digest: String,
    pub requirements: Vec<u32>,
    #[serde(skip_serializing_if = "Option::is_none")]
    markdown: Option<String>,
}

#[derive(Deserialize)]
struct Preview {
    digest: String,
}

#[derive(Deserialize)]
pub struct RunRef {
    pub id: String,
}

#[derive(Deserialize)]
pub struct Chain {
    pub runs: Vec<RunRef>,
}

#[derive(Deserialize)]
pub struct Step {
    pub node_id: String,
}

#[derive(Deserialize)]
pub struct Item {
    pub run_id: Option<String>,
    pub base: Option<String>,
    pub commit: Option<String>,
    pub candidate: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum SupervisorMode {
    Supervisor,
}

#[derive(Deserialize)]
pub struct Supervisor {
    #[serde(rename = "mode")]
    _mode: SupervisorMode,
    pub status: String,
    pub step_count: usize,
    pub steps: Vec<Step>,
    pub plan: Vec<Item>,
    pub active_child: Option<String>,
    pub error: Option<String>,
    pub commit: Option<String>,
}

#[derive(Deserialize)]
pub struct Receipt {
    pub passed: bool,
    pub candidate: String,
}

#[derive(Deserialize)]
pub struct Approval {
    pub id: String,
    pub status: String,
    pub actor: Option<String>,
    pub candidate: String,
}

#[derive(Deserialize)]
struct Inputs {
    _sdlc_feature: FeatureInputs,
}

#[derive(Deserialize)]
struct FeatureInputs {
    openspec_source: Selection,
}

#[derive(Deserialize)]
#[serde(rename_all = "lowercase")]
enum FeatureMode {
    Feature,
}

#[derive(Deserialize)]
pub struct Feature {
    #[serde(rename = "mode")]
    _mode: FeatureMode,
    pub id: String,
    pub status: String,
    pub supervisor_id: Option<String>,
    pub candidate: Option<String>,
    pub handoff: Option<String>,
    inputs: Inputs,
    pub steps: Vec<Step>,
    pub approvals: Vec<Approval>,
    #[serde(default)]
    pub checks: Vec<Receipt>,
    #[serde(default)]
    pub reviews: BTreeMap<String, Receipt>,
}

impl Feature {
    pub fn requirements(&self) -> &[u32] {
        &self.inputs._sdlc_feature.openspec_source.requirements
    }
}

pub struct Api {
    url: String,
    client: Client,
}

#[track_caller]
fn expect<T: DeserializeOwned>(request: RequestBuilder, status: u16) -> T {
    let response = request.send().unwrap();
    let actual = response.status();
    let url = response.url().to_string();
    let body = response.text().unwrap();
    assert_eq!(actual, status, "{url}: {body}");
    serde_json::from_str(&body).unwrap_or_else(|e| panic!("{url}: {e}"))
}

#[track_caller]
fn rejected(request: RequestBuilder, status: u16) {
    #[derive(Deserialize)]
    struct Error {
        detail: String,
    }
    let error: Error = expect(request, status);
    assert!(!error.detail.trim().is_empty());
}

impl Api {
    pub fn new(origin: &str) -> Self {
        laravel_core::tls::install_crypto_provider();
        Self {
            url: format!("{origin}/api"),
            client: Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(30))
                .build()
                .unwrap(),
        }
    }

    pub fn ready(&self) -> bool {
        self.client
            .get(format!("{}/version", self.url))
            .timeout(Duration::from_secs(1))
            .send()
            .is_ok_and(|r| r.status() == 200)
    }

    pub fn payload(&self, base: &str) -> Payload {
        let preview: Preview = expect(
            self.client
                .get(format!("{}/feature-projects/messages/openspec/message", self.url)),
            200,
        );
        Payload {
            project: "messages",
            runner: "pi",
            flow_id: "feature-bootstrap",
            flow_version: 2,
            timeout_seconds: 1200,
            expected_base_sha: base.to_owned(),
            authorization: "verified-local-commits",
            openspec: Selection {
                change: "message".into(),
                digest: preview.digest,
                requirements: vec![1, 2],
                markdown: None,
            },
        }
    }

    pub fn imported(&self, title: &str) -> Selection {
        let markdown = format!("## ADDED Requirements\n\n### Requirement: {title}\nThe message SHALL change.\n");
        let preview: Preview = expect(
            self.client
                .post(format!("{}/feature-spec/openspec-preview", self.url))
                .json(&json!({"markdown":markdown})),
            200,
        );
        Selection {
            change: "imported-spec".into(),
            digest: preview.digest,
            requirements: vec![1],
            markdown: Some(markdown),
        }
    }

    pub fn launch(&self, payload: &Payload) -> RunRef {
        expect(self.client.post(format!("{}/supervisors", self.url)).json(payload), 202)
    }

    pub fn manual(&self, payload: &Payload) -> RunRef {
        expect(self.client.post(format!("{}/features", self.url)).json(payload), 202)
    }

    #[track_caller]
    pub fn reject(&self, body: &impl Serialize, status: u16) {
        rejected(self.client.post(format!("{}/supervisors", self.url)).json(body), status);
    }

    pub fn supervisor(&self, id: &str) -> Supervisor {
        expect(self.client.get(format!("{}/runs/{id}", self.url)), 200)
    }

    pub fn feature(&self, id: &str) -> Feature {
        expect(self.client.get(format!("{}/runs/{id}", self.url)), 200)
    }

    pub fn chain(&self, id: &str) -> Chain {
        expect(self.client.get(format!("{}/runs/{id}/chain", self.url)), 200)
    }

    pub fn stop(&self, id: &str) {
        #[derive(Deserialize)]
        struct Stop {
            status: String,
        }
        let response: Stop = expect(
            self.client
                .post(format!("{}/runs/{id}/stop", self.url))
                .json(&json!({})),
            202,
        );
        assert!(matches!(response.status.as_str(), "stopping" | "stopped"));
    }

    pub fn reject_approval(&self, feature: &Feature, actor: &str) {
        let [approval] = feature.approvals.as_slice() else {
            panic!("expected one approval")
        };
        let url = format!("{}/runs/{}/approvals/{}", self.url, feature.id, approval.id);
        rejected(
            self.client
                .post(url)
                .json(&json!({"actor":actor,"approved":true,"handoff":"commit"})),
            409,
        );
    }

    pub fn reject_delete(&self, id: &str) {
        rejected(self.client.delete(format!("{}/runs/{id}", self.url)), 409);
    }
}
