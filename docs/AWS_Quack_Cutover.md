# AWS DuckDB cutover plan

**Status: preparation only. Production remains local.** The connector branch is reconciled with `main` at `9aae19f`. Nothing in this plan authorizes switching production, changing its environment, starting persistent tunnels or refreshing the cloud database.

## Current state

| Component | State |
| --- | --- |
| System76 production | Local DuckDB, client 1.5.3; current `main`; 05:30 morning brief retained |
| AWS database | Existing DuckDB 1.5.3 server and an earlier snapshot; not the production authority |
| Candidate client | Isolated DuckDB 1.5.4 with the pinned signed Quack build `e48975a` |
| AWS transport | Port 9494 currently serves HTTP with a source-IP restriction; do not send credentials directly over that path |
| AWS management | Existing managed node is online; no SSH key or SSH ingress is configured |

## Validation completed

- Reconciled with `main` without changing production. The default backend remains `local`; the weekly planner and its 05:30 brief are retained.
- Full isolated System76 suite: **447 tests, two opt-in live-model checks skipped, no failures**. The chart assets build.
- Real TLS integration tests passed against disposable local servers: trusted certificates work; untrusted certificates and incorrect hostnames fail; failed authentication does not create a local database fallback. Synthetic batched sample upserts preserve timestamps, nulls and last-value conflict handling over TLS.
- Linux client binary matches the recorded signed-build hash. Local locking tests and Garmin ingestion tests pass with the candidate client.
- The explicitly approved encrypted AWS application probe passed through temporary SSH and Session Manager forwarding, with both listeners confined to loopback. The probe, including authentication checks, completed in about five seconds. No token was sent over the public HTTP listener.
- Upsert, commit, rollback and second-session reads passed against the AWS pilot copy. The synthetic probe table was removed. Invalid authentication was rejected; closing the tunnel failed closed without creating a local fallback file.
- The owned Session Manager session is verified `Terminated`; SSH forwarding and both temporary credential files were removed. Production revision, environment, service PIDs, database client and delivery schedules matched their pre-test values.
- Production remains on its existing `main` release and local database. No production environment, schedule, worker or service has been changed.

## Connection test before cutover

The test uses an isolated candidate checkout and environment. It does not change the production checkout, Python environment, database configuration, services, schedules or writer routing.

1. Start a temporary Session Manager port-forwarding session to the existing AWS database node: remote port 9494, operator loopback port 19494. Use the authenticated operator profile in the selected Region. No ingress or IAM changes are required by the proposed test.
2. Forward System76 loopback port 19494 to the operator’s loopback tunnel using the existing authenticated SSH connection. This temporary two-hop path is for testing only. It must not become a production dependency on the operator’s computer.
3. Load the existing test credential from its private encrypted bootstrap object over HTTPS, with the expected project owner checked. Transfer it only through SSH stdin to a mode-0600 file in the private validation directory. Never place it in command arguments, output, Git or a model prompt.
4. Run `scripts/verify_quack.py` using the isolated candidate, `GROUNDHOG_DB_BACKEND=quack`, a loopback URI and `GROUNDHOG_DB_QUACK_DISABLE_SSL=true`. HTTP is confined to loopback; the inter-host hops are encrypted by SSH and Session Manager. The probe reads only a presence check from the snapshot, creates a unique synthetic table, verifies upsert/commit/rollback/second-session reads, and drops that table.
5. Verify an invalid token is rejected and an unavailable endpoint fails without opening a local file. End the tunnel and SSH forwarding; delete the temporary credential. Confirm production still uses its original local route.

This temporary session was explicitly approved and completed. It was not approval for cutover. Before cutover, replace the operator relay with a supervised secure connection running directly from System76, with scoped renewable credentials and a verified reconnect/failure policy, or a verified TLS endpoint. Review that implementation separately.

## Gates before requesting cutover approval

