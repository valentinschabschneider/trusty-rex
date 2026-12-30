import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { createRequire } from 'node:module';
import { after, before, test } from 'node:test';

import { TrustyRex, TrustyRexError } from '@valentin.schabschneider/trusty-rex';

import { apiKey, startServer } from './server.mjs';

let server;
before(async () => (server = await startServer()));
after(() => server?.stop());

const connect = (options) => new TrustyRex({ url: server.url, apiKey, ...options });
const newRecord = () => randomUUID();
const isSave = (init) => init.method === 'POST';

/** A fetch whose first saves run into the given faults, one after the other. */
function faultyFetch(...faults) {
    const urls = [];
    const faulty = async (url, init) => {
        if (!isSave(init)) return fetch(url, init);
        urls.push(url);
        const fault = faults.shift();
        return fault ? fault(url, init) : fetch(url, init);
    };
    return Object.assign(faulty, { urls });
}

const refused = async () => {
    throw new TypeError('fetch failed');
};
const lostResponse = async (url, init) => {
    await fetch(url, init);
    throw new TypeError('fetch failed');
};
const status = (code) => async () => new Response('down', { status: code });

test('saves states and returns their history', async () => {
    const cars = connect().logbook('car', { schemaVersion: 3 });
    const record = newRecord();

    const first = await cars.save(record, { name: 'Rex', wheels: [{ size: 1 }] }, { meta: { by: 'me' } });
    const second = await cars.save(record, { name: 'Rex', wheels: [{ size: 2 }] });
    const history = await cars.history(record);

    assert.equal(first.key, record);
    assert.deepEqual(first.meta, { by: 'me' });
    assert.equal(first.schemaVersion, 3);
    assert.ok(first.createdAt instanceof Date);
    assert.deepEqual(history.map((s) => s.id), [first.id, second.id]);
    assert.equal(history[0].diffToPrevious, null);
    assert.deepEqual(history[1].diffToPrevious.valuesChanged, ['wheels[0].size']);
    assert.deepEqual(await cars.latest(record), second);
    assert.ok((await cars.records()).some((r) => r.key === record && r.amountOfStates === 2));
});

test('returns a long history in pages', async () => {
    const cars = connect().logbook('car');
    const record = newRecord();
    const ids = [];
    for (let a = 0; a < 5; a++) ids.push((await cars.save(record, { a })).id);

    const pages = [];
    let page = await cars.history(record, { limit: 2 });
    while (page.length > 0) {
        pages.push(page.map((s) => s.id));
        page = await cars.history(record, { limit: 2, before: page[0].id });
    }

    assert.deepEqual(pages, [ids.slice(3), ids.slice(1, 3), ids.slice(0, 1)]);
    await assert.rejects(cars.history(record, { before: randomUUID() }), { status: 404 });
});

test('compares states and previews changes', async () => {
    const cars = connect().logbook('car');
    const record = newRecord();
    const first = await cars.save(record, { a: 1 });
    const second = await cars.save(record, { a: 1, b: 1 });
    await cars.save(record, { a: 1, b: 1, c: 1 });

    assert.deepEqual((await cars.compare(record, first.id)).dictionaryItemAdded, ['b', 'c']);
    assert.deepEqual((await cars.compare(record, first.id, second.id)).dictionaryItemAdded, ['b']);
    assert.deepEqual((await cars.preview(record, { a: 1, b: 1 })).dictionaryItemRemoved, ['c']);
    assert.equal((await cars.history(record)).length, 3);
});

test('only saves unchanged data if asked to', async () => {
    const record = newRecord();
    const first = await connect().logbook('car').save(record, { a: 1 });

    assert.deepEqual(await connect().logbook('car').save(record, { a: 1 }), first);
    assert.equal((await connect().logbook('car').history(record)).length, 1);

    const second = await connect().logbook('car', { skipUnchanged: false }).save(record, { a: 1 });
    assert.notEqual(second.id, first.id);
});

