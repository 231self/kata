import { expect, test } from "@playwright/test";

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

test("imports just the chosen OpenSpec requirement", async ({ page }) => {
  await page.route("**/api/feature-projects", (route) => route.fulfill({
    json: [{ id: "invoices", name: "Invoices", draft_pr: false }],
  }));
  await page.route("**/api/feature-runners", (route) => route.fulfill({
    json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] },
  }));
  await page.route("**/api/feature-projects/invoices/openspec", (route) => route.fulfill({
    json: { changes: ["export-invoices"] },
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
  const submitted = page.waitForRequest((request) => new URL(request.url()).pathname === "/api/features");
  await start.click();
  expect((await submitted).postDataJSON()).toMatchObject({
    project: "invoices", runner: "pi", flow_id: "feature-bootstrap",
    openspec: { change: "export-invoices", digest, requirements: [1] },
  });
});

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
