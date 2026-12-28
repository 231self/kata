import { expect, test } from '@playwright/test';

test('whole-spec authority is explicit and can be cancelled before dispatch', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    const starts: unknown[] = [];
    await page.route('**/api/supervisors', async route => {
        starts.push(route.request().postDataJSON());
        await route.fulfill({status: 409, json: {detail: 'Synthetic handoff declined'}});
    });
    await page.goto('/');
    await page.getByRole('combobox', { name: 'Workflow', exact: true }).selectOption('spec-supervisor');
    await page.getByLabel('Project', {exact: true}).selectOption('messages');
    await page.getByRole('button', { name: 'From workspace' }).click();
    await page.getByLabel('Existing OpenSpec change').selectOption('message');
    await expect(page.getByText('2 of 2 selected', {exact:false})).toBeVisible();
    const checkbox = page.getByRole('checkbox', {name:/Other display/});
    await expect(checkbox).toBeChecked();
    await expect(checkbox).toBeDisabled();
    const start = page.getByRole('button', {name:'Start Supervisor'});
    page.once('dialog', dialog => dialog.dismiss());
    await start.click();
    expect(starts).toHaveLength(0);
    page.once('dialog', async dialog => {
        expect(dialog.message()).toContain('committed locally');
        await dialog.accept();
    });
    await start.click();
    await expect(page.getByText('Synthetic handoff declined')).toBeVisible();
    expect(starts).toEqual([expect.objectContaining({
        authorization:'verified-local-commits', flow_id:'feature-bootstrap',
        openspec:expect.objectContaining({requirements:[1,2],change:'message'}),
    })]);
    expect(errors).toEqual([]);
});

test('a blocked real feature links back to its supervisor without an operator approval form', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto('/');
    await page.getByRole('combobox', { name: 'Workflow', exact: true }).selectOption('spec-supervisor');
    await page.getByLabel('Project', { exact: true }).selectOption('messages');
    await expect(page.getByRole('heading', { name: 'Hand off a complete OpenSpec' })).toBeVisible();
    await page.getByRole('button', { name: 'Upload or paste Markdown' }).click();
    await page.getByLabel('Paste spec.md contents').fill(
        '## ADDED Requirements\n\n### Requirement: safety-stop\nThe message SHALL change.\n',
    );
    await page.getByRole('button', { name: 'Preview requirements' }).click();
    page.once('dialog', dialog => dialog.accept());
    await page.getByRole('button', { name: 'Start Supervisor' }).click();
    await expect(page.getByTestId('run-status')).toHaveText('Failed', { timeout: 20000 });
    const progress = page.getByLabel('Supervisor progress');
    await expect(progress).toContainText('0 of 1 committed');
    await progress.getByRole('button').click();
    await expect(page.getByLabel('Reviewer name')).toHaveCount(0);
    await page.getByRole('button', { name: /View Supervisor/ }).click();
    await expect(progress).toBeVisible();
    expect(errors).toEqual([]);
});