test('returns what changed when saving', async () => {
    const record = newRecord();
    const save = (data, fetch) =>
        connect(fetch && { fetch }).logbook('car').save(record, data, { includeDiff: true });

    const first = await save({ a: 1 });
    const second = await save({ a: 2 });
    const unchanged = await save({ a: 2 });
    const afterRetry = await save({ a: 2, b: 1 }, faultyFetch(lostResponse));

    assert.equal(first.diffToPrevious, null);
    assert.deepEqual(second.diffToPrevious.valuesChanged, ['a']);
    // The state that was already stored, with its own changes
    assert.deepEqual(unchanged, second);
    assert.deepEqual(afterRetry.diffToPrevious.dictionaryItemAdded, ['b']);
    assert.ok(!('diffToPrevious' in (await connect().logbook('car').save(record, { a: 3 }))));
});

test('returns old and new values and matches list items', async () => {
    const record = newRecord();
    const cars = connect().logbook('car', { includeValues: true, matchBy: 'id' });
    const wheel = (id, size) => ({ id, size });
    const changes = [
        { path: 'wheels[id=2].size', type: 'changed', old: 17, new: 18 },
        { path: 'owner', type: 'added', old: null, new: { firstName: 'Eve' } },
        { path: 'wheels[id=1]', type: 'removed', old: wheel(1, 16), new: null },
    ];

    const first = await cars.save(record, { wheels: [wheel(1, 16), wheel(2, 17)] });
    const next = { wheels: [wheel(2, 18)], owner: { firstName: 'Eve' } };
    const preview = await cars.preview(record, next);
    const saved = await cars.save(record, next, { includeDiff: true });

    assert.deepEqual(preview.changes, changes);
    assert.deepEqual(saved.diffToPrevious.changes, changes);
    assert.deepEqual((await cars.compare(record, first.id)).changes, changes);
    assert.deepEqual((await cars.history(record))[1].diffToPrevious.changes, changes);
    assert.ok(!('changes' in (await connect().logbook('car').compare(record, first.id))));
});

test('an unknown record is empty, an unknown logbook is an error', async () => {
    const client = connect();

    assert.equal(await client.logbook('car').latest('missing'), null);
    assert.deepEqual(await client.logbook('car').history('missing'), []);
    await assert.rejects(client.logbook('missing').latest('r'), {
        name: 'TrustyRexError',
        message: 'Logbook not found',
        status: 404,
    });
    // The wrong address answers 404 too
    await assert.rejects(connect({ url: `${server.url}/other` }).logbook('car').latest('r'), {
        message: 'Not Found',
        status: 404,
    });
});

test('rejects keys that would reach a different address', async () => {
    const cars = connect().logbook('car');

    for (const key of ['', '.', '..', 'a/b']) {
        await assert.rejects(cars.save(key, {}), TrustyRexError);
    }
    const record = `ä b?c#d%2F&${newRecord()}`;
    assert.equal((await cars.save(record, { a: 1 })).key, record);
});

test('retries when the server cannot be reached or is overloaded', async () => {
    const fetch = faultyFetch(refused, status(503));
    const cars = connect({ fetch }).logbook('car');
    const record = newRecord();

    await cars.save(record, { a: 1 });

    assert.equal(fetch.urls.length, 3);
    assert.equal((await cars.history(record)).length, 1);
});

test('does not save twice when only the response got lost', async () => {
    for (const skipUnchanged of [true, false]) {
        const fetch = faultyFetch(lostResponse);
        const cars = connect({ fetch }).logbook('car', { skipUnchanged });
        const record = newRecord();

        const saved = await cars.save(record, { a: 1 });

        const history = await cars.history(record);
        assert.deepEqual(history.map((s) => s.id), [saved.id]);
    }
});

test('does not retry requests that cannot succeed', async () => {
    const fetch = faultyFetch();
    const cars = connect({ fetch, apiKey: 'wrong' }).logbook('car');

    await assert.rejects(cars.save('r', { a: 1 }), { message: 'Invalid api key', status: 403 });
    assert.equal(fetch.urls.length, 1);
});

