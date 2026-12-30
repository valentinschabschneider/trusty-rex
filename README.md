<p align="center">
	<img src="docs/logo.png" alt="elliot logo" height="300px" style="margin-left: 4%;" />
</p>

# Trusty Rex

Docker image can be found on [Docker Hub](https://hub.docker.com/r/valentinschabschneider/trusty-rex).

## Using it from TypeScript

```typescript
import { TrustyRex } from '@valentin.schabschneider/trusty-rex';

const trustyRex = new TrustyRex({ url: 'http://localhost:8000', apiKey: 'changethis' });
const cars = trustyRex.logbook<Car>('car');

cars.send('42', car);
```

The [package](packages/typescript/README.md) also reads the history, compares states and migrates them. It is built on a [generated client](https://www.npmjs.com/package/@valentin.schabschneider/trusty-rex-typescript-fetch-client), which can be used on its own.

## Comparing states

Comparing, previewing, the history and saving with `include_diff=true` return the paths of what changed. These parameters work for all of them:

- **`notation=dot`** writes paths as `wheels[0].size` instead of `root['wheels'][0]['size']`.
- **`include_values=true`** adds a list with the old and new values:

  ```json
  "changes": [
    { "path": "price", "type": "changed", "old": 19900, "new": 18500 },
    { "path": "owner", "type": "added", "old": null, "new": { "name": "Eve" } }
  ]
  ```

- **`match_by=id`** compares list items that have the same `id`, or any other field, instead of by position. Otherwise, removing the first item of a list shows all later ones as changed. Paths then look like `wheels[id=2].size`, and a list whose items only changed places is `reordered`. A list is still compared by position if an item lacks the field or two items have the same value. This does not affect `prevent_no_changes`.

## Seeing what a save changed

Add `include_diff=true` when saving a state, and the response has a `diff_to_previous` like in the history. It is `null` if nothing changed or it is the first state. Together with `prevent_no_changes=true`, unchanged data is still rejected.

## Reading a long history

`GET /v1/logbook/{logbook_key}/record/{record_key}/state` returns every state of a record and compares each with the previous one, which gets slow with hundreds of states. Add `limit=50` to get only the newest 50, still oldest first. Pass the `id` of the first one as `before` to get the 50 before it, until the result is empty.

## Migrating stored states to a new schema

When the schema of your data changes, old states can be converted so that comparisons with new ones stay useful:

1. Send a `schema_version` number with every state you save. States without one count as the oldest.
2. Read the states that are left with `GET /v1/logbook/{logbook_key}/state?schema_version_below=2`. Pass the last `id` of a page as `after` to get the next one.
3. Convert them and send them back with `PATCH /v1/logbook/{logbook_key}/state`. Every request saves all of its states or none.

```json
{
  "schema_version": 2,
  "states": [{ "id": "…", "data": { "first": "Bob", "last": "Ray" } }]
}
```

Migrate before saving states with the new schema. Otherwise `prevent_no_changes` counts the schema change as a change.

The `id` and `created_at` of a state stay the same. What was stored before a state was first changed is kept, and `include_original=true` adds it to the list of states.

In TypeScript, `migrate` of the package does steps 2 and 3, or `migrateLogbook` if you use the generated client on its own.

## Deleting personal data

Old versions count as stored data too, so keep these in mind if you store personal data:

- **Expiry:** `PATCH /v1/logbook/{logbook_key}` with `{ "retention_days": 90 }` deletes every state 90 days after it was saved, including the latest one of a record. This runs at startup and then every hour, and cannot be undone. `null` turns it off, which is the default.
- **A whole record:** `DELETE /v1/logbook/{logbook_key}/record/{record_key}` deletes all of its states.
- **Parts of a state:** changing a state keeps the original. Afterwards, call `DELETE /v1/logbook/{logbook_key}/record/{record_key}/original` to delete the originals of that record, or `DELETE /v1/logbook/{logbook_key}/original` for the whole logbook.

Do not use personal data as a record key, because keys are part of the URL and end up in access logs. Database backups need their own expiry.

## API keys

The `API_KEY` setting is the main key, which can do everything. Give each project its own key instead, limited to its logbooks:

```bash
curl -X POST http://localhost:8000/v1/api-key \
  -H "x-api-key: $API_KEY" -H "content-type: application/json" \
  -d '{ "name": "garage", "logbooks": ["car", "wheel"], "read_only": false }'
```

The response contains the key. It is only shown once, because only a hash of it is stored. `GET /v1/api-key` lists the keys, and `DELETE /v1/api-key/{name}` revokes one immediately.

Only the main key can manage API keys, create or delete logbooks, set their retention, and read the change log.

## Change log

`GET /v1/change-log` lists who changed or deleted what, newest first, and can be limited with `logbook_key`. The `actor` is the name of the API key, `main` for the main key, or `system` for expiry and default logbooks.

Newly saved states are not listed. The log contains keys and ids but never the stored data, and it stays when a logbook is deleted. The API has no way to change it, but someone with access to the database can.

## Deployment

See the [deployment guide](docs/deployment.md) for encryption, API keys, expiry and backups.

## Development

```bash
uv run --env-file .env fastapi run --reload app/main.py
```

### Tests

```bash
uv run pytest
```

This runs on a temporary SQLite database. To run on Postgres, pass a server on which the tests may create and drop their own databases:

```bash
TEST_POSTGRES_URL=postgresql://user:password@localhost:5432/postgres uv run pytest
```

The `migrateLogbook` helper of the TypeScript client is tested with `node --test tests/migrateLogbook.test.mjs`.

The TypeScript package is tested against a server that the tests start themselves:

```bash
cd packages/typescript && npm ci && npm test
```

### Migrations

```bash
uv run --env-file .env alembic revision --autogenerate -m "Init"

uv run --env-file .env alembic upgrade head
```
