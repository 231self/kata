import { expect, test } from "@playwright/test";

const baseSha = "1234abcd".repeat(5);
const runOptions = {
  base_ref: "main", base_sha: baseSha, default_run_in: "managed",
  options: [{ id: "managed", name: "Kata-managed worktree", directory: null }],
};

test("offers a slower retry or restores the saved requirements after a runner timeout", async ({ page }) => {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  const id = "8fef762a-8db0-4d06-8cba-4fcf0d5375af";
  const project = { id: "workspace-invoices", name: "Invoices", draft_pr: false };
  const now = new Date().toISOString();
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [project] }));
  await page.route("**/api/feature-runners", (route) => route.fulfill({ json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] } }));
  await page.route(`**/api/runs/${id}`, (route) => route.fulfill({ json: {
    id, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature", status: "failed", step_count: 3,
    error: "Implement in worktree reached the runner’s time limit.", created_at: now, updated_at: now,
    inputs: { _sdlc_feature: { project: project.id, runner: "pi", spec: { title: "CSV export", brief: "Export invoices", acceptance: ["Only selected rows"] } } },
  } }));
  await page.route(`**/api/runs/${id}/events`, (route) => route.fulfill({ json: [{ id: 1, node_id: "implement", step_id: "implement-1", kind: "node.failed", data: { code: "runner_timeout", error: "Runner timed out." }, created_at: now }] }));
  await page.route(`**/api/runs/${id}/approvals`, (route) => route.fulfill({ json: [] }));
  await page.route(`**/api/runs/${id}/artifacts`, (route) => route.fulfill({ json: [{
    id: "planning-artifact", node_id: "plan", step_id: "plan-1", name: "Saved implementation plan",
    kind: "feature-plan", data: { summary: "Evidence from planning" }, parent_ids: [], uri: null, created_at: now,
  }] }));
  await page.route("**/api/feature-runners/pi/models", (route) => route.fulfill({
    json: [{ id: "test-provider/retry-model", label: "Retry model", efforts: ["low", "high"] }],
  }));
  await page.route(`**/api/runs/${id}/retry-feature`, (route) => {
    expect(route.request().postDataJSON()).toMatchObject({ runner: "pi", timeout_seconds: 1200,
      node_models: { implement: { model: "test-provider/retry-model", effort: "high" } } });
    return route.fulfill({ status: 409, json: { detail: "The base commit changed." } });
  });
  await page.goto(`/?run=${id}`);
  const panel = page.getByRole("region", { name: "Recover failed feature" });
  await expect(panel.getByText("Pi reached its time limit.", { exact: false })).toBeVisible();
  await expect(panel.getByRole("button", { name: /^Proceed from / })).toBeEnabled();
  await expect(panel.getByRole("button", { name: "Retry from start" })).toBeEnabled();
  const canvas = page.getByTestId("workflow-graph");
  const connections = canvas.locator(".react-flow__edge-path");
  await expect(connections).toHaveCount(graph.edges.length);
  await expect(connections.first()).toHaveCSS("stroke-width", "1.8px");
  const haveArrowheads = () => connections.evaluateAll((paths) => paths.every((path) => {
    const id = path.getAttribute("marker-end")?.match(/^url\(['"]?#([^'")]+)['"]?\)$/)?.[1];
    return id ? document.getElementById(id)?.tagName.toLowerCase() === "marker" : false;
  }));
  await expect.poll(haveArrowheads).toBe(true);
  const inspect = panel.getByRole("button", { name: "View failed step" });
  await inspect.click();
  await expect(connections).toHaveCount(graph.edges.length);
  await expect.poll(haveArrowheads).toBe(true);
  const inspector = page.getByRole("complementary", { name: "Execution inspector" });
  const failed = page.getByTestId("graph-node-implement");
  await expect(inspector).toBeFocused();
  await expect(failed).toHaveCSS("outline-color", "rgb(180, 76, 62)");
  await expect(inspector.getByText("Runner timed out.")).toBeVisible();
  const artifactTab = inspector.getByRole("button", { name: "Artifacts" });
  await expect(artifactTab).toHaveText("Artifacts1");
  await artifactTab.click();
  await inspector.getByRole("button", { name: "Saved implementation plan" }).click();
  await expect(inspector.getByText("Evidence from planning", { exact: false })).toBeVisible();
  await inspect.click();
  await expect(inspector.getByRole("button", { name: "Trace", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(inspector.getByText("Runner timed out.")).toBeVisible();
  await panel.getByRole("combobox", { name: "Time limit per runner call" }).selectOption("1200");
  await panel.getByRole("button", { name: "Change model and effort" }).click();
  await panel.getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/retry-model");
  await panel.getByRole("combobox", { name: "Reasoning effort" }).selectOption("high");
  await panel.getByRole("button", { name: "Retry from start" }).click();
  await expect(panel.getByRole("alert")).toHaveText("The base commit changed.");
  await panel.getByRole("button", { name: "Edit requirements" }).click();
  const intake = page.getByRole("region", { name: "OpenSpec change" });
  await expect(intake.getByLabel("Feature brief")).toHaveValue("Export invoices");
  await expect(intake.getByLabel(/Acceptance criteria/)).toHaveValue("Only selected rows");
  await expect(intake.getByRole("combobox", { name: "Project", exact: true })).toHaveValue(project.id);
});

test("shows an actionable runner failure without opening technical details", async ({ page }) => {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  const id = "34f8a342-ce34-440a-882a-9a6a4fd811ce";
  const now = new Date().toISOString();
  const reason = "Claude Code could not authenticate on the Kata host. Run `claude auth login`.";
  await page.route(`**/api/runs/${id}`, (route) => route.fulfill({ json: {
    id, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature", status: "failed", step_count: 3,
    error: reason, created_at: now, updated_at: now,
    inputs: { _sdlc_feature: { runner: "claude", spec: { title: "Example", brief: "Example", acceptance: ["Example"] } } },
  } }));
  await page.route(`**/api/runs/${id}/events`, (route) => route.fulfill({ json: [
    { id: 1, node_id: "plan", step_id: "plan-1", kind: "node.failed", data: { code: "runner_auth", error: reason }, created_at: now },
  ] }));
  await page.route(`**/api/runs/${id}/approvals`, (route) => route.fulfill({ json: [] }));
  await page.route(`**/api/runs/${id}/artifacts`, (route) => route.fulfill({ json: [] }));
  await page.goto(`/?run=${id}`);
  const panel = page.getByRole("region", { name: "Recover failed feature" });
  await expect(panel.getByText(/Claude Code could not authenticate.*claude auth login/)).toBeVisible();
  await expect(panel.getByText(/Fix the runner’s sign-in on the host/)).toBeVisible();
});

test("shows recurring blockers and sends instructions for a repair continuation", async ({ page }) => {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  const id = "88c758e2-57ca-4361-a409-a86600f98bd2";
  const now = new Date().toISOString();
  const error = "Node repair exhausted its visit budget of 3.";
  const child = "89c758e2-57ca-4361-a409-a86600f98bd2";
  await page.route("**/api/feature-runners", (route) => route.fulfill({ json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] } }));
  await page.route(`**/api/runs/${id}`, (route) => route.fulfill({ json: {
    id, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature", status: "failed", step_count: 3,
    error, created_at: now, updated_at: now,
    inputs: { _sdlc_feature: { runner: "pi", spec: { title: "Coverage", brief: "Repair cohort coverage", acceptance: ["Keep every in-scope source visible"] } },
      _sdlc_seed_outputs: { review_route: { blocker_ledger: {
      commit_sha: "c".repeat(40), cleared: [], open: [{
        id: "b-coverage", criterion: "AC-01", requested_outcome: "Keep excluded batches visible as a coverage gap",
        review_count: 2, reviewers: ["acceptance", "maintainability"], evidence: { path: "cohort.py", line: 22 },
      }],
    } } } },
  } }));
  await page.route(`**/api/runs/${id}/events`, (route) => route.fulfill({ json: [
    { id: 1, node_id: "repair", step_id: "repair-4", kind: "node.failed", data: { error }, created_at: now },
    { id: 2, node_id: null, step_id: null, kind: "bugfix.auto_launched", data: { run_id: child }, created_at: now },
  ] }));
  for (const path of ["approvals", "artifacts"]) {
    await page.route(`**/api/runs/${id}/${path}`, (route) => route.fulfill({ json: [] }));
  }
  const proceedPath = `/api/runs/${id}/proceed`;
  await page.route(`**${proceedPath}`, (route) => route.fulfill({ status: 409, json: { detail: "Fixture: no run started." } }));
  await page.goto(`/?run=${id}`);
  const inspector = page.getByRole("complementary", { name: "Execution inspector" });
  await inspector.getByText("Open review blockers · 1 · 1 recurring", { exact: true }).click();
  await expect(inspector.getByText(/Keep excluded batches visible as a coverage gap/)).toBeVisible();
  await expect(inspector.getByText(/Reported on 2 candidates/)).toBeVisible();
  const instructions = "First reproduce the coverage gap with a regression test.";
  await page.getByRole("textbox", { name: /Repair instructions/ }).fill(instructions);
  const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === proceedPath);
  await page.getByRole("button", { name: "Proceed from Repair candidate" }).click();
  expect((await submitted).postDataJSON()).toMatchObject({ runner: "pi", repair_instructions: instructions });
  await page.getByRole("button", { name: "View automatic Bugfix" }).click();
  await expect(page).toHaveURL(new RegExp(`run=${child}`));
});

