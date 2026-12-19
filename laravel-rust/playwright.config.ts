import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { defineConfig } from '@playwright/test';

const home = process.env.HOME ?? '/check-home';
const binary = process.env.KATA_RUST_BINARY ?? join(home, 'target/debug/kata-laravel-rust');
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
    ?? (existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined);
const database = `/tmp/kata-laravel-rust-browser-${process.pid}.sqlite`;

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
        command: [
            'env',
            'APP_ENV=testing',
            'APP_DEBUG=true',
            'APP_KEY=base64:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=',
            'APP_URL=http://127.0.0.1:8000',
            'DB_CONNECTION=sqlite',
            `DATABASE_URL=sqlite:${database}`,
            'SESSION_DRIVER=memory',
            'CACHE_STORE=memory',
            'QUEUE_CONNECTION=database',
            'BROADCAST_CONNECTION=discard',
            'MAIL_MAILER=log',
            'INERTIA_SSR=false',
            'OTEL_SDK_DISABLED=true',
            JSON.stringify(binary),
        ].join(' '),
        url: 'http://127.0.0.1:8000/',
        reuseExistingServer: false,
        timeout: 120_000,
    },
});
