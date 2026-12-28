# AWS DuckDB cutover plan

**Status: direct HTTPS and pilot refresh complete. Production remains local.** The connector branch is reconciled with `main` at `9aae19f`. Application cutover requires separate approval.

## Ready and verified

| Component | Verified state |
| --- | --- |
| System76 production | Original local DuckDB 1.5.3 route, environment, services and 05:30 brief retained |
| Direct connection | System76 → AWS over verified TLS 1.3; no operator relay or AWS login on System76 |
| Endpoint | Dedicated Elastic IP attached to the existing host; existing source-IP restriction retained |
| AWS backend | DuckDB 1.5.3 bound only to loopback behind the HTTPS endpoint |
| Availability | Backend and HTTPS services enabled at boot; HTTPS failure recovered automatically |
| Certificates | Daily renewal check, stable private CA, atomic leaf/key bundle and automatic reload |
| Candidate client | Isolated DuckDB 1.5.4, signed Quack build `e48975a`, per-connection CA trust |
| Pilot data | Refreshed from a consistent production snapshot; file checksum, all schemas, counts, fingerprints and views match |

The earlier operator-relayed test also passed and was cleaned up. The current path is direct; it needs neither an operator computer nor a running tunnel.

## Completed validation

- Full isolated candidate suite: **453 tests, two opt-in live-model checks skipped, no failures**. Chart assets build.
- Trusted TLS succeeds. Untrusted certificates, incorrect hostnames and missing CA files are rejected without a local-file fallback. The private CA applies only to the Quack connection, not other HTTPS clients.
- Certificate creation, repeat/no-op behavior, renewal, subject change and incomplete-issuer rejection pass real OpenSSL checks.
- The AWS direct probe passed upsert, commit, rollback and second-session reads. Its synthetic table was removed.
- A controlled HTTPS service failure produced fail-closed client errors, followed by successful fresh connections after automatic restart. No local fallback file appeared.
- The refresh matched the frozen source file checksum and all table/view metadata on the AWS host. The application connector independently matched every table schema, count and fingerprint, plus all views, over direct HTTPS.
- Production has not been routed to AWS. No primary application service or schedule was stopped or switched during preparation.

## Deployment and secret boundaries

The AWS endpoint uses the versioned assets in `deploy/aws/duckdb`: a dedicated Nginx config/service and certificate-renewal script/service/timer. It owns public port 9494 and proxies to loopback port 19495. The pre-existing private database configuration directory keeps its permissions. TLS configuration and PKI live separately under `/etc/groundhog-quack-tls`; the CA signing key is root-only and never exported.

System76's candidate-only CA and connection file live outside Git and outside the production environment, under the service user's private configuration directory. The secret file is mode 0600. `GROUNDHOG_DB_QUACK_CA_FILE` configures only the DuckDB client's trust. Keep `GROUNDHOG_DB_QUACK_DISABLE_SSL=false` on the direct endpoint.

The existing AWS security group still accepts this port only from the System76 egress address. No IAM permissions were expanded. The host rejected Run Command before execution; installation used its existing authenticated Session Manager shell instead. Management sessions are closed after each operation; they are not part of the data path.

Snapshot and manifest uploads use short-lived signed HTTPS requests and the existing private encrypted migration prefix. No AWS credentials are installed on System76. Private manifests, backups and logs remain outside Git. The pilot is a preparation copy; normal application writes are still local.

## Measured preparation time

The current snapshot was about 103 MiB. Copying it under the local database lock took 0.15 s; manifest generation took 0.71 s after the lock was released. Upload took 10.67 s. Cloud installation and native verification took 3.10 s; full table/view comparison through HTTPS took 7.85 s. These measurements guide the window; they are not a latency benchmark or a guarantee for a future snapshot.

Plan a **five-minute maintenance window**, away from the 17:00 ingestion, Sunday 18:00 reports, Sunday 19:00 planner generation and 05:30 brief. Staging the application release and client environment happens before the window.

## Proposed cutover — requires approval

1. **Stage the tested release.** Merge the reviewed connector branch, prepare its isolated 1.5.4 client and pinned extension, build the chart and keep local routing until the window. Save exact current release paths, environment files and enabled automation states privately.
2. **Freeze all writers.** Stop the Gateway/MCP sessions and media worker for the bounded window, block interactive writes and close manual database connections. This pauses ingestion, reports, planner generation, delivery-state updates, notes/todos/memory and calendar-related notifications. Preserve queued media and notification receipts. Do not merely pause stock ingestion.
3. **Take the final snapshot and refresh AWS.** Checkpoint and back up the frozen local database. Repeat the approved encrypted upload and verified pilot replacement. Match schemas, counts, fingerprints and views through the connector before releasing writes. This final pass includes writes that arrived after the preparation snapshot.
4. **Switch the complete cohort.** Keep the absolute `GROUNDHOG_DB_PATH` for routing identity and local sidecars. Set `GROUNDHOG_DB_BACKEND=quack`, the direct HTTPS endpoint, protected token and per-connection CA for every application process. Keep certificate verification enabled. Restart the Gateway/MCP sessions, chart and worker so no process retains a local writer connection.
5. **Validate and resume.** Run the controlled transaction probe and live smoke checks, confirm the active route, then restore the saved automation states exactly. Keep the **05:30 combined brief**, no whole-week Telegram send and the separate **05:25 job disabled**. Do not replay ingestion, summaries or notifications just to test them.
6. **Observe the first normal cycle.** Confirm remote writes, job outcomes, queue progress and notification receipts. Keep the local snapshot and release rollback assets until normal operation and restore have been verified.

Garmin SQLite staging, job-history SQLite, annual training briefs, media queues, logs and other local sidecars remain on System76. Ollama inference and embeddings stay local. Only the database route changes.

## Rollback

**Before any remote production write:** keep writers stopped, restore the original local route/release/environment, restart every persistent process, then restore the saved automation states. The frozen local database is still authoritative.

**After remote production writes:** stop writers again. Checkpoint and transfer the current authoritative AWS database back to System76, verify its restored schema/counts/fingerprints and notification receipts, then restore local routing and restart the complete cohort. Never resume a stale local copy merely by toggling the environment variable.

## Approval boundary

The direct connection and preparation refresh are complete. The only remaining transition is the approved maintenance-window cutover above. Production has not been switched.
