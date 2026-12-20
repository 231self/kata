import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { defineConfig } from '@playwright/test';

const home = process.env.HOME ?? '/check-home';
const binary = process.env.KATA_RUST_BINARY ?? join(home, 'target/debug/kata-laravel-rust');
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ?? (existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined);

export default defineConfig({
    testDir: './tests/browser',
    fullyParallel: false,
    workers: 1,
    reporter: 'line',
    use: {
        baseURL: 'http://127.0.0.1:8000',
        headless: true,
        launchOptions: executablePath
            ? { executablePath, args: ['--no-sandbox', '--disable-dev-shm-usage'] }
            : {},
    },
    webServer: {
        command: `python3 contracts/browser_server.py ${JSON.stringify(binary)}`,
        url: 'http://127.0.0.1:8000/',
        reuseExistingServer: false,
        timeout: 120_000,
    },
});
