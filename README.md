<p align="center">
	<img src="docs/logo.png" alt="elliot logo" height="300px" style="margin-left: 4%;" />
</p>

# Trusty Rex

Docker image can be found on [Docker Hub](https://hub.docker.com/r/valentinschabschneider/trusty-rex).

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

The TypeScript client does steps 2 and 3 with `migrateLogbook`.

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

### Migrations

```bash
uv run --env-file .env alembic revision --autogenerate -m "Init"

uv run --env-file .env alembic upgrade head
```
