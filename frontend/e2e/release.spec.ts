import { expect, test, type Page } from "@playwright/test";
import type { Approval, Artifact, RuntimeEvent } from "../src/api";

async function startDemo(page: Page): Promise<string> {
  await page.goto("/");
  const started = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/api/runs"
      && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: "Run demo", exact: true }).click();
  const response = await started;
  expect(response.status()).toBe(202);
  expect(response.request().postDataJSON()).toMatchObject({ mode: "demo", planner: "deterministic" });
  const id = (await response.json()).id as string;
  await expect.poll(() => new URL(page.url()).searchParams.get("run")).toBe(id);
  return id;
}

function approvalsTab(page: Page) {
  return page.getByRole("button", { name: /^Approvals/ });
}

function artifactsTab(page: Page) {
  return page.getByRole("button", { name: /^Artifacts/ });
}

async function gate(page: Page, previous?: string): Promise<string> {
  await expect(page.getByTestId("run-status")).toContainText("Awaiting approval");
  await approvalsTab(page).click();
  const panel = page.getByTestId("approval-panel");
  await expect(panel).toBeVisible();
  await expect(panel).toHaveAttribute("data-approval-id", /.+/);
  if (previous) await expect(panel).not.toHaveAttribute("data-approval-id", previous);
  const id = await panel.getAttribute("data-approval-id");
  expect(id).toBeTruthy();
  return id!;
}

async function decide(page: Page, run: string, approval: string, approved: boolean) {
  await page.getByLabel("Reviewer name").fill("Demo reviewer");
  await page.getByLabel("Decision note").fill(approved ? "Verified candidate" : "Request changes");
  const recorded = page.waitForResponse(
    (response) => new URL(response.url()).pathname === `/api/runs/${run}/approvals/${approval}`
      && response.request().method() === "POST",
  );
  await page.getByRole("button", { name: approved ? "Approve release" : "Decline release" }).click();
  expect((await recorded).status()).toBe(202);
}

async function results<T>(page: Page, run: string, collection: string): Promise<T> {
  const response = await page.request.get(`/api/runs/${run}/${collection}`);
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<T>;
}

test("visually highlights the executing action in the graph", async ({ page }) => {
  const response = await page.request.get("/api/graphs/sdlc-demo");
  const graph = await response.json();
  const run = "8fef762a-8db0-4d06-8cba-4fcf0d5375af";
  const now = new Date().toISOString();
  await page.route(`**/api/runs/${run}`, (route) => route.fulfill({
    json: { id: run, graph, graph_id: graph.id, graph_version: graph.version, mode: "demo", status: "running", step_count: 1, created_at: now, updated_at: now, error: null },
  }));
  await page.route(`**/api/runs/${run}/events`, (route) => route.fulfill({
    json: [{ id: 1, kind: "node.started", node_id: "plan", step_id: "plan-1", data: {}, created_at: now }],
  }));
  await page.route(`**/api/runs/${run}/{artifacts,approvals}`, (route) => route.fulfill({ json: [] }));
  await page.goto(`/?run=${run}`);
  const active = page.getByTestId("graph-node-plan");
  await expect(active).toHaveClass(/is-running/);
  await expect(active).toHaveCSS("outline-width", "3px");
  await expect(page.getByText(`Executing: ${graph.nodes.plan.label}`, { exact: true })).toBeVisible();
});

test("stops an active run and separately confirms local cleanup", async ({ page }) => {
  const run = await startDemo(page);
  await gate(page);
  await page.getByRole("button", { name: "Stop run" }).click();
  await expect(page.getByTestId("run-status")).toHaveText("Stopped");
  const cleanup = page.getByRole("region", { name: "Stopped run changes" });
  await cleanup.getByRole("button", { name: "Keep changes" }).click();
  await expect(cleanup.getByText("This run’s local changes were kept.")).toBeVisible();
  let trace = await results<RuntimeEvent[]>(page, run, "events");
  expect(trace.some(({ kind }) => kind === "run.changes_discarded")).toBe(false);
  await cleanup.getByRole("button", { name: "Review cleanup options" }).click();
  await cleanup.getByRole("button", { name: "Delete local changes" }).click();
  await expect(cleanup.getByText("Run history was kept.", { exact: false })).toBeVisible();
  trace = await results<RuntimeEvent[]>(page, run, "events");
  expect(trace.some(({ kind }) => kind === "run.changes_discarded")).toBe(true);
  expect(trace.some(({ kind }) => kind === "approval.cancelled")).toBe(true);
});

