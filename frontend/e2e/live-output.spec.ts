import { expect, test } from "@playwright/test";

const id = "3c487286-6615-4c21-89eb-542fb6a7df03";
const now = new Date().toISOString();

test("opens native runner activity, replays it, and filters to a selected task", async ({ page }) => {
  const graph = await (await page.request.get("/api/graphs/feature-bootstrap")).json();
  let connections = 0;
  await page.route(`**/api/runs/${id}`, (route) => route.fulfill({ json: {
    id, graph, graph_id: graph.id, graph_version: graph.version, mode: "feature", status: "running",
    step_count: 5, error: null, created_at: now, updated_at: now,
    inputs: { _sdlc_feature: { runner: "pi" } },
  } }));
  for (const resource of ["events", "artifacts", "approvals"]) {
    await page.route(`**/api/runs/${id}/${resource}`, (route) => route.fulfill({ json: [] }));
  }
  await page.route(`**/api/runs/${id}/runner-output`, (route) => {
    connections++;
    const events = [
      { id: 1, node_id: "acceptance", step_id: "review/acceptance", kind: "tool_started", tool: "read" },
      { id: 2, node_id: "maintainability", step_id: "review/maintainability", kind: "tool_finished", tool: "grep" },
    ];
    const frames = events.map((event) => `id: fixture:${event.id}\ndata: ${JSON.stringify({
      ...event, attempt: 1, session: 1, runner: "pi", created_at: now,
    })}\n\n`).join("");
    return route.fulfill({ contentType: "text/event-stream", body: frames + "event: end\ndata: {}\n\n" });
  });
  await page.goto(`/?run=${id}`);
  const inspector = page.getByRole("complementary", { name: "Execution inspector" });
  const tab = inspector.getByRole("button", { name: "Live output" });
  await expect(tab).toBeVisible();
  expect(connections).toBe(0);
  await tab.click();
  const panel = inspector.getByRole("region", { name: "Live runner output" });
  await expect(panel.getByText("Tool started · read")).toBeVisible();
  await expect(panel.getByText("Tool finished · grep")).toBeVisible();
  await expect(panel.getByRole("status")).toHaveText("Ended");
  await panel.getByLabel("Task", { exact: true }).selectOption("review/acceptance");
  await expect(panel.getByText("Tool started · read")).toBeVisible();
  await expect(panel.getByText("Tool finished · grep")).toHaveCount(0);
  expect(connections).toBe(1);
});
