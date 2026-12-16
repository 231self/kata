import { expect, test, type Page } from "@playwright/test";

const succeeded = "d56cf3d9-4262-5b6a-bd17-f36f4a41a66f";
const failed = "cc77df83-cf21-5d91-b37c-1e7e25e70013";
const now = new Date().toISOString();
const earlier = new Date(Date.now() - 3_600_000).toISOString();

async function mockHistory(page: Page) {
  const graphs = await (await page.request.get("/api/graphs")).json();
  const graph = graphs.find((item: { id: string }) => item.id === "sdlc-demo");
  let history = [
      {
        id: succeeded, graph_id: "feature-bootstrap", graph_name: "Feature delivery", graph_version: 2,
        mode: "feature", status: "succeeded", step_count: 12, created_at: now, updated_at: now, error: null,
        project: { id: "workspace-stratus", name: "Stratus" },
        title: "build-stratus-edge-suite", runner: "pi", planner_model: null,
        node_models: { repair: { model: "openai-codex/gpt-6.3-astra", effort: null } },
        base_sha: "56191bbf84c30115aa32e3dc0422d1576bffd242", acceptance_count: 2,
        openspec_change: "build-stratus-edge-suite",
        lineage: { kind: "proceed", source_run: failed },
        handoff: "commit",
        approvals: [{
          id: "approval-1", node_id: "outcome_review", status: "approved",
          actor: "Ada", reason: "Green evidence", handoff: "commit",
          created_at: now, decided_at: now,
        }],
        artifact_count: 39,
      },
      {
        id: failed, graph_id: "sdlc-demo", graph_name: "Software delivery with feedback", graph_version: 1,
        mode: "demo", status: "failed", step_count: 8, created_at: earlier, updated_at: earlier,
        error: "Node repair exhausted its visit budget of 3.",
        project: null, title: null, runner: null, planner_model: null, node_models: {},
        base_sha: null, acceptance_count: 0, openspec_change: null, lineage: null, handoff: null,
        approvals: [], artifact_count: 6,
      },
  ];

  await page.route("**/api/feature-projects", (route) => route.fulfill({ json: [] }));
  await page.route("**/api/feature-runners", (route) =>
    route.fulfill({ json: { default: "pi", runners: [{ id: "pi", name: "Pi", available: true }] } }));
  await page.route("**/api/feature-workspaces/config", (route) => route.fulfill({ json: { roots: [] } }));
  await page.route("**/api/runs/history*", (route) => route.fulfill({ json: history }));
  await page.route("**/api/runs", (route) => route.fulfill({
    json: [
      { id: succeeded, graph_id: "sdlc-demo", graph_version: graph.version, mode: "demo", status: "succeeded",
        step_count: 12, created_at: now, updated_at: now },
      { id: failed, graph_id: "sdlc-demo", graph_version: graph.version, mode: "demo", status: "failed",
        step_count: 8, created_at: earlier, updated_at: earlier },
    ],
  }));
  for (const [id, status, created] of [[succeeded, "succeeded", now], [failed, "failed", earlier]] as const) {
    await page.route(`**/api/runs/${id}`, (route) => route.fulfill({
      json: {
        id, graph, graph_id: graph.id, graph_version: graph.version, mode: "demo", status,
        step_count: 8, error: null, created_at: created, updated_at: created,
      },
    }));
    await page.route(`**/api/runs/${id}/events`, (route) => route.fulfill({ json: [] }));
    await page.route(`**/api/runs/${id}/artifacts`, (route) => route.fulfill({ json: [] }));
    await page.route(`**/api/runs/${id}/approvals`, (route) => route.fulfill({ json: [] }));
  }
  return { remove(ids: string[]) { history = history.filter((entry) => !ids.includes(entry.id)); } };
}

