import { expect, test } from '@playwright/test';

test('shows one pending question and expands one trace result inline', async ({ page }) => {
    const graphs = await (await page.request.get('/api/graphs')).json();
    const graph = graphs.find((item: { id: string }) => item.id === 'feature-bootstrap');
    const question = 'Can you confirm whether the native run was authorized?';
    const diagnosis = 'The offline report does not establish native execution.';
    const finding = 'A required receipt is missing. '.repeat(8).trim();
    const request = { id: 'prompt', question, diagnosis, candidate: 'a'.repeat(40) };
    await page.route('**/api/runs/paused', (route) =>
        route.fulfill({
            json: {
                id: 'paused',
                graph,
                graph_id: graph.id,
                graph_name: graph.name,
                mode: 'feature',
                status: 'needs_human_input',
                step_count: 1,
                input_request: request,
            },
        }),
    );
    await page.route('**/api/runs/paused/events', (route) =>
        route.fulfill({
            json: [
                { kind: 'node.completed', data: { findings: [finding], passed: false } },
                { kind: 'super_god_mode.decision', data: { question, diagnosis, action: 'needs_human' } },
                { kind: 'super_god_mode.input_requested', data: request },
            ].map((event, index) => ({
                ...event,
                node_id: 'repair',
                id: index + 1,
                created_at: new Date().toISOString(),
            })),
        }),
    );
    await page.route(/\/api\/runs\/paused\/(approvals|artifacts)$/, (route) => route.fulfill({ json: [] }));
    await page.goto('/?run=paused');
    const panel = page.getByTestId('input-request-panel');
    await expect(panel.getByText(question)).toBeVisible();
    await expect(page.getByText(question)).toHaveCount(1);
    await expect(page.getByText(diagnosis)).toBeHidden();
    await panel.getByText('Why this is needed').click();
    await expect(page.getByText(diagnosis)).toBeVisible();
    const trace = page.getByLabel('Trace events');
    await trace.getByText('Supervisor decision').click();
    await expect(page.getByText(question)).toHaveCount(1);
    await expect(page.getByText(diagnosis)).toHaveCount(1);
    await trace.getByText('1 review finding').click();
    await expect(trace.getByText(finding)).toHaveCount(1);
    await expect(trace.getByLabel('Human-readable trace')).toHaveCount(1);
    await page.setViewportSize({ width: 375, height: 812 });
    for (const section of [panel, trace, page.getByLabel('Token usage')]) {
        expect(await section.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    }
});
