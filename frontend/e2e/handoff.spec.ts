import { expect, test, type Page } from "@playwright/test";

const run = "8fef762a-8db0-4d06-8cba-4fcf0d5375af";
const approvalId = "7f1f3d3a-4a4f-4d41-9a4c-1d5a6a10f001";
const now = new Date().toISOString();

interface Outcome {
  decided: boolean;
}

async function mockOutcomeReview(page: Page, draftPr: boolean, expectedHandoff = "apply"): Promise<Outcome> {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  const project = { id: "workspace-invoices", name: "Invoices", draft_pr: draftPr };
  const outcome: Outcome = { decided: false };

  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [project] }));
  await page.route("**/api/feature-runners", (route) =>
    route.fulfill({ json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] } }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: [] } }));
  await page.route("**/api/runs", (route) => route.fulfill({ json: [] }));
  await page.route(`**/api/runs/${run}`, (route) => route.fulfill({
    json: {
      id: run, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature",
      status: "waiting_approval", step_count: 12, error: null, created_at: now, updated_at: now,
      inputs: { _sdlc_feature: { project: project.id, runner: "pi",
        spec: { title: "CSV export", brief: "Export invoices", acceptance: ["Only selected rows"] } } },
    },
  }));
  await page.route(`**/api/runs/${run}/events`, (route) => route.fulfill({
    json: [
      { id: 1, kind: "node.started", node_id: "draft", step_id: "draft-1", data: {}, created_at: now },
      { id: 2, kind: "approval.requested", node_id: "outcome_review", step_id: "outcome_review-1",
        data: { approval_id: approvalId, artifact_ids: ["handoff-id"] }, created_at: now },
      ...(outcome.decided ? [{
        id: 3, kind: "approval.approved", node_id: "outcome_review", step_id: "outcome_review-1",
        data: { approval_id: approvalId, approved: true, status: "approved", actor: "Ada", handoff: expectedHandoff },
        created_at: now,
      }] : []),
    ],
  }));
  await page.route(`**/api/runs/${run}/artifacts`, (route) => route.fulfill({
    json: [{
      id: "handoff-id", node_id: "draft", step_id: "draft-1", name: "Feature review handoff",
      kind: "feature-handoff", data: { project: project.id, commit_sha: "c" * 40 },
      parent_ids: [], uri: `/api/runs/${run}/feature-patch`, created_at: now,
    }],
  }));
  await page.route(`**/api/runs/${run}/approvals`, (route) => route.fulfill({
    json: [{
      id: approvalId, node_id: "outcome_review",
      status: outcome.decided ? "approved" : "pending",
      artifact_ids: ["handoff-id"],
      actor: outcome.decided ? "Ada" : null, reason: null,
      handoff: outcome.decided ? expectedHandoff : null,
      created_at: now, decided_at: outcome.decided ? now : null,
      expires_at: new Date(Date.now() + 86_400_000).toISOString(),
    }],
  }));
  await page.route(`**/api/runs/${run}/approvals/${approvalId}`, async (route) => {
    const body = route.request().postDataJSON();
    expect(body).toMatchObject({ approved: true, actor: "Ada" });
    expect(body.handoff).toBe(expectedHandoff);
    outcome.decided = true;
    await route.fulfill({ status: 202, json: { status: "recorded" } });
  });
  return outcome;
}

