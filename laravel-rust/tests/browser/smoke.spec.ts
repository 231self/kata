import { expect, test } from '@playwright/test';
import { checkFailureLabel, checkFailures, toolIssues } from '../../resources/js/dashboard/checkFailures';

test('shows tool locations without inventing failed tests or coordinates', () => {
    const diagnostic = { signals: [
        { tool: 'ruff', code: 'F811', kind: 'redefinition', location: { path: 'src/a.py', line: 179, column: 29 } },
        { tool: 'prettier', code: 'format', kind: 'formatting', location: { path: 'app.ts' } },
        { kind: 'unhandled_error' },
    ] };
    expect(checkFailures(diagnostic)).toEqual([]);
    expect(toolIssues(diagnostic)).toEqual(['ruff · F811 · redefinition · src/a.py:179:29', 'prettier · format · formatting · app.ts']);
    expect(checkFailureLabel(diagnostic)).toBe(toolIssues(diagnostic)[0]);
});

test('serves a working same-origin Inertia page offline', async ({ page }) => {
    const pageErrors: string[] = [];
    const failedLocalRequests: string[] = [];
    page.on('pageerror', (error) => pageErrors.push(error.message));
    page.on('response', (response) => {
        const url = new URL(response.url());
        if (url.hostname === '127.0.0.1' && response.status() >= 400) {
            failedLocalRequests.push(`${response.status()} ${url.pathname}`);
        }
    });

    await page.goto('/', { waitUntil: 'domcontentloaded' });

    await expect(page.locator('main')).toBeVisible();
    await expect(page.locator('body')).toContainText('Kata');
    await expect(page.locator('footer.kata-version')).toHaveText(/^Kata v\d+\.\d+\.\d+(?: · [0-9a-f]{8})?$/i);
    await expect(page.getByTestId('project-contract-status')).toHaveText('Contract ready');
    await page.getByLabel('Project', {exact:true}).selectOption('messages');
    await page.getByRole('button', {name:'Import OpenSpec change'}).click();
    await page.getByLabel('Existing OpenSpec change').selectOption('message');
    await page.getByRole('checkbox', {name:/Change message/}).check();
    await expect(page.getByRole('checkbox', {name:/Other display/})).toBeDisabled();
    await page.getByRole('button', {name:'Clear selection'}).click();
    await expect(page.getByRole('checkbox', {name:/Other display/})).toBeEnabled();
    await page.getByRole('checkbox', {name:/Change message/}).check();
    await page.getByRole('button', {name:'Start feature'}).click();
    await expect(page.getByTestId('run-status')).toContainText('Awaiting approval', {timeout:15000});
    const checksNode = page.getByTestId('graph-node-checks');
    await expect(checksNode.locator('.node-status--complete')).toBeVisible();
    await expect(checksNode).not.toContainText('Complete');
    const outcomeNode = page.getByTestId('graph-node-outcome_review');
    await expect(outcomeNode).toHaveClass(/is-approval-needed/);
    await expect(outcomeNode.locator('.node-status')).toHaveAttribute('aria-label', 'Approval needed');
    const graphStage = page.getByTestId('workflow-graph');
    await expect(graphStage).toHaveClass(/is-approval-pending/);
    await expect(graphStage).toHaveCSS('background-color', 'rgb(255, 247, 230)');
    await expect(graphStage.locator('.react-flow')).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
    await page.getByText('Live output', {exact:true}).first().click();
    await expect(page.getByLabel('Recent runner activity')).toContainText('Runner finished');
    await page.getByText('Outcome', {exact:true}).first().click();
    await expect(page.getByText('src/message', {exact:true}).first()).toBeVisible();
    const openFile = page.getByLabel('Open src/message in default editor');
    await expect(openFile).toBeVisible();
    await expect(openFile).toHaveText('');
    await expect(openFile.locator('svg')).toBeVisible();
    await page.getByText('src/message', {exact:true}).first().click();
    await expect(page.locator('.outcome-diff')).toContainText('+after');
    const openDiff = page.getByLabel('Open diff for src/message in default diff viewer');
    await expect(openDiff).toHaveText('');
    await openDiff.click();
    await expect(page.getByText('Opened diff for src/message in the default diff viewer.')).toBeVisible();
    await page.getByText('Trace', {exact:true}).first().click();
    await page.getByLabel('Reviewer name').fill('Fixture operator');
    const download = page.waitForEvent('download');
    await page.getByRole('button', {name:'Accept outcome'}).click();
    expect((await download).suggestedFilename()).toMatch(/^feature-.*\.patch$/);
    await expect(page.getByTestId('run-status')).toContainText('Converged');
    await page.getByText('Outcome', {exact:true}).first().click();
    await expect(page.getByText('src/message', {exact:true}).first()).toBeVisible();
    await expect(page.getByRole('heading',{name:'Spec progress'})).toBeVisible();
    await page.getByText('Chain', {exact:true}).first().click();
    await expect(page.getByLabel('Run chain')).toContainText('Original run');
    await page.reload();
    await expect(page.getByTestId('run-status')).toContainText('Converged');
    await page.getByRole('button', {name:/Run history/}).click();
    await page.getByRole('button', {name:/Open run /}).click();
    await page.getByRole('button', {name:/Run history/}).click();
    await page.getByRole('checkbox', {name:/Select run /}).check();
    await page.getByRole('button', {name:'Delete selected'}).click();
    await page.getByRole('alertdialog').getByRole('button', {name:'Delete'}).click();
    await expect(page.getByText('Deleted 1 run.')).toBeVisible();
    expect(failedLocalRequests).toEqual([]);
    expect(pageErrors).toEqual([]);
});

test('saves a flow and links a failed run to a fresh retry', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByRole('button', {name:'Create flow'}).click();
    await page.getByText('Graph declaration (JSON)').click();
    const editor = page.getByLabel('Workflow JSON');
    const draft = await editor.inputValue();
    await editor.fill('{');
    await page.getByRole('button', {name:'Preview flow'}).click();
    await expect(page.getByRole('alert').first()).toBeVisible();
    await editor.fill(draft);
    await page.getByRole('button', {name:'Save flow'}).click();
    await expect(page.getByRole('heading', {name:'Custom feature flow'})).toBeVisible();
    await page.getByLabel('Title', {exact:true}).fill('block');
    await page.getByLabel('Feature brief').fill('Exercise a failed review');
    await page.getByLabel('Acceptance criteria').fill('Must pass review');
    await page.getByRole('button', {name:'Start feature'}).click();
    await expect(page.getByTestId('run-status')).toHaveText('Failed', {timeout:15000});
    await expect(page.locator('[data-node-status="failed"]').first()).toBeVisible();
    const original = new URL(page.url()).searchParams.get('run')!;
    await page.getByRole('button', {name:'Retry from start'}).click();
    await expect(page).not.toHaveURL(new RegExp(original));
    await expect(page.getByTestId('run-status')).toHaveText('Failed', {timeout:15000});
    await page.getByText('Chain', {exact:true}).first().click();
    await expect(page.getByLabel('Run chain')).toContainText(`Continued from ${original.slice(0,8)}`);
    expect(errors).toEqual([]);
});