- Full offline suite passes on the candidate’s pinned client, including the 05:30 reader, schema, ingestion, job-history and read-only app tests.
- Real certificate tests pass: trusted TLS works; an untrusted certificate and wrong hostname fail; no local-file fallback occurs.
- **Passed:** the encrypted AWS probe removed its synthetic table, rejected invalid authentication and failed closed after tunnel shutdown.
- A direct, supervised System76-to-AWS secure transport and credential refresh are proven. Loss of the tunnel or authentication must fail closed; it must not redirect a writer to the local database.
- All production processes use the common connector. Preserve local routing for `:memory:` and explicit secondary database files.
- Measure representative read, ingestion and lock/timeout behavior before choosing a maintenance window. The full regression suite primarily uses local fixtures; it does not certify every production workload remotely.
- Inventory and save exact service paths, environment files, enabled automation states and running processes. Keep this private operational inventory outside Git. Confirm a database backup and restore path.
- Keep the authoritative source frozen during the final snapshot and writer switch. Do not combine independent local and remote write histories.

## Proposed cutover, after approval

1. **Choose a maintenance window.** Avoid the 17:00 ingestion, Sunday 18:00 reports, Sunday 19:00 planner generation and 05:30 brief. Allow time for the measured snapshot transfer, verification and rollback.
2. **Stop all writers.** Save and suspend the relevant OpenClaw triggers, stop the media worker and block interactive writes. The simplest bounded option is to stop the Gateway during the maintenance window. Close persistent MCP and manual database sessions. Include notification delivery, notes/todos/memory writes, calendar-related notifications, summaries and the planner, not just ingestion. Preserve the queued media files and receipts.
3. **Freeze and back up local data.** Hold the existing database advisory lock, checkpoint DuckDB and take a recoverable snapshot. Record schema, per-table row counts and fingerprints using matching engine versions. Keep manifests private. Keep Garmin SQLite staging, job-history SQLite, annual briefs, media queues, logs and other local sidecars on System76.
4. **Refresh AWS.** Back up the earlier cloud copy, stop its single database owner, transfer the approved frozen snapshot over the encrypted path, then restart the server. Include the planner and benchmark schema. Compare every table’s schema/count/fingerprint against the frozen source; sample key views through the candidate connector. Any mismatch stops cutover.
5. **Prepare every client.** Use the validated isolated 1.5.4 client and pinned extension; keep the server on 1.5.3. Update all approved application processes to the same secure endpoint and secret reference. Retain the absolute `GROUNDHOG_DB_PATH` for routing and local sidecar identity. Do not open that local file as a second writer.
6. **Switch together.** Set `GROUNDHOG_DB_BACKEND=quack` for the entire production cohort. Restart all persistent processes, including the Gateway/MCP sessions, chart and media worker, so none retain old local settings. Confirm the active route in each process before releasing normal writes.
7. **Validate, then resume.** Run the synthetic transaction probe and controlled live smoke checks. Confirm source metadata did not change locally during the freeze. Restore the saved automation states exactly; do not enable retired timers or replay historical notifications. Verify the current-day reader without sending an extra brief.
8. **Observe the first normal workload cycle.** Confirm fresh remote writes, job outcomes, queue progress, notification receipts and acceptable elapsed times. Preserve the existing 05:30 combined brief, disable whole-week delivery and leave the separate 05:25 job disabled. Do not run a second ingestion or summary merely to test notification delivery.

## Rollback

**Before any remote production write:** keep writers stopped, restore local routing and the saved release/environment, restart every persistent process, then restore the original automation states. The frozen local source is still authoritative.

**After remote production writes:** stop all writers again. The AWS copy now contains changes absent from the local snapshot. Checkpoint and transfer the current authoritative AWS database back to System76, verify the restored schemas/counts/fingerprints and notification receipts, then restore local routing and restart the full cohort. Never simply toggle back to a stale local file. Keep both snapshots until reconciliation and a successful restore are verified.

## Approval boundary

Connection testing and production cutover are separate decisions. Present the connection results, measured maintenance estimate, final transport/credential setup and exact process/automation inventory before asking for cutover approval. No production switch has been performed. The completed test proves the temporary operator-relayed path; the direct supervised production transport is still a separate readiness gate.