test("corrects three findings, binds both approvals to candidates and converges", async ({ page }) => {
  const run = await startDemo(page);
  const first = await gate(page);
  for (const node of ["revise_implementation", "revise_design", "revise_security"]) {
    await expect(page.getByTestId(`graph-node-${node}`)).toBeVisible();
  }

  const initialEvidence = await results<Artifact[]>(page, run, "artifacts");
  expect(initialEvidence.filter((item) => item.kind === "release")).toHaveLength(0);

  await artifactsTab(page).click();
  const artifacts = page.getByTestId("artifact-panel");
  await expect(artifacts).toBeVisible();
  await artifacts.getByRole("button", { name: "Verified release candidate", exact: true }).click();
  const lineage = artifacts.locator(".lineage");
  await expect(artifacts.getByRole("heading", { name: "Lineage", exact: true })).toBeVisible();
  await expect(lineage.getByRole("button", { name: "Independent security policy review" })).toBeVisible();
  await lineage.getByRole("button", { name: "Independent architecture review" }).click();
  await expect(artifacts.getByRole("heading", { name: "Independent architecture review" })).toBeVisible();

  await approvalsTab(page).click();
  await decide(page, run, first, true);
  const second = await gate(page, first);
  expect((await results<Artifact[]>(page, run, "artifacts")).filter((item) => item.kind === "release")).toHaveLength(1);

  await decide(page, run, second, true);
  await expect(page.getByTestId("run-status")).toContainText("Converged");
  const approvals = await results<Approval[]>(page, run, "approvals");
  const releaseRecords = (await results<Artifact[]>(page, run, "artifacts")).filter(
    (artifact) => artifact.kind === "release",
  );
  expect(approvals.map((approval) => approval.status)).toEqual(["approved", "approved"]);
  expect(releaseRecords.map((artifact) => artifact.parent_ids)).toEqual(
    approvals.map((approval) => approval.artifact_ids),
  );
  expect(releaseRecords.map((artifact) => artifact.data.approval_id)).toEqual([first, second]);

  const events = await results<RuntimeEvent[]>(page, run, "events");
  const routes = events
    .filter((event) => event.kind === "edge.selected")
    .map((event) => [event.data.source, event.data.target]);
  expect(routes).toEqual(expect.arrayContaining([
    ["test", "revise_implementation"],
    ["review_join", "revise_design"],
    ["review_join", "revise_security"],
    ["telemetry", "requirements"],
    ["telemetry", "done"],
  ]));
});

test("declining the first candidate stops release", async ({ page }) => {
  const run = await startDemo(page);
  const first = await gate(page);
  await decide(page, run, first, false);
  await expect(page.getByTestId("run-status")).toContainText("Declined");
  expect((await results<Approval[]>(page, run, "approvals")).map((approval) => approval.status))
    .toEqual(["rejected"]);
  expect((await results<Artifact[]>(page, run, "artifacts")).some((item) => item.kind === "release"))
    .toBe(false);
});

test("offers MagenticBrain as an explicit planner choice", async ({ page }) => {
  await page.route("**/api/config", (route) => route.fulfill({
    json: { modes: ["demo"], planners: ["deterministic", "magenticbrain"] },
  }));
  await page.route("**/api/runs", (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 409, json: { detail: "Test planner endpoint" } })
    : route.continue());
  await page.goto("/");
  const picker = page.getByRole("combobox", { name: "Planner", exact: true });
  await expect(picker).toHaveValue("deterministic");
  await picker.selectOption("magenticbrain");
  const started = page.waitForRequest((request) =>
    new URL(request.url()).pathname === "/api/runs" && request.method() === "POST");
  await page.getByRole("button", { name: "Run demo", exact: true }).click();
  expect((await started).postDataJSON()).toEqual({ graph_id: "sdlc-demo", mode: "demo", planner: "magenticbrain" });
});