test("opens an in-depth run history with filters, details, lineage, and navigation", async ({ page }) => {
  await mockHistory(page);
  await page.goto("/");

  const historyButton = page.getByRole("button", { name: /Run history/ });
  await expect(historyButton).toContainText("2");
  await historyButton.click();

  const dialog = page.getByRole("dialog", { name: "Run history" });
  await expect(dialog).toBeVisible();
  await expect(dialog.getByTestId("history-total")).toHaveText("2");
  const list = dialog.locator(".history-list");
  await expect(list.getByText("build-stratus-edge-suite")).toBeVisible();
  await expect(list.getByText("Software delivery with feedback")).toBeVisible();
  await expect(list.getByText("Stratus", { exact: true })).toBeVisible();
  await expect(list.getByText("Node repair exhausted its visit budget of 3.")).toBeVisible();
  await expect(list.getByText("Continued from cc77df83")).toBeVisible();

  // Search narrows across ids, features, projects, reviewers and errors.
  const search = dialog.getByLabel("Search run history");
  await search.fill("stratus");
  await expect(list.getByText("build-stratus-edge-suite")).toBeVisible();
  await expect(list.getByText("Software delivery with feedback")).toHaveCount(0);
  await search.fill("");

  // Status and project filters combine.
  await dialog.getByLabel("Filter by status").selectOption("failed");
  await expect(list.getByText("Software delivery with feedback")).toBeVisible();
  await expect(list.getByText("build-stratus-edge-suite")).toHaveCount(0);
  await dialog.getByLabel("Filter by status").selectOption("all");
  await dialog.getByLabel("Filter by project").selectOption("workspace-stratus");
  await expect(list.getByText("build-stratus-edge-suite")).toBeVisible();
  await expect(list.getByText("Software delivery with feedback")).toHaveCount(0);
  await dialog.getByLabel("Filter by project").selectOption("all");

  // Details expose run metadata, step models, lineage and the recorded approval.
  await dialog.getByRole("button", { name: `Show details for run ${succeeded.slice(0, 8)}` }).click();
  const details = dialog.locator(`.history-item[data-run-id="${succeeded}"] .history-details`);
  await expect(details.getByText(succeeded)).toBeVisible();
  await expect(details.getByText("56191bbf84c3")).toBeVisible();
  await expect(details.getByText("openai-codex/gpt-6.3-astra")).toBeVisible();
  await expect(details.getByText("Ada — Green evidence")).toBeVisible();
  await expect(details.getByText("Apply patch and commit to base branch")).toBeVisible();
  await expect(details.getByText("Continued from")).toBeVisible();
  await expect(details.getByRole("button", { name: /Open in dashboard/ })).toBeVisible();

  // The full error is available for failed runs.
  await dialog.getByRole("button", { name: `Show details for run ${failed.slice(0, 8)}` }).click();
  await expect(dialog.locator(`.history-item[data-run-id="${failed}"] .history-error-full pre`))
    .toHaveText("Node repair exhausted its visit budget of 3.");

  // Selecting a run navigates the dashboard and closes the drawer.
  await dialog.getByRole("button", { name: `Open run ${failed.slice(0, 8)}` }).click();
  await expect(dialog).toHaveCount(0);
  await expect.poll(() => new URL(page.url()).searchParams.get("run")).toBe(failed);

  // Escape closes an open drawer.
  await historyButton.click();
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
});

test("deletes selected runs and all finished runs from history", async ({ page }) => {
  const mock = await mockHistory(page);
  const calls: unknown[] = [];
  await page.route("**/api/runs/delete", async (route) => {
    const payload = route.request().postDataJSON();
    calls.push(payload);
    const deleted = payload.all ? [succeeded, failed] : payload.ids;
    mock.remove(deleted);
    await route.fulfill({ json: { deleted, skipped: [] } });
  });
  await page.goto("/");
  await page.getByRole("button", { name: /Run history/ }).click();
  const dialog = page.getByRole("dialog", { name: "Run history" });
  const first = dialog.locator(`.history-item[data-run-id="${succeeded}"]`);
  await dialog.getByLabel(`Select run ${succeeded.slice(0, 8)}`).check();
  await expect(dialog.getByText("1 selected")).toBeVisible();
  await dialog.getByRole("button", { name: "Delete selected" }).click();
  const confirm = dialog.getByRole("alertdialog", { name: "Confirm deleting run history" });
  await expect(confirm).toContainText("Delete 1 selected run?");
  await confirm.getByRole("button", { name: "Cancel" }).click();
  await expect(confirm).toHaveCount(0);
  await expect(first).toBeVisible();

  await dialog.getByRole("button", { name: "Delete selected" }).click();
  await dialog.getByRole("alertdialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect(first).toHaveCount(0);
  await expect(dialog.getByText("Deleted 1 run.")).toBeVisible();
  expect(calls[0]).toEqual({ ids: [succeeded] });
  await expect(dialog.locator(`.history-item[data-run-id="${failed}"]`)).toBeVisible();

  await dialog.getByRole("button", { name: "Delete all" }).click();
  await dialog.getByRole("alertdialog").getByRole("button", { name: "Delete", exact: true }).click();
  await expect(dialog.locator(".history-item")).toHaveCount(0);
  expect(calls[1]).toEqual({ all: true });
});
