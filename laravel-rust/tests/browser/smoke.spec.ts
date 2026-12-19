import { expect, test } from '@playwright/test';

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
    await expect(page.locator('body')).toContainText('Laravel Rust v');
    expect(failedLocalRequests).toEqual([]);
    expect(pageErrors).toEqual([]);
});