test("browses and registers a Git project folder", async ({ page }) => {
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: ["/projects"] } }));
  await page.route("**/api/feature-workspaces/directories?**", (route) => {
    const path = new URL(route.request().url()).searchParams.get("path");
    const atRoot = path === "/projects";
    return route.fulfill({ json: { path, parent: atRoot ? null : "/projects", folders: atRoot ? ["invoices"] : [],
      is_checkout: !atRoot, limited: false } });
  });
  await page.route("**/api/feature-workspaces", (route) => {
    expect(route.request().postDataJSON()).toEqual({ name: "invoices", path: "/projects/invoices" });
    return route.fulfill({ status: 201, json: { id: "workspace-invoices", name: "invoices", draft_pr: false } });
  });
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  await page.getByRole("button", { name: "Add workspace" }).click();
  await page.getByRole("button", { name: "Browse project folders" }).click();
  const browser = page.getByRole("region", { name: "Browse project folders" });
  await expect(browser.getByRole("button", { name: "Select this folder" })).toBeDisabled();
  await browser.getByRole("button", { name: "invoices" }).click();
  await browser.getByRole("button", { name: "Select this folder" }).click();
  await expect(page.getByLabel("Root directory")).toHaveValue("/projects/invoices");
  await page.getByRole("button", { name: "Use workspace" }).click();
  await expect(page.getByRole("combobox", { name: "Project", exact: true })).toHaveValue("workspace-invoices");
});

