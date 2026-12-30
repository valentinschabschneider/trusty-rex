# Trusty Rex

Save data to [Trusty Rex](https://github.com/valentinschabschneider/trusty-rex) and forget about it. Needs Trusty Rex 0.6.0 and Node.js 20 or newer.

```bash
npm install @valentin.schabschneider/trusty-rex
```

```typescript
import { TrustyRex } from '@valentin.schabschneider/trusty-rex';

interface Car {
	name: string;
	wheels: { size: number }[];
}

const trustyRex = new TrustyRex({ url: 'http://localhost:8000', apiKey: 'changethis' });
const cars = trustyRex.logbook<Car>('car', { schemaVersion: 1 });

cars.send('42', { name: 'Rex', wheels: [{ size: 17 }] });
```

## Saving

- **`send(record, data)`** saves in the background. It never throws, so your app keeps working when Trusty Rex does not.
- **`await save(record, data)`** returns the saved state and throws a `TrustyRexError` if it fails.

`save` also returns `diffToPrevious` if you pass `{ includeDiff: true }`. If nothing changed, you get the stored state with the changes it made. This needs Trusty Rex 0.8.0.

Both take `{ meta }` as a third argument, for example to store who made the change. Data that equals the latest state is not saved again, even if `meta` differs. Set `skipUnchanged: false` on the logbook to save it anyway.

Failed attempts are repeated 3 times, and states of the same record are saved in the order of the calls. A repeated attempt never saves data that equals the latest state, so that a lost response does not lead to a duplicate.

States that `send` is still working on are only kept in memory. If Trusty Rex stays unreachable or the process ends, they are lost. Wait for them before exiting, and use `onError` to handle the ones that failed:

```typescript
const trustyRex = new TrustyRex({
	url: 'http://localhost:8000',
	apiKey: 'changethis',
	onError: (error, { logbook, record }) => logger.error({ error, logbook, record })
});

process.on('SIGTERM', async () => {
	await trustyRex.flush(5000);
	process.exit();
});
```

| Option       | Default       |                                                     |
| ------------ | ------------- | --------------------------------------------------- |
| `timeoutMs`  | 10000         | Time limit of a single attempt                      |
| `retries`    | 3             | Attempts after the first one failed                 |
| `maxPending` | 1000          | How many `send` calls may wait, further ones fail   |
| `onError`    | logs an error | Called with everything that `send` could not save   |

## Reading and comparing

```typescript
await cars.latest('42'); // null if there is none
await cars.history('42'); // oldest first, each with diffToPrevious
await cars.history('42', { limit: 50 }); // only the newest 50
await cars.compare('42', olderId, newerId); // newerId defaults to the latest state
await cars.preview('42', car); // what saving would change
await cars.records();
```

To page through a long history, pass the `id` of the first state you got as `before`, together with `limit`. An empty result means that there are no older ones. This needs Trusty Rex 0.8.0, older versions ignore both and return everything.

Diffs contain paths such as `wheels[0].size`. Two options of the logbook change what they contain, both need Trusty Rex 0.8.0:

```typescript
const cars = trustyRex.logbook<Car>('car', { includeValues: true, matchBy: 'id' });

(await cars.compare('42', olderId)).changes;
// [{ path: 'wheels[id=2].size', type: 'changed', old: 17, new: 18 }]
```

- **`includeValues`** adds `changes`, a list with the old and new values.
- **`matchBy`** compares list items that have the same value in this field, instead of by position. Without it, removing the first item of a list shows all later ones as changed.

Data is stored as JSON, so a `Date` comes back as a string.

## Changing the type of your data

Increase `schemaVersion` and convert what is already stored, before saving with the new type:

```typescript
const cars = trustyRex.logbook<NewCar>('car', { schemaVersion: 2 });

await cars.migrate(({ name, ...rest }) => ({ ...rest, title: name }));
```

Pass `{ dryRun: true }` as the second argument to run the conversion without saving anything.

## Everything else

`trustyRex.api` is the generated client, with the same URL, key, timeout and retries.