test("blinks for intervention and sends the chosen handoff with the acceptance", async ({ page }) => {
  await mockOutcomeReview(page, true);
  await page.goto(`/?run=${run}`);

  // The run pill, the approvals badge and the review card all demand attention.
  const status = page.getByTestId("run-status");
  await expect(status).toContainText("Awaiting approval");
  await expect(status.locator("i")).toHaveCSS("animation-name", "attention-blink");

  const approvalsTab = page.getByRole("button", { name: /^Approvals/ });
  await expect(approvalsTab).toHaveText("Approvals1");
  await approvalsTab.click();
  await expect(approvalsTab.locator(".approval-count")).toHaveCSS("animation-name", "attention-glow");

  const panel = page.getByTestId("approval-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toHaveCSS("animation-name", "attention-card");
  await expect(panel).toHaveAttribute("data-approval-id", approvalId);

  // Every supported handoff is offered; the source workspace is the default worry.
  await expect(page.getByRole("radio", { name: /Download verified patch/ })).toBeChecked();
  await expect(page.getByRole("radio", { name: /Apply patch to source workspace/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /Apply patch and commit to base branch/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /Open draft pull request/ })).toBeVisible();

  await page.getByRole("radio", { name: /Apply patch to source workspace/ }).check();
  await page.getByLabel("Reviewer name").fill("Ada");
  const recorded = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `/api/runs/${run}/approvals/${approvalId}`
      && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Accept outcome" }).click();
  expect((await recorded).status()).toBe(202);

  await expect(panel).toHaveCount(0);
  await expect(approvalsTab).toHaveText("Approvals");

  // The decision history and the trace both record how the candidate left the lab.
  await page.getByRole("button", { name: "Trace", exact: true }).click();
  await expect(page.getByText("Outcome accepted")).toBeVisible();
  await expect(page.getByText("Ada · Apply patch to source workspace")).toBeVisible();
  await approvalsTab.click();
  await expect(page.getByText("Apply patch to source workspace")).toBeVisible();
});

test("downloads the verified patch after acceptance and keeps a fallback link", async ({ page }) => {
  const outcome = await mockOutcomeReview(page, false, "patch");
  const path = `/api/runs/${run}/feature-patch`;
  const filename = `feature-${run}.patch`;
  await page.route(`**${path}`, (route) => {
    expect(outcome.decided).toBe(true);
    return route.fulfill({
      contentType: "application/octet-stream",
      headers: { "Content-Disposition": `attachment; filename="${filename}"` },
      body: "diff --git a/example.txt b/example.txt\n",
    });
  });
  await page.goto(`/?run=${run}`);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await page.getByLabel("Reviewer name").fill("Ada");
  const downloadStarted = page.waitForEvent("download");
  await page.getByRole("button", { name: "Accept outcome" }).click();
  const download = await downloadStarted;
  expect(download.suggestedFilename()).toBe(filename);
  expect(await download.failure()).toBeNull();
  await expect(page.getByRole("link", { name: "Download verified patch" })).toHaveAttribute("href", path);
});

test("preserves the accepted decision and offers a retry when the patch cannot be fetched", async ({ page }) => {
  await mockOutcomeReview(page, false, "patch");
  const path = `/api/runs/${run}/feature-patch`;
  await page.route(`**${path}`, (route) => route.fulfill({ status: 404 }));
  await page.goto(`/?run=${run}`);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await page.getByLabel("Reviewer name").fill("Ada");
  await page.getByRole("button", { name: "Accept outcome" }).click();
  const alert = page.getByRole("alert");
  await expect(alert).toContainText("Approval was recorded, but the download could not start.");
  await expect(alert.getByRole("link", { name: /Try downloading/ })).toHaveAttribute("href", path);
  await expect(page.getByTestId("approval-panel")).toHaveCount(0);
});

test("does not download a patch when acceptance is rejected by the API", async ({ page }) => {
  await mockOutcomeReview(page, false, "patch");
  await page.route(`**/api/runs/${run}/approvals/${approvalId}`, (route) =>
    route.fulfill({ status: 409, json: { detail: "Approval is no longer pending." } }));
  let downloads = 0;
  await page.route(`**/api/runs/${run}/feature-patch`, (route) => {
    downloads++;
    return route.abort();
  });
  await page.goto(`/?run=${run}`);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await page.getByLabel("Reviewer name").fill("Ada");
  await page.getByRole("button", { name: "Accept outcome" }).click();
  await expect(page.getByRole("alert")).toHaveText("Approval is no longer pending.");
  expect(downloads).toBe(0);
});

test("hides the draft pull request handoff when the project has no repository", async ({ page }) => {
  await mockOutcomeReview(page, false);
  await page.goto(`/?run=${run}`);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await expect(page.getByTestId("approval-panel")).toBeVisible();
  await expect(page.getByRole("radio", { name: /Download verified patch/ })).toBeChecked();
  await expect(page.getByRole("radio", { name: /Apply patch to source workspace/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /Apply patch and commit to base branch/ })).toBeVisible();
  await expect(page.getByRole("radio", { name: /Open draft pull request/ })).toHaveCount(0);
});

test("sends the apply-and-commit handoff with the acceptance", async ({ page }) => {
  await mockOutcomeReview(page, false, "commit");
  await page.goto(`/?run=${run}`);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  const panel = page.getByTestId("approval-panel");
  await expect(panel).toBeVisible();
  await page.getByRole("radio", { name: /Apply patch and commit to base branch/ }).check();
  await page.getByLabel("Reviewer name").fill("Ada");
  const recorded = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `/api/runs/${run}/approvals/${approvalId}`
      && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Accept outcome" }).click();
  expect((await recorded).status()).toBe(202);
  await expect(panel).toHaveCount(0);
  await page.getByRole("button", { name: /^Approvals/ }).click();
  await expect(page.getByText("Apply patch and commit to base branch")).toBeVisible();
});