test("saves an OpenSpec draft and explains why workspace browsing is disabled", async ({ page }) => {
  await page.route("**/api/runs", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: [] } }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  const intake = page.getByRole("region", { name: "OpenSpec change" });
  await intake.getByRole("button", { name: "Import OpenSpec change" }).click();
  const uploadHelp = intake.getByText("Use only the capability’s", { exact: false });
  await expect(uploadHelp).toBeVisible();
  await expect(uploadHelp).toHaveCSS("font-size", "12px");
  await intake.getByLabel("Choose spec.md").setInputFiles({
    name: "spec.md", mimeType: "text/markdown",
    buffer: Buffer.from("## ADDED Requirements\n### Requirement: Export CSV\nThe system SHALL export CSV."),
  });
  const markdown = intake.getByRole("textbox", { name: "Paste spec.md contents", exact: true });
  await expect(markdown).toHaveValue(/Export CSV/);
  await intake.getByRole("button", { name: "Preview requirements" }).click();
  await intake.getByRole("button", { name: "Select all" }).click();
  await expect(intake.getByRole("checkbox", { name: /Export CSV/ })).toBeChecked();
  const start = intake.getByRole("button", { name: "Start feature" });
  await expect(start).toBeDisabled();
  await expect(start).toHaveAccessibleDescription(/No delivery workspace is configured/);
  await intake.getByRole("button", { name: "Add workspace", exact: true }).click();
  const browse = intake.getByRole("button", { name: "Browse project folders" });
  await expect(browse).toBeVisible();
  await expect(browse).toBeDisabled();
  await expect(browse).toHaveAccessibleDescription(/SDLC_FEATURE_WORKSPACE_ROOTS/);
  await expect(intake.getByText("No folders are approved for browsing.", { exact: false })).toHaveCSS("font-size", "12px");

  await page.reload();
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  await expect(markdown).toHaveValue(/Export CSV/);
  await expect(intake.getByRole("checkbox", { name: /Export CSV/ })).toBeChecked();
  await markdown.fill(
    "## Requirements\n### Requirement: Export JSON\nThe system SHALL export JSON.",
  );
  await intake.getByRole("button", { name: "Preview requirements" }).click();
  await expect(intake.getByRole("checkbox", { name: /Export JSON/ })).toBeVisible();
  await expect(intake.getByRole("checkbox", { name: /Export CSV/ })).toHaveCount(0);
  await intake.getByRole("button", { name: "Clear saved draft" }).click();
  await expect(markdown).toBeEmpty();
  await page.reload();
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  await expect(intake.getByRole("button", { name: "Import OpenSpec change" })).toBeVisible();
});

