// Runs the real Trusty Rex on an empty SQLite database.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

export const apiKey = 'test-key';

async function freePort() {
    const server = createServer().listen(0, '127.0.0.1');
    await once(server, 'listening');
    const { port } = server.address();
    server.close();
    return port;
}

export async function startServer() {
    const directory = mkdtempSync(join(tmpdir(), 'trusty-rex-'));
    const port = await freePort();
    const url = `http://127.0.0.1:${port}`;
    const environment = Object.entries(process.env).filter(
        ([name]) => !/^(POSTGRES|SQLITE|DATABASE)_/.test(name)
    );
    const server = spawn(
        'uv',
        ['run', '--frozen', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', `${port}`],
        {
            cwd: fileURLToPath(new URL('../../..', import.meta.url)),
            env: {
                ...Object.fromEntries(environment),
                ENVIRONMENT: 'dev',
                API_KEY: apiKey,
                DEFAULT_LOGBOOKS: 'car',
                // The app builds "sqlite://" + path, so it needs a second slash
                SQLITE_PATH: `/${directory}/db.sqlite3`,
            },
        }
    );
    let output = '';
    server.stdout.on('data', (data) => (output += data));
    server.stderr.on('data', (data) => (output += data));

    async function stop() {
        if (server.exitCode === null) {
            server.kill();
            await once(server, 'exit');
        }
        rmSync(directory, { recursive: true });
    }

    for (let i = 0; i < 300 && server.exitCode === null; i++) {
        try {
            await fetch(`${url}/openapi.json`);
            return { url, stop };
        } catch {
            await new Promise((resolve) => setTimeout(resolve, 100));
        }
    }

    await stop();
    throw new Error(`Trusty Rex did not start:\n${output}`);
}
