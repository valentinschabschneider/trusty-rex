// Tests the migrateLogbook helper of the TypeScript client against a fake API.
// Run with: node --test tests/migrateLogbook.test.mjs
import assert from 'node:assert/strict';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { after, test } from 'node:test';
import { pathToFileURL } from 'node:url';

const template = new URL(
    '../api-clients/typescript-fetch/templates/migrateLogbook.mustache',
    import.meta.url
);
const directory = mkdtempSync(join(tmpdir(), 'migrate-logbook-'));
after(() => rmSync(directory, { recursive: true }));

const file = join(directory, 'migrateLogbook.mts');
writeFileSync(file, readFileSync(template, 'utf8').replaceAll('{{importFileExtension}}', ''));
const { migrateLogbook } = await import(pathToFileURL(file).href);

function fakeApi(versions) {
    const states = versions.map((schemaVersion, i) => ({
        id: String(i).padStart(3, '0'),
        key: `r${i}`,
        data: { old: i },
        schemaVersion,
    }));
    const saved = [];

    return {
        states,
        saved,
        async getLogbookStatesV1LogbookLogbookKeyStateGet(request) {
            assert.equal(request.logbookKey, 'car');
            return states
                .filter((s) => s.schemaVersion === null || s.schemaVersion < request.schemaVersionBelow)
                .filter((s) => request.after === undefined || s.id > request.after)
                .slice(0, request.limit)
                .map((s) => ({ ...s }));
        },
        async migrateLogbookStatesV1LogbookLogbookKeyStatePatch({ logbookKey, migrateStates }) {
            assert.equal(logbookKey, 'car');
            saved.push(migrateStates.states.length);
            for (const { id, data } of migrateStates.states) {
                const state = states.find((s) => s.id === id);
                state.data = data;
                state.schemaVersion = migrateStates.schemaVersion;
            }
        },
    };
}

const migrate = (data) => ({ new: data.old });

test('migrates all older states in batches', async () => {
    const api = fakeApi([null, 0, 1, 2, null, 1, 3]);

    const migrated = await migrateLogbook(api, 'car', { to: 2, migrate, batchSize: 2 });

    assert.equal(migrated, 5);
    assert.deepEqual(api.saved, [2, 2, 1]);
    assert.deepEqual(api.states.map((s) => s.schemaVersion), [2, 2, 2, 2, 2, 2, 3]);
    assert.deepEqual(api.states[0].data, { new: 0 });
    assert.deepEqual(api.states[3].data, { old: 3 });
});

test('dry run calls migrate for every state once and saves nothing', async () => {
    const api = fakeApi([null, null, null]);
    const seen = [];

    const migrated = await migrateLogbook(api, 'car', {
        to: 1,
        batchSize: 2,
        dryRun: true,
        migrate: (data, state) => {
            seen.push(state.key);
            return data;
        },
    });

    assert.equal(migrated, 3);
    assert.deepEqual(seen, ['r0', 'r1', 'r2']);
    assert.deepEqual(api.saved, []);
});

test('names the failing state and continues with the rest when run again', async () => {
    const api = fakeApi([null, null, null, null]);
    const failing = (data) => {
        if (data.old === 3) throw new Error('unexpected data');
        return migrate(data);
    };

    await assert.rejects(
        migrateLogbook(api, 'car', { to: 1, migrate: failing, batchSize: 2 }),
        /state 003 of record "r3" failed: unexpected data/
    );
    assert.deepEqual(api.states.map((s) => s.schemaVersion), [1, 1, null, null]);

    assert.equal(await migrateLogbook(api, 'car', { to: 1, migrate }), 2);
    assert.deepEqual(api.states.map((s) => s.data), [0, 1, 2, 3].map((i) => ({ new: i })));
});

test('also migrates states saved with the old schema while it is running', async () => {
    const api = fakeApi([null, null]);
    let added = false;

    const migrated = await migrateLogbook(api, 'car', {
        to: 1,
        migrate: (data) => {
            if (!added) {
                added = true;
                // Sorts before the states that were already read
                api.states.unshift({ id: '!', key: 'late', data: { old: 9 }, schemaVersion: null });
            }
            return migrate(data);
        },
    });

    assert.equal(migrated, 3);
    assert.deepEqual(api.states[0].data, { new: 9 });
});