test("imports the chosen requirement and submits the clicked node’s model and effort", async ({ page }) => {
  await page.route("**/api/feature-projects", (route) => route.fulfill({
    json: [{ id: "invoices", name: "Invoices", draft_pr: false }],
  }));
  await page.route("**/api/feature-runners", (route) => route.fulfill({
    json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] },
  }));
  await page.route("**/api/feature-projects/invoices/run-options", (route) => route.fulfill({ json: runOptions }));
  await page.route("**/api/feature-projects/invoices/openspec", (route) => route.fulfill({
    json: { changes: ["export-invoices"] },
  }));
  await page.route("**/api/feature-runners/pi/models", (route) => route.fulfill({
    json: [{ id: "test-provider/example", label: "Example", efforts: ["low", "high"] }],
  }));
  const digest = "a".repeat(64);
  const path = "specs/invoices/spec.md";
  await page.route("**/api/feature-projects/invoices/openspec/export-invoices", (route) => route.fulfill({
    json: { digest, requirements: [
      { id: 1, name: "CSV export", path, operation: "ADDED", markdown: "### Requirement: CSV export\n\n#### Scenario: Empty selection returns a header" },
      { id: 2, name: "PDF export", path, operation: "ADDED", markdown: "### Requirement: PDF export" },
    ] },
  }));
  await page.route("**/api/features", (route) => route.fulfill({ status: 202, json: { id: "d010bcae-84d5-4687-ab0b-a97b516eabb4" } }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  const intake = page.getByRole("region", { name: "OpenSpec change" });
  await intake.getByRole("button", { name: "Import OpenSpec change" }).click();
  await intake.getByLabel("Existing OpenSpec change").selectOption("export-invoices");
  const start = intake.getByRole("button", { name: "Start feature" });
  await expect(start).toBeDisabled();
  await intake.getByText("View requirement", { exact: true }).first().click();
  await expect(intake.getByText("Empty selection returns a header", { exact: false })).toBeVisible();
  await intake.getByRole("checkbox", { name: /CSV export/ }).check();
  await expect(intake.getByRole("checkbox", { name: /PDF export/ })).not.toBeChecked();
  for (const role of ["Planner", "Implementer", "Acceptance reviewer", "Maintainability reviewer", "Repair agent"]) {
    await expect(intake.getByRole("region", { name: `${role} model settings` })).toBeVisible();
  }
  const plannerRole = intake.getByRole("region", { name: "Planner model settings" });
  await plannerRole.getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await plannerRole.getByRole("combobox", { name: "Reasoning effort" }).selectOption("high");
  await intake.getByRole("region", { name: "Implementer model settings" })
    .getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await intake.getByRole("region", { name: "Acceptance reviewer model settings" })
    .getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await intake.getByRole("region", { name: "Maintainability reviewer model settings" })
    .getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await intake.getByRole("region", { name: "Repair agent model settings" })
    .getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await page.getByTestId("graph-node-plan").click();
  const modelPanel = page.getByRole("region", { name: "Node model settings" });
  await modelPanel.getByRole("combobox", { name: "Model", exact: true }).selectOption("test-provider/example");
  await modelPanel.getByRole("combobox", { name: "Reasoning effort", exact: true }).selectOption("high");
  const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/features");
  await start.click();
  expect((await submitted).postDataJSON()).toMatchObject({
    project: "invoices", runner: "pi", flow_id: "feature-bootstrap",
    run_in: "managed", expected_base_sha: baseSha,
    openspec: { change: "export-invoices", digest, requirements: [1] },
    node_models: {
      plan: { model: "test-provider/example", effort: "high" },
      implement: { model: "test-provider/example", effort: null },
      acceptance: { model: "test-provider/example", effort: null },
      maintainability: { model: "test-provider/example", effort: null },
      repair: { model: "test-provider/example", effort: null },
    },
  });
});