test('gives up after the timeout, also when the body never ends', async () => {
    const stalled = async (url, { signal }) =>
        new Response(
            new ReadableStream({
                start: (controller) =>
                    signal.addEventListener('abort', () => controller.error(signal.reason)),
            })
        );
    const cars = connect({ fetch: faultyFetch(stalled), timeoutMs: 50, retries: 0 }).logbook('car');
    // An AbortSignal timeout alone does not keep the process running
    const keepAlive = setInterval(() => {}, 1000);

    await assert.rejects(cars.save('r', { a: 1 }), /could not be reached.*timeout/).finally(() =>
        clearInterval(keepAlive)
    );
});

test('says why the server could not be reached', async () => {
    const cars = connect({ url: 'http://127.0.0.1:1', retries: 0 }).logbook('car');

    await assert.rejects(cars.latest('r'), /could not be reached: fetch failed: /);
});

test('send keeps the order of a record and the data as it was', async () => {
    const client = connect({ fetch: faultyFetch(refused) });
    const cars = client.logbook('car');
    const record = newRecord();
    const data = { count: 0 };

    for (; data.count < 5; data.count++) cars.send(record, data);

    assert.equal(await client.flush(), true);
    assert.deepEqual((await cars.history(record)).map((s) => s.data.count), [0, 1, 2, 3, 4]);
});

test('send reports failures instead of throwing', async () => {
    const failed = [];
    const client = connect({
        fetch: faultyFetch(refused),
        retries: 0,
        maxPending: 3,
        onError: (error, { logbook, record }) => {
            failed.push([logbook, record, error.message]);
            throw new Error('from the handler');
        },
    });
    const cars = client.logbook('car');
    const circular = {};
    circular.self = circular;
    const record = newRecord();
    const log = console.error;
    console.error = () => {};

    try {
        cars.send('offline', { a: 1 });
        cars.send('circular', circular);
        cars.send(record, { a: 1 });
        cars.send('too many', { a: 1 });
        await client.flush();
    } finally {
        console.error = log;
    }

    assert.deepEqual(failed.map(([, key]) => key).sort(), ['circular', 'offline', 'too many']);
    assert.equal((await cars.history(record)).length, 1);
});

test('flush stops waiting after the given time', async () => {
    const slow = async (url, init) => {
        await new Promise((resolve) => setTimeout(resolve, 300));
        return fetch(url, init);
    };
    const client = connect({ fetch: faultyFetch(slow) });
    client.logbook('car').send(newRecord(), { a: 1 });

    assert.equal(await client.flush(20), false);
    assert.equal(await client.flush(), true);
});

test('migrates states to the schema version of the logbook', async () => {
    const key = `migrated-${randomUUID()}`;
    const client = connect();
    await client.api.createLogbookV1LogbookPost({ logbookBase: { key } });
    await client.logbook(key).save('r', { name: 'Bob Ray' });
    const people = client.logbook(key, { schemaVersion: 2 });
    const convert = ({ name }) => {
        const [first, last] = name.split(' ');
        return { first, last };
    };

    assert.equal(await people.migrate(convert, { dryRun: true }), 1);
    assert.deepEqual((await people.latest('r')).data, { name: 'Bob Ray' });
    assert.equal(await people.migrate(convert), 1);
    assert.deepEqual((await people.latest('r')).data, { first: 'Bob', last: 'Ray' });
    assert.equal((await people.latest('r')).schemaVersion, 2);
    assert.equal(await people.migrate(convert), 0);
    await assert.rejects(client.logbook(key).migrate(convert), /schemaVersion/);
});

test('can be loaded with require', async () => {
    const required = createRequire(import.meta.url)('@valentin.schabschneider/trusty-rex');
    const cars = new required.TrustyRex({ url: server.url, apiKey }).logbook('car');

    assert.equal((await cars.save(newRecord(), { a: 1 })).data.a, 1);
    await assert.rejects(cars.save('', {}), required.TrustyRexError);
});
