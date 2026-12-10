import { expect, test } from "@playwright/test";

test("authors an OpenSpec change, saves a flow, registers a workspace, and chooses a runner", async ({ page }) => {
  const workspace = { id: "workspace-invoices", name: "Invoices", draft_pr: false };
  const flowId = "feature-flow-browser-" + Date.now();
  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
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
  await page.getByLabel("When checks fail").selectOption("verification_failed");
  await page.getByLabel("When review fails").selectOption("verification_failed");
  await page.getByRole("button", { name: "Preview flow" }).click();
  await expect(page.getByText("The draft is valid.", { exact: false })).toBeVisible();
  await expect(page.getByTestId("graph-node-verification_failed")).toBeVisible();
  await expect(page.getByTestId("graph-node-repair")).toHaveCount(0);
  await page.getByRole("button", { name: "Save flow", exact: true }).click();
  await expect(page.getByRole("combobox", { name: "Workflow", exact: true })).toHaveValue(flowId);
  const saved = await page.request.get("/api/graphs/" + flowId);
  expect((await saved.json()).version).toBe(1);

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

  const submitted = page.waitForRequest((request) =>
    request.method() === "POST" && new URL(request.url()).pathname === "/api/features");
  await form.getByRole("button", { name: "Start feature" }).click();
  expect((await submitted).postDataJSON()).toEqual({
    project: workspace.id,
    runner: "opencode",
    flow_id: flowId,
    flow_version: 1,
    spec: {
      title: "Export invoices",
      brief: "Export selected invoices as CSV.",
      acceptance: ["One row per invoice", "Includes totals", "Empty selections return only a header"],
    },
  });
});