test("authors an OpenSpec change, saves a flow, registers a workspace, and chooses a runner", async ({ page }) => {
  const workspace = { id: "workspace-invoices", name: "Invoices", draft_pr: false };
  const flowId = "feature-flow-browser-" + Date.now();
  let workspaceCreated = false;
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
  await page.route(`**/api/feature-projects/${workspace.id}/run-options`, (route) => route.fulfill({ json: {
    ...runOptions, base_ref: "invoice-staging",
    options: [...runOptions.options, ...(workspaceCreated ? [{
      id: "discovered-staging", name: "Staging workspace", directory: "/projects/invoices-staging", discovered: "jj",
    }] : [])],
  } }));
  await page.route("**/api/feature-runners", (route) => route.fulfill({
    json: { default: "pi", runners: [
      { id: "pi", name: "Pi", available: true },
      { id: "opencode", name: "OpenCode", available: true },
      { id: "codex", name: "Codex", available: false },
    ] },
  }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: ["/projects"] } }));
  await page.route("**/api/feature-workspaces", (route) => {
    expect(route.request().postDataJSON()).toEqual({ name: "Invoices", path: "/projects/invoices" });
    return route.fulfill({ status: 201, json: workspace });
  });
  await page.route("**/api/feature-spec/draft", (route) => {
    const { runner, messages } = route.request().postDataJSON();
    expect(runner).toBe("pi");
    return route.fulfill({ json: messages.length === 1 ? { reply: "Which fields should the CSV contain?", spec: null } : {
      reply: "I drafted the export requirements.",
      spec: { title: "Export invoices", brief: "Export selected invoices as CSV.", acceptance: ["One row per invoice", "Includes totals"] },
    } });
  });
  await page.route("**/api/features", (route) => route.fulfill({
    status: 202, json: { id: "d010bcae-84d5-4687-ab0b-a97b516eabb4" },
  }));
  await page.goto("/");
  await page.getByRole("combobox", { name: "Workflow", exact: true }).selectOption("feature-bootstrap");
  await page.getByRole("button", { name: "Create flow", exact: true }).click();
  await page.getByLabel("Flow ID").fill(flowId);
  await page.getByLabel("Flow name").fill("Invoice delivery");
  const autoBugfix = page.getByRole("checkbox", { name: /Automatically start a Bugfix/ });
  await expect(autoBugfix).not.toBeChecked();
  await autoBugfix.check();
  await page.getByLabel("When checks fail").selectOption("verification_failed");
  await page.getByLabel("When review fails").selectOption("verification_failed");
  await page.getByRole("button", { name: "Preview flow" }).click();
  await expect(page.getByText("The draft is valid.", { exact: false })).toBeVisible();
  await expect(page.getByTestId("graph-node-verification_failed")).toBeVisible();
  await expect(page.getByTestId("graph-node-repair")).toHaveCount(0);
  await page.getByRole("button", { name: "Save flow", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "Workflow", exact: true })).toHaveValue(flowId);
  const saved = await page.request.get("/api/graphs/" + flowId);
  expect(await saved.json()).toMatchObject({ version: 1, auto_bugfix: true });

  const form = page.getByRole("region", { name: "OpenSpec change" });
  await form.getByRole("button", { name: "Add workspace" }).click();
  await form.getByLabel("Workspace name").fill("Invoices");
  await form.getByLabel("Root directory").fill("/projects/invoices");
  await form.getByRole("button", { name: "Use workspace" }).click();
  await expect(form.getByRole("combobox", { name: "Project", exact: true })).toHaveValue(workspace.id);
  await expect(form.getByLabel("Runner", { exact: true })).toHaveValue("pi");
  await form.getByLabel("What should change?").fill("Export invoices as CSV.");
  await form.getByRole("button", { name: "Send prompt" }).click();
  await expect(form.getByText("Which fields should the CSV contain?")).toBeVisible();
  await form.getByLabel("What should change?").fill("Include the ID and total for each selected invoice.");
  await form.getByRole("button", { name: "Send prompt" }).click();
  await expect(form.getByLabel("Title", { exact: true })).toHaveValue("Export invoices");
  await form.getByLabel(/Acceptance criteria/).fill("One row per invoice\nIncludes totals\nEmpty selections return only a header");
  await form.getByLabel("Runner", { exact: true }).selectOption("opencode");
  const runIn = form.getByLabel("Run in", { exact: true });
  await expect(runIn).toHaveValue("managed");
  workspaceCreated = true;
  await form.getByRole("button", { name: "Refresh run options" }).click();
  await expect(runIn.getByRole("option", { name: "Staging workspace · jj workspace" })).toHaveCount(1);
  await runIn.selectOption("discovered-staging");
  await expect(form.getByText("/projects/invoices-staging", { exact: true })).toBeVisible();
  await expect(form.getByText("invoice-staging", { exact: true })).toBeVisible();
  await expect(form.getByText(baseSha.slice(0, 12), { exact: true })).toBeVisible();

  const submitted = page.waitForRequest((request) =>
    request.method() === "POST" && new URL(request.url()).pathname === "/api/features");
  await form.getByRole("button", { name: "Start feature" }).click();
  expect((await submitted).postDataJSON()).toEqual({
    project: workspace.id,
    runner: "opencode",
    run_in: "discovered-staging",
    expected_base_sha: baseSha,
    flow_id: flowId,
    flow_version: 1,
    spec: {
      title: "Export invoices",
      brief: "Export selected invoices as CSV.",
      acceptance: ["One row per invoice", "Includes totals", "Empty selections return only a header"],
    },
  });
});

