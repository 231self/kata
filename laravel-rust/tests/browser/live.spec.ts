import { expect, test } from '@playwright/test';

test('shows accumulated usage and follows live output newest first', async ({ page }) => {
    const graphs = await (await page.request.get('/api/graphs')).json();
    const graph = graphs.find((item: { id: string }) => item.id === 'feature-bootstrap');
    const usage = {
        input_tokens: 10,
        output_tokens: 3,
        cache_read_input_tokens: 40,
        cache_creation_input_tokens: 7,
        total_tokens: 60,
        calls: 1,
    };
    await page.route('**/api/token-usage', (route) =>
        route.fulfill({ json: { ...usage, total_tokens: 200, input_tokens: 150 } }),
    );
    await page.route('**/api/runs/live', (route) =>
        route.fulfill({
            json: {
                id: 'live',
                graph,
                graph_id: graph.id,
                graph_name: graph.name,
                mode: 'feature',
                status: 'running',
                step_count: 2,
                steps: ['a', 'b'].map((id) => ({
                    id,
                    node_id: 'plan',
                    status: 'succeeded',
                    usage,
                })),
            },
        }),
    );
    await page.route(/\/api\/runs\/live\/(events|approvals|artifacts)$/, (route) => route.fulfill({ json: [] }));
    await page.addInitScript(() => {
        class Source extends EventTarget {
            onmessage?: (event: MessageEvent) => void;
            listener = (event: Event) => this.onmessage?.(event as MessageEvent);
            constructor() {
                super();
                window.addEventListener('runner', this.listener);
            }
            close() {
                window.removeEventListener('runner', this.listener);
            }
        }
        Object.defineProperty(window, 'EventSource', { value: Source });
    });
    await page.goto('/?run=live');
    const tasks = page.getByRole('combobox', { name: 'Task', exact: true });
    await expect(tasks).toHaveValue('latest');
    const totals = page.getByRole('article', { name: 'Token usage' });
    await expect(totals.getByRole('row', { name: /This run/ }).locator('td')).toHaveText([
        '120',
        '20',
        '6',
        '80',
        '14',
        '2',
    ]);
    await expect(
        totals
            .getByRole('row', { name: /All runs/ })
            .locator('td')
            .first(),
    ).toHaveText('200');
    const follow = page.getByRole('button', { name: 'Following live' });
    expect((await tasks.boundingBox())?.height).toBe((await follow.boundingBox())?.height);
    let cursor = 0;
    const emit = (id: string, node: string, check: string) =>
        page.evaluate(
            ({ id, node, check, cursor }) => {
                const frame = {
                    node_id: node,
                    step_id: id,
                    kind: 'check_passed',
                    runner: 'claude',
                    attempt: 1,
                    session: 1,
                    created_at: new Date(1_700_000_000_000 + cursor * 2000).toISOString(),
                    output: {
                        index: 1,
                        count: 2,
                        check,
                        passed: 42,
                        exit_code: 0,
                        stdout: 'private log',
                    },
                };
                window.dispatchEvent(
                    new MessageEvent('runner', { lastEventId: String(cursor), data: JSON.stringify(frame) }),
                );
            },
            { id, node, check, cursor: ++cursor },
        );
    const output = page.getByRole('region', { name: 'Task output' });
    await emit('base', 'baseline', 'Baseline lint');
    await expect(output).toContainText('Baseline lint');
    await emit('candidate', 'checks', 'Candidate tests');
    await expect(output).toContainText('Candidate tests · Check passed · exit 0 · 42 passed');
    await expect(output).not.toContainText('Baseline lint');
    await expect(page.locator('body')).not.toContainText('private log');
    const activity = page.getByRole('list', { name: 'Recent runner activity' });
    const events = activity.getByRole('listitem');
    await emit('candidate', 'checks', 'Candidate lint');
    await expect(events.first()).toContainText('Candidate lint');
    await expect(events.first().locator('time')).toContainText('+2.0s');
    await expect(events.last()).toContainText('Candidate tests');
    await expect(events.last().locator('time')).not.toContainText('+2.0s');
    await expect(output).toHaveText(/Candidate lint[\s\S]*Candidate tests/);

    for (let i = 0; i < 8; i++) await emit('candidate', 'checks', `Check ${i}`);
    await expect(events).toHaveCount(10);
    await activity.evaluate((list) => {
        list.scrollTop = list.scrollHeight;
    });
    await expect.poll(() => activity.evaluate((list) => list.scrollTop)).toBeGreaterThan(0);
    await emit('candidate', 'checks', 'Newest check');
    await expect(events.first()).toContainText('Newest check');
    await expect.poll(() => activity.evaluate((list) => list.scrollTop)).toBe(0);

    await follow.click();
    await emit('retry', 'checks', 'Retry lint');
    await expect(output).toContainText('Newest check');
    await expect(events.first()).toContainText('Newest check');
    await tasks.selectOption('');
    await expect(events.first()).toContainText('Retry lint');
    await expect(events.last()).toContainText('Baseline lint');
    await tasks.selectOption('candidate');
    await expect(events.first()).toContainText('Newest check');
    await tasks.selectOption('base');
    await expect(output).toContainText('Baseline lint');
    await page.getByRole('button', { name: 'Follow live' }).click();
    await expect(output).toContainText('Retry lint');
});
