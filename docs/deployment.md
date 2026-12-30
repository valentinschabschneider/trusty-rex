# Deployment guide

[`docs/example`](example) contains a Docker Compose setup to start from. Change its passwords and API key. This guide covers what Trusty Rex cannot do on its own.

## Check that it runs

`GET /health` answers 200 if Trusty Rex can reach its database, otherwise 503. It needs no API key. The Docker image already checks it every 30 seconds, so `docker ps` shows whether the container is healthy. Docker alone does not restart unhealthy containers.

## Encrypt requests

Trusty Rex only speaks plain HTTP. Put a reverse proxy that handles HTTPS in front of it, and don't make port 8000 reachable from other machines. With [Caddy](https://caddyserver.com) on the same machine, this is enough:

```
rex.example.com {
	reverse_proxy localhost:8000
}
```

## Encrypt the connection to Postgres

By default, the connection is only encrypted if the server offers it, and it silently falls back to an unencrypted one. If Postgres runs on another machine, set `POSTGRES_SSLMODE`:

| Value | Encrypted | Checks that it is the right server |
| --- | --- | --- |
| `require` | Yes | No |
| `verify-ca` | Yes | Only that its certificate is from your CA |
| `verify-full` | Yes | Yes |

Use `verify-full` if you can. It needs the CA certificate of the server, so mount the file into the container and set `POSTGRES_SSLROOTCERT` to its path. Trusty Rex does not start if the connection does not meet the setting.

[All modes](https://www.postgresql.org/docs/current/libpq-ssl.html) are described in the Postgres documentation.

## Encrypt stored data

Trusty Rex stores data as it receives it. Use an encrypted disk or the encryption of your database provider, for backups too.

## Limit access

- Use a long, random `API_KEY` and keep it to yourself. It can do everything.
- Give each project its own key, limited to its logbooks. See [API keys](../README.md#api-keys).
- Only let Trusty Rex and administrators connect to the database. Its change log can be edited there.

## Limit how long data is kept

- **States:** set `retention_days` on each logbook. See [Deleting personal data](../README.md#deleting-personal-data).
- **Backups:** delete old ones automatically. After restoring one, repeat the deletions made since then. The change log lists them, but the restored copy lacks the latest entries, so save the current log first if you can.
- **Access logs:** they contain record keys and IP addresses. Delete old ones automatically.
- **Change log:** it does not expire.

Deleted rows stay in the Postgres files until [vacuum](https://www.postgresql.org/docs/current/routine-vacuuming.html) has removed them, which Postgres does automatically by default.