test("opens a styled Bugfix dialog from a failed feature run", async ({ page }) => {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  const id = "55d1a2f0-4e8d-4e5f-9f04-4d1d7ffcf111";
  const now = new Date().toISOString();
  const error = "Node checks exhausted its visit budget of 3.";
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: [] } }));
  await page.route("**/api/feature-runners", (route) => route.fulfill({ json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] } }));
  await page.route(`**/api/runs/${id}`, (route) => route.fulfill({ json: {
    id, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature", status: "failed", step_count: 5,
    error, created_at: now, updated_at: now,
    inputs: { _sdlc_feature: { runner: "pi", spec: { title: "Export invoices", brief: "Export selected rows", acceptance: ["Keep CSV stable"] } } },
  } }));
  await page.route(`**/api/runs/${id}/events`, (route) => route.fulfill({ json: [
    { id: 1, node_id: "checks", step_id: "checks-3", kind: "node.failed", data: { error }, created_at: now },
  ] }));
  await page.route(`**/api/runs/${id}/approvals`, (route) => route.fulfill({ json: [] }));
  await page.route(`**/api/runs/${id}/artifacts`, (route) => route.fulfill({ json: [{
    id: "candidate-artifact", node_id: "package", step_id: "package-1", kind: "feature-commit",
    name: "Candidate commit", data: { commit: "a".repeat(40) }, parent_ids: [], uri: null, created_at: now,
  }] }));
  let preflightCalls = 0;
  await page.route(`**/api/runs/${id}/bugfix/preflight`, (route) => {
    preflightCalls += 1;
    if (preflightCalls === 1) {
      return route.fulfill({
        status: 409, json: { detail: "The project check image must include pytest before starting a Bugfix" },
      });
    }
    return route.fulfill({
      json: { ready: true, image: "sha256:" + "a".repeat(64), image_name: "fixture:check" },
    });
  });
  await page.route(`**/api/runs/${id}/bugfix/suggest`, (route) => {
    expect(route.request().postDataJSON()).toEqual({ runner: "pi" });
    return route.fulfill({
      json: {
        title: "Gate beta on verified trial evidence",
        expected_behavior: "Caller-supplied booleans must not enable beta without verifiable trial records.",
        test_path: "tests/test_transport_gate.py",
        rationale: "Uses the agreed AC-05 blocker.",
      },
    });
  });
  const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === `/api/runs/${id}/bugfix`);
  await page.route(`**/api/runs/${id}/bugfix`, (route) => route.fulfill({
    status: 409, json: { detail: "The saved candidate is no longer available." },
  }));
  await page.goto(`/?run=${id}`);
  const panel = page.getByRole("region", { name: "Recover failed feature" });
  const launcher = panel.getByRole("button", { name: /Start a focused Bugfix/ });
  await expect(launcher).toBeVisible();
  await expect(launcher).toContainText("Use the saved candidate to fix one defect.");
  await launcher.click();
  const dialog = page.getByRole("dialog", { name: "Start a focused Bugfix" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByLabel("Bugfix title")).toBeFocused();
  const start = dialog.getByRole("button", { name: "Start Bugfix with Pi" });
  await expect(dialog.getByRole("alert")).toContainText(
    "The project check image must include pytest before starting a Bugfix",
  );
  await expect(start).toBeDisabled();
  await dialog.getByRole("button", { name: "Retry check" }).click();
  await expect(dialog.getByText("Check image ready (fixture:check) with pytest available.")).toBeVisible();
  await expect(start).toBeEnabled();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await launcher.click();
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Close Bugfix dialog" }).click();
  await expect(dialog).toHaveCount(0);
  await launcher.click();
  await expect(start).toBeEnabled();
  await dialog.getByRole("button", { name: "Suggest with Pi" }).click();
  await expect(dialog.getByLabel("Bugfix title")).toHaveValue("Gate beta on verified trial evidence");
  await expect(dialog.getByLabel("Expected behavior"))
    .toHaveValue("Caller-supplied booleans must not enable beta without verifiable trial records.");
  await expect(dialog.getByLabel("New regression test file")).toHaveValue("tests/test_transport_gate.py");
  await expect(dialog.getByText(/Suggested from open blockers: Uses the agreed AC-05 blocker/)).toBeVisible();
  await start.click();
  await expect(dialog.getByRole("alert")).toHaveText("The saved candidate is no longer available.");
  expect((await submitted).postDataJSON()).toMatchObject({
    spec: {
      title: "Gate beta on verified trial evidence",
      brief: "Caller-supplied booleans must not enable beta without verifiable trial records.",
      acceptance: ["Caller-supplied booleans must not enable beta without verifiable trial records."],
    },
    test_path: "tests/test_transport_gate.py", runner: "pi",
  });
});
