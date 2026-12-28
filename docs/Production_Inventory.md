# Groundhog production inventory

## AWS database cutover — December 27, 2026

AWS DuckDB is now the authoritative database. Applications, OpenClaw scheduling, Ollama and file/SQLite sidecars remain on System76. The client is isolated DuckDB 1.5.4 with the pinned signed Quack extension; the server stays on 1.5.3 behind verified HTTPS. All application services and portal checks passed, with automation configurations unchanged. The original local DuckDB is a frozen read-only backup, not a second writer. See [the cutover record](AWS_Quack_Cutover.md) for verification and rollback.

## After consolidation

Six enabled OpenClaw triggers. Daily ingestion replaces the first separate stock and Garmin commands and the weekend timer listed below. The other five schedules retain their times. Four command plugins became one. Media ingress and tracing remain separate. Only the main OpenClaw agent is registered. The chart and worker use the shared checkout. See [current operations](Linux_Operations.md).

## Workout planner delivery

The planner delivery contract is a single morning brief at **05:30 America/Phoenix**, with only that day's saved workout above the market update. Sunday at 19:00 generates and saves the whole week without sending it to Telegram. The separate 05:25 workout job is disabled. Activity reporting keeps its existing schedule.

The reconciled planner is merged and deployed as code release `56f5bcc` from PR #61. The delivery settings and current-day reader were verified on production; no unscheduled message was sent. See [planner handoff](Weekly_Workout_Handoff.md) for the deployment baseline and [the brief prompt](../deploy/openclaw/prompts/morning-brief.txt). The 07:00 brief in the historical inventory below predates this delivery change.

## Historical baseline

System76 snapshot from December 24, 2026. Run [the health report](../scripts/production_health.py) as the Linux user `openclaw` from the release checkout with the production `GROUNDHOG_DB_PATH` set.

```sh
venv/bin/python scripts/production_health.py
```

The report reads OpenClaw, systemd, Git and DuckDB. It exits with 0 for healthy checks, 1 for detected problems and 2 for an incomplete inspection. It never initializes the schema, starts a job or sends notifications. The database read uses the shared lock with a five-second timeout.

It compares scheduled starts with the latest trigger after a five-minute grace period. For stock and crypto jobs it also checks the latest run record and output dates. Weekday triggers include market holidays. Equity freshness follows the chart's trading calendar. BTC can be updated by either market job. A current price can coexist with a failed weekend run.

The report shows the checked-out revision and whether tracked edits exist. A running process can still have an older version loaded. Confirm a restart and smoke test after switching releases. Other jobs currently report scheduler outcomes only.

## Production ownership

The chart, media worker, and crypto service now use `~/apps/groundhog` at `86ab860`. The chart uses the same watchlist configuration as ingestion and retains its separate sidebar preferences. The switch and rollback passed on loopback using a database backup. Live chart checks covered the assets, both watchlists, price bars, and alert history. Keep `~/apps/groundhog-v2` available for rollback and its linked fitness worktree.

| Owner | Trigger | Expected output |
| --- | --- | --- |
| OpenClaw gateway | User service | Cron, Telegram and tool routing |
| Core media worker | User service | Queued uploads processed or marked for review |
| Chart service | User service and portal request | Chart, watchlist and alert UI over HTTP MCP |
| Core Groundhog and Calendar MCP | OpenClaw stdio requests | Local facts and calendar operations |
| Kagi MCP | OpenClaw request | External search results |
| OpenClaw main | Chat and daily morning brief at 07:00 Phoenix | Assistant response and brief |
| OpenClaw memory | Daily promotion at 03:00, scheduler default zone | Memory updates |
| Groundhog Private and Scout | Configured agents | Verify routing and permissions before merging roles |

The six enabled Groundhog plugins belong to the gateway. The ask, spending, stock notes and weekly review routers dispatch direct commands. Media ingress queues attachments and request tracing writes local diagnostics. Confirm the loaded plugin paths when staging a release.

### Groundhog jobs

OpenClaw runs the first seven commands from the core checkout. All calendar times use Phoenix time. The last column describes the result to verify independently of the scheduler.

| Job | Trigger | Expected output |
| --- | --- | --- |
| `groundhog-outbox-telegram` | Every 30 seconds | Pending notifications delivered or marked for retry |
| `groundhog-playmetrics-reminder` | Tue–Fri 16:30 | Reminder when an event qualifies |
| `groundhog-daily-stocks` | Mon–Fri 17:00 | Prices, signals, alert events and run record |
| `groundhog-garmin-sync` | Daily 17:00 | Missing activities imported from the seven-day window |
| `groundhog-weekly-review` | Sun 17:00 | Weekly review and notification |
| `groundhog-activity-progress-weekly` | Sun 18:00 | Weekly progress, index and notification |
| `groundhog-activity-progress-monthly` | First day 18:10 | Monthly progress and index |
| `groundhog-crypto.timer` | Sat–Sun 17:00, systemd | BTC price and run record |

Disabled entries include the legacy stocks and media timers, `heartbeat-main` and `Proactive check (groundhog-private)`. Keep manual service units distinct from active triggers.

## December 20 crypto incident

The timer fired at 17:00:21. The process exited with status 1 at 17:02:22. The latest crypto run record was from December 19. The retained user journal starts December 22. The weekly review trace spans 17:00:01 through 17:02:53. The review held the shared database lock while waiting for local inference. That left about 153 seconds of contention when the crypto process started. A two-minute database timeout explains the failure timing and missing run record. The original traceback has expired.

The crypto service now waits up to 600 seconds for each lock acquisition. Verify the next Sunday trigger against a new successful `weekend_crypto_prices` record and a BTC row for that date. A weekday backfill can repair the price history while leaving the failed weekend attempt visible.

The market runner now saves the timestamp and exception class alongside the configured database if schema initialization, connection or run creation fails. It keeps one record per job and re-raises the original error. The report ignores older failures after a newer run starts. Errors before Python reaches the runner still depend on systemd evidence.

## Release and rollback checklist

1. Save the exact deployed revisions, service definitions, OpenClaw paths, enabled schedules and effective watchlist locally. Check for a recoverable database backup. Keep the three local additions out of Git.
2. Stage the candidate release separately. Apply the saved watchlist locally and compare the parsed symbol and period pairs. Build the chart and run the offline suite. Record the revision and build checksums.
3. Rehearse switching back to the previous release in staging. Verify all paths, watchlist contents and chart assets before proceeding. Keep both production checkouts available.
4. Outside job and upload windows, switch the chart to the verified core release first. Check the portal, alert history and watchlist. Then verify the worker, gateway, plugin, MCP and cron paths. Preserve current triggers and the shared database path.
5. Run the health report and inspect the next natural stock and weekend runs. If checks fail, restore the saved definitions and release paths, reload affected units and verify the previous chart and worker. Avoid replaying notification jobs during rollback.
6. Retire the old checkout only after a successful rollback rehearsal and verification that no active configuration points to it.
