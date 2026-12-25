# AWS DuckDB migration host

This directory contains the service definition for the AWS DuckDB migration
host. The host owns one DuckDB file and exposes it through DuckDB Quack to the
private System76 source network.

## Current deployment

- Region: `us-east-2`
- Instance type: `t3.small`
- Root volume: encrypted `gp3`, 30 GiB
- Quack listener: TCP `9494`
- Authentication: a token stored in `/etc/groundhog/quack.env`
- Network policy: port `9494` is allowed only from the System76 egress address
- Snapshot staging: private S3 bucket `groundhog-duckdb-310666888144`, under `migration/`
- Snapshot encryption: S3 SSE-S3 and encrypted EBS

The S3 bucket policy requires TLS and blocks public access. The EC2 role can
read and write only the `migration/` prefix.

## Bootstrap shape

The bootstrap installs Python 3.11 and DuckDB 1.5.3, downloads the checked
snapshot and the two files in this directory, then enables the systemd unit.
The environment file must contain real newline-separated entries:

```text
GROUNDHOG_DB_PATH=/var/lib/groundhog/groundhog.duckdb
GROUNDHOG_QUACK_TOKEN=<secret>
```

It is owned by `root:groundhog` with mode `0640`; the service runs as the
unprivileged `groundhog` user.

## Verification

From System76, use DuckDB 1.5.3 with the token kept out of shell history:

```sql
ATTACH 'quack:<aws-host>:9494' AS remote (
  TOKEN '<token>',
  DISABLE_SSL true
);
SELECT count(*) FROM remote.stock_watchlist;
```

The migration acceptance check also creates and drops a temporary
`migration_probe` table. The verified snapshot returned `stock_watchlist=80233`
and `agent_runs=141`, and the temporary remote write succeeded.

## Security boundary

Quack exposes the full SQL surface of the attached DuckDB session. The current
pilot therefore has both a token and a source-IP security-group rule. It uses
plain HTTP inside that restricted path. Before opening the service beyond the
System76 source address, put it behind a TLS-terminating reverse proxy and
rotate the token.
