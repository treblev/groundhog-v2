# AWS DuckDB migration host

This directory contains the service definition for the AWS DuckDB migration
host. The host owns one DuckDB file and exposes it through DuckDB Quack to the
private System76 source network.

## Current deployment

- Region: `us-east-2`
- Instance type: `t3.small`
- Root volume: encrypted `gp3`, 30 GiB
- HTTPS endpoint: TCP `9494` on a dedicated Elastic IP; native Quack backend is loopback-only on `19495`
- Authentication: a token stored in `/etc/groundhog/quack.env`
- Network policy: port `9494` is allowed only from the System76 egress address
- Supervision: backend and dedicated HTTPS services start at boot; certificate checks run daily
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

## System76 connector

Keep the server on DuckDB 1.5.3. The isolated System76 client uses DuckDB
1.5.4 with the signed Quack build `e48975a`. The standard 1.5.4 extension
fails to load the foreign keys in the migrated snapshot. Load this client
once as the service user in the new release environment:

```bash
python - <<'PYTHON'
import duckdb
assert duckdb.__version__ == '1.5.4'
with duckdb.connect() as con:
    con.execute("INSTALL httpfs")
    con.execute("FORCE INSTALL quack FROM 'https://nightly-extensions.duckdb.org'")
    con.execute("LOAD quack")
    version = con.execute("SELECT extension_version FROM duckdb_extensions() WHERE extension_name='quack'").fetchone()[0]
    if version != "e48975a":
        raise SystemExit("Unverified Quack build. Recheck compatibility before deployment.")
PYTHON
```

The extension repository can change. The tested Linux amd64 Quack binary
has SHA-256 `64e7c5f1d9e9d92b8b31fc53ec59a7340324299b94784a249fe2fcd12abcb8bf`.
The client reserves a local alias before attaching so defaults can bind,
then uses `quack_query_by_name` for each operation in one remote session.
Read-only connections use a read-only transaction on the server.

## Verification and cutover

Keep the existing absolute `GROUNDHOG_DB_PATH` for routing and SQLite
sidecars. Only that path selects the remote backend. Other paths and
in-memory databases stay local. Run a separate process with these private
settings, supplied outside the checkout:

```text
GROUNDHOG_DB_BACKEND=quack
GROUNDHOG_DB_QUACK_URI=quack:<verified-host>:9494
GROUNDHOG_DB_QUACK_TOKEN=<private value>
GROUNDHOG_DB_QUACK_DISABLE_SSL=false
GROUNDHOG_DB_QUACK_CA_FILE=/protected/path/to/quack-ca.crt
```

The endpoint now serves verified HTTPS directly. Use the protected private CA file through `GROUNDHOG_DB_QUACK_CA_FILE`; do not replace the process-wide `SSL_CERT_FILE` or disable certificate verification. No operator relay, tunnel or AWS login is needed on System76.

The dedicated Nginx service proxies only to the loopback backend. Its access log is disabled, and request replay is disabled. The existing private database configuration is unchanged; TLS assets live separately under `/etc/groundhog-quack-tls`. The root-only issuer renews an atomic leaf/key bundle when needed and reloads the HTTPS service. See the [Nginx HTTPS configuration](https://nginx.org/en/docs/http/configuring_https_servers.html) and the versioned service/config assets in this directory.

Run `python scripts/verify_quack.py` on System76. The application connector
reads the watchlist, writes a synthetic row twice in a unique table, checks
commit and rollback from a second session, and verifies cleanup. A successful
probe covers connectivity. Before promoting jobs, pause local writes, refresh
the AWS copy and compare all table counts and fingerprints. Switch writers
together to avoid divergence. Before any remote production write, restore
local routing with `GROUNDHOG_DB_BACKEND=local`. After remote writes,
reconcile changes back to the local file before resuming local writers.

## Reconciled candidate and cutover gate

The application connector is reconciled with current `main`, including the weekly planner and its 05:30 morning brief. The connector remains opt-in in code; production now explicitly selects the AWS backend. See [the cutover plan](../../../docs/AWS_Quack_Cutover.md) for the encrypted test, migration gates and rollback after remote writes. Do not use the original public HTTP probe as the application connection test.

The approved temporary encrypted application probe passed on December 26, 2026: upsert, commit, rollback, second-session reads, invalid-token rejection and fail-closed tunnel outage. The synthetic table, temporary forwarding and credentials were removed. Production stayed on the original local route. This historical test used an operator relay. The permanent direct connection described below replaces it.

## Permanent connection validation

The direct TLS 1.3 path, automatic recovery after a controlled HTTPS process failure, daily certificate renewal and a full pilot snapshot refresh have been verified. All frozen table schemas/counts/fingerprints and views also matched through the application connector. The candidate suite passes 453 tests with two opt-in live-model checks skipped. The approved production cutover is complete. The final frozen snapshot matched again, live application checks passed, and all original schedules were preserved. See the [cutover record and rollback procedure](../../../docs/AWS_Quack_Cutover.md).
