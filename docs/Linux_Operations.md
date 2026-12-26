# Groundhog Linux Operations

Current Linux deployment assumptions:

- Host: `192.168.1.38`
- Service user: `openclaw`
- Repo: `/home/openclaw/apps/groundhog`
- Deployment branch: `main` (the shared checkout tracks `groundhog-v2/main`; `origin` is the legacy repository)
- DuckDB: `/home/openclaw/data/groundhog/groundhog.duckdb`
- OpenClaw gateway: user systemd service on `127.0.0.1:18789`
- Ollama: `http://Vijays-MacBook-Pro.local:11434`
- Privacy: local Ollama for personal analysis; the weekly planner has only the limited workout-text exception in `AGENTS.md`

## Weekly planner and morning brief

Code release `56f5bcc` (PR #61) is deployed. Sunday at 19:00 Phoenix saves the coming week without sending it to Telegram. The existing morning brief runs at **05:30 Phoenix**, reads only today’s saved workout and includes it above the market update. The separate 05:25 job is disabled. Preserve those delivery settings when updating code or automations.

The staged release passed 435 offline tests (two live checks skipped), and all 26 production smoke checks passed. Database backup, prior source edits and private verification logs remain on the production host. See [the planner handoff](Weekly_Workout_Handoff.md) for the active jobs and first-generation verification still due.

## Scheduled fitness workflow

Both activity schedules call `venv/bin/python -m scripts.fitness_progress`
with either `weekly` or `monthly`. Keep separate schedules and run records.
A failed summary stops the workflow. Weekly sends a notification and tolerates
a failed index step. Monthly sends none and propagates the index exit code.
Check `search.index` separately before considering another summary run.

## Job execution and history

From the repo root with the service environment loaded, use:

```bash
venv/bin/python -m scheduler.jobs list
venv/bin/python -m scheduler.jobs status
venv/bin/python -m scheduler.jobs history fitness.sync --limit 5
venv/bin/python -m scheduler.jobs run search.index --help
```

`run` forwards arguments to the existing command. Supply the same inputs and
notification flags as for a direct invocation. It runs one job, without launching
downstream commands. `media.process` requests a single worker pass. Existing
OpenClaw schedules, systemd timers and workers keep their current commands.
Restart a long-running worker after deploying the code to load tracking.

`status` shows the latest attempt and last success. For fixed Phoenix schedules,
check `due_status` too. An unobserved slot has no matching attempt yet, even if
the previous run succeeded. This includes slots before installation. A success
with zero records means the job ran. A null count means no count was reported.
Interrupted means the recorded PID was gone when checked on the same host.

Scheduled jobs default to the most recent due slot. Explicit date overrides use
a separate date key. Media attempts share a queue ID. Index and delivery runs
use their start time. Attempt numbers track reruns without scheduling retries
or suppressing side effects. Check delivery state before replaying a job.

History lives beside DuckDB in a local `.jobs.sqlite` file. It records elapsed
time, managed database lock waits and error types without storing payloads.
Dry runs skip tracking. Empty successful delivery polls expire after 14 days.
Market jobs retain their existing DuckDB `agent_runs` records. If history is
unavailable, the job warns on stderr and continues.

## Database Access Coordination

Groundhog serializes database connections across processes and threads with an
exclusive OS advisory lock beside the resolved database path (`.duckdb.lock`).
Readers also participate: DuckDB cannot mix a writer process with other reader
processes against the same file. The lock is held until the connection closes;
process exit releases it automatically. Never delete the lock file while jobs
are running.

All application connections use `config.database.connect`. Use that connector
for manual queries too. Direct DuckDB sessions do not participate in the
advisory lock; Groundhog retries their native file-lock conflicts until the
same timeout expires. External sessions must close before jobs can proceed.

The default wait is 120 seconds. Set `GROUNDHOG_DB_LOCK_TIMEOUT_SECONDS` to
change it. A timeout reports that database access is busy; it does not interrupt
the current owner or discard its transaction. Long-running summaries or imports
can still make other requests wait. Stock downloads release the database while
fetching network data. The legacy interactive agent releases it between questions.

After deploying connector changes, restart the media worker and OpenClaw gateway
so persistent processes load the same coordination code. Schedules stay unchanged.
Verify with the offline regression suite, including `tests.test_database_locking`,
and the live smoke suite. The lock tests cover concurrent process writes, a
waiting reader thread, timeout, crash recovery, rollback, and symlink aliases.

## Garmin Activity Sync

Garmin Connect extraction is read-only and staged outside the repository. The
`garmin-health-data==2.12.0` CLI and its authentication tokens live under
`/home/openclaw/apps/garmin-sync`; extracted data is stored at
`/home/openclaw/data/groundhog/garmin/garmin_data.db`.

OpenClaw job `groundhog-daily-ingestion` runs every day at 5 PM
`America/Phoenix`, with no stagger. It extracts `ACTIVITIES_LIST` and
`ACTIVITY` for the trailing seven days, then imports missing Garmin activity
IDs into Groundhog. The job is intentionally incremental; already-imported
activities are skipped.

The scheduled command runs Python unbuffered. It emits a progress heartbeat
every 30 seconds during extraction and import, including database lock waits.
Each step has 1800 seconds. The parent allows 3900 seconds overall and 1850 seconds idle.
Extraction itself is limited to 900 seconds; timeout or cancellation terminates
and reaps the extractor process group. The Garmin job sets
`GROUNDHOG_DB_LOCK_TIMEOUT_SECONDS=600` to tolerate overlapping work.

A separate advisory lock beside the Garmin SQLite source prevents overlapping
sync commands. Groundhog releases its own database lock between activities;
it never holds that lock during network extraction. Existing activities remain
skipped unless `--refresh-existing` is requested.

Inspect the job and recent runs:

```bash
openclaw cron show groundhog-daily-ingestion --json
openclaw cron runs --id af0ba297-3c99-43fa-addc-63339cb51d30 --limit 10
```

Run the same incremental sync manually:

```bash
cd /home/openclaw/apps/groundhog
GROUNDHOG_DB_PATH=/home/openclaw/data/groundhog/groundhog.duckdb \
  venv/bin/python scripts/sync_garmin.py \
  --extractor /home/openclaw/apps/garmin-sync/venv/bin/garmin \
  --source-db /home/openclaw/data/groundhog/garmin/garmin_data.db \
  --lookback-days 7
```

If Garmin changed an activity that is already present, rerun a narrow window
with `--refresh-existing`. This deletes and rebuilds only that activity's
normalized child rows:

```bash
GROUNDHOG_DB_PATH=/home/openclaw/data/groundhog/groundhog.duckdb \
  venv/bin/python scripts/sync_garmin.py \
  --extractor /home/openclaw/apps/garmin-sync/venv/bin/garmin \
  --source-db /home/openclaw/data/groundhog/garmin/garmin_data.db \
  --lookback-days 2 --refresh-existing
```

Verify the importer offline with:

```bash
venv/bin/python -m unittest tests.test_garmin_ingestion
```

## Ollama Access

When Groundhog runs on Linux but Ollama runs on the Mac, the Mac Ollama base URL
is configured explicitly in `config/settings.py` as
`OLLAMA_BASE_URL=http://Vijays-MacBook-Pro.local:11434`.

Verify from Linux:

```bash
curl http://Vijays-MacBook-Pro.local:11434/api/tags
venv/bin/python tests/smoke_test.py
```

## Stock Jobs

OpenClaw starts `groundhog-daily-ingestion` daily at 5 PM Phoenix time.
The shared command runs `python -u -m scripts.daily_ingestion` with the Garmin
extractor, source database and seven-day lookback arguments shown above.
On weekdays it updates the watchlist including Bitcoin. On weekends it
updates only Bitcoin. Garmin runs after the market step even on failure or
timeout. A missing current BTC closing price triggers a weekday BTC-only
recovery attempt. Any failed step or missing current BTC price fails the job.
The Sunday review releases the database during local inference.

Keep the previous stock schedule and weekend timer disabled. For rollback
outside the run window, disable combined ingestion, restore its original
Garmin-only command and timeouts, then restore the weekday stock schedule
and weekend timer. Check the next triggers before leaving the system.

The stock pipeline should run as the `openclaw` user:

```bash
cd /home/openclaw/apps/groundhog
GROUNDHOG_DB_PATH=/home/openclaw/data/groundhog/groundhog.duckdb \
  GROUNDHOG_ALERT_BACKEND=none \
  scripts/daily_stocks.sh
```

`scripts/daily_stocks.sh` calls `groundhog_service.py run daily-stocks`. The
service runner records one `agent_runs` row for the complete pipeline. A fatal
pipeline error is stored with its traceback and then re-raised so systemd marks
the service as failed. The runner invokes:

1. `python ingestion/stocks.py`
2. `python analytics/signals.py`
3. `python analytics/alerts.py`

`analytics/alerts.py` records deduped rows in `stock_alerts`. On Linux, set
`GROUNDHOG_ALERT_BACKEND=none` when OpenClaw is responsible for chat,
scheduler, and delivery. For interactive desktop notifications, use
`GROUNDHOG_ALERT_BACKEND=notify-send`.

Print a machine-readable service snapshot:

```bash
venv/bin/python groundhog_service.py status
```

Inspect the most recent job runs:

```bash
venv/bin/python -c "from config.database import connect; from config.settings import DB_PATH; con = connect(str(DB_PATH)); print(con.execute('SELECT job_name, status, started_at, finished_at, error_text FROM agent_runs ORDER BY started_at DESC LIMIT 10').fetchall())"
```

Inspect recent Groundhog events:

```bash
venv/bin/python -c "from config.database import connect; from config.settings import DB_PATH; con = connect(str(DB_PATH)); print(con.execute('SELECT event_type, source, subject_type, subject_id, occurred_at, payload FROM events ORDER BY occurred_at DESC LIMIT 20').fetchall())"
```

Event conventions:

- `job_completed` and `job_failed` describe the complete scheduled pipeline.
- `stock_signal_flipped` records a detected SMA or weekly Supertrend direction change.
- `stock_alert_created` records an alert row after Groundhog creates it.
- Events are idempotent: a stable `dedupe_key` means rerunning a job does not duplicate the same fact.
- `payload` is JSON. It contains event-specific facts; delivery decisions belong to OpenClaw.

Stock alerts create one `pending` outbox row. `pending`, `delivered`, `failed`,
and `discarded` are the supported delivery statuses. Groundhog never sends an
outbox item itself; OpenClaw reads and updates this table through MCP.

Inspect pending delivery items with their source facts:

```bash
venv/bin/python -c "from config.database import connect; from config.settings import DB_PATH; con = connect(str(DB_PATH)); print(con.execute(\"SELECT o.id, e.event_type, e.payload, o.created_at FROM outbox o JOIN events e ON e.id = o.event_id WHERE o.status = 'pending' ORDER BY o.created_at\").fetchall())"
```

## OpenClaw Telegram Delivery

OpenClaw Telegram is configured on the Linux host with:

- account: `default`
- display name: `groundhog-telegram`
- token source: `/home/openclaw/.openclaw/secrets/telegram_bot_token`
- target chat id: `8243406239`

OpenClaw's Groundhog MCP server must use the Linux venv:

```text
mcp.servers.groundhog.command=/home/openclaw/apps/groundhog/venv/bin/python
```

Verify the channel and MCP server:

```bash
openclaw channels status --deep
openclaw mcp probe groundhog
```

The delivery bridge is:

```bash
GROUNDHOG_DB_PATH=/home/openclaw/data/groundhog/groundhog.duckdb \
  OPENCLAW_TELEGRAM_TARGET=8243406239 \
  venv/bin/python scripts/openclaw_deliver_outbox.py
```

It calls `get_pending_outbox`, sends each pending message with
`openclaw message send --channel telegram`, and calls `mark_outbox_delivered`
only after Telegram delivery succeeds.

OpenClaw cron runs the bridge every 30 seconds so completed jobs reach Telegram
promptly while retaining durable outbox delivery:

```text
name: groundhog-outbox-telegram
id: 201d4f1c-6ad5-41b3-859f-2b8ab70f3ab3
schedule: every 30s
delivery.mode: none
env: GROUNDHOG_DB_PATH, OPENCLAW_TELEGRAM_TARGET
```

Useful checks:

```bash
openclaw cron show groundhog-outbox-telegram --json
openclaw cron run 201d4f1c-6ad5-41b3-859f-2b8ab70f3ab3 --wait --wait-timeout 2m
openclaw cron runs
```

Verified delivery path:

- EXC stock alert delivered through Telegram and marked `delivered`.
- Synthetic `Groundhog Telegram delivery test -- ignore` outbox row delivered
  through the cron job and marked `delivered`.
- Pending outbox count returned to `0`.

## OpenClaw Activity Screenshot Intake

`groundhog-openclaw-media.timer` checks OpenClaw's inbound media directory every
minute. On first run, it records all existing attachments without importing
them. Later images are parsed by the local vision model and upserted into the
existing `activities` table. The checkpoint is stored outside the repository at
`/home/openclaw/data/groundhog/openclaw_activity_media_state.json`.

To arm exactly the next Telegram image as a SugarWOD workout plan instead of an
activity result, run:

```bash
GROUNDHOG_OPENCLAW_MEDIA_STATE_PATH=/home/openclaw/data/groundhog/openclaw_activity_media_state.json \
venv/bin/python -m scripts.import_openclaw_activity_media --next-kind plan
```

The plan importer uses the upload's Phoenix-local date and then automatically
returns to activity-result mode.

## Spending Screenshot Intake

The `groundhog-commands` plugin lives at
`deploy/openclaw/plugins/groundhog-commands`. It registers `/expense` as
a direct Telegram command that runs before the chat model. It copies the image
into the durable media spool, creates a `kind=expense` job, and immediately
replies with the short job ID. `groundhog-media-worker.service` later invokes
the local Wallet and bank transaction importer; its terminal result enters the
same outbox used by activity jobs and is delivered by the 30-second Telegram
bridge.

Correct a category later with:

```text
/expense-category <transaction-id> <groceries|dining|shopping|entertainment|beer|other>
```

The importer resolves Wallet relative dates and bank calendar dates, skips
pending charges, ignores running balances, and deduplicates matching merchant
and amount pairs within a three-day posting window. Circle K merchant names are
always categorized as `beer`. It does not change the default activity, plan, or
sleep image routes.

The same plugin also registers stock notes, ask and weekly review. Install it once.
For upgrades, back up the gateway config, replace the four previous router entries
and allow-list items with `groundhog-commands`, and replace the old plugin paths
with the new directory. Archive old installed copies outside extensions.
Restore both config and checkout together for rollback. For a fresh install:

```bash
cd /home/openclaw/apps/groundhog
openclaw plugins install /home/openclaw/apps/groundhog/deploy/openclaw/plugins/groundhog-commands
openclaw plugins enable groundhog-commands
systemctl --user restart openclaw-gateway.service
systemctl --user is-active openclaw-gateway.service
openclaw plugins inspect groundhog-commands --runtime --json
```

After future deployments, the plugin is path-backed, so pulling `main` and
restarting `openclaw-gateway.service` loads the new code. Runtime inspection
must show `status: loaded`, commands `expense` and `expense-category`, and no
diagnostics.

Useful database checks:

```bash
venv/bin/python -c "from config.database import connect; from config.settings import DB_PATH; con=connect(str(DB_PATH)); print(con.execute('SELECT transaction_date, merchant, amount, category FROM spending ORDER BY transaction_date DESC, created_at DESC LIMIT 20').fetchall())"
venv/bin/python -m unittest tests.test_spending_ingestion tests.test_media_ingestion
node --test deploy/openclaw/plugins/groundhog-commands/spending/core.test.js
```

## Ticker Semantic Notes

The `groundhog-commands` plugin provides direct Telegram writes for
user-authored ticker research notes. It is separate from the stock alert system:
notes are canonical, revisioned context; their Ollama embeddings are derived.

Use the shared command plugin installed above.

Runtime inspection must show `status: loaded`, commands `stocks-add-notes`,
`stocks-edit-notes`, `stocks-delete-notes`, and `stocks-notes`, and no
diagnostics. See `docs/Stock_Semantic_Notes.md` for commands and retrieval.

## Groundhog Ask Router

The `groundhog-commands` plugin owns Telegram `/ask` directly. It invokes the
guarded local agent without letting OpenClaw's outer chat model answer, emit an
intermediate response, or independently choose tools.

Use the shared command plugin installed above.

Runtime inspection must show `status: loaded`, command `ask`, and no
diagnostics. Ticker-specific and broader stock questions deterministically
retrieve active user notes before the local model plans its answer.

## Summary Embeddings

Daily summaries and weekly reviews store their local Ollama vectors alongside
their text in `derived_artifacts`. Summary generation embeds automatically;
an embedding failure preserves the summary and leaves it pending for repair.
Search through `/ask`, for example: “Find past weekly reviews discussing sleep.”
Exact counts and metrics use SQL rather than similarity ranking. Summary
retrieval does not automatically add historical context to newly generated reviews.

For deployment or recovery, migrate the schema and backfill existing rows:

```bash
cd /home/openclaw/apps/groundhog
venv/bin/python ingestion/schema.py
venv/bin/python scripts/index_semantic_documents.py --domain summary
```

The second index run should report zero pending rows. Check coverage without
printing personal content:

```sql
SELECT artifact_type, COUNT(*) AS summaries,
       COUNT(*) FILTER (
           WHERE embedding IS NOT NULL
             AND embedding_content_hash = sha256(content)
       ) AS embedded
FROM derived_artifacts
GROUP BY artifact_type;
```

`search_documents` accepts `domain="summary"`, `query`, `top_k`, and inclusive
`start_date`/`end_date` filters on the summary's period end. It returns the
original text and period dates from `derived_artifacts`, not `semantic_chunks`.

## Local Request Tracing

Install the request tracer to capture ordinary OpenClaw agent turns. Direct
Groundhog subprocesses such as `/ask`, `/expense`, stock notes, and asynchronous
activity imports also write the same format themselves.

```bash
cd /home/openclaw/apps/groundhog
openclaw plugins install /home/openclaw/apps/groundhog/deploy/openclaw/plugins/groundhog-request-trace
openclaw plugins enable groundhog-request-trace
systemctl --user restart openclaw-gateway.service
openclaw plugins inspect groundhog-request-trace --runtime --json
```

Runtime inspection must show `status: loaded`, the LLM/tool lifecycle hooks,
and no diagnostics. Logs are local at
`/home/openclaw/data/groundhog/logs/request-traces/` and are retained for 15
days. See `docs/Request_Tracing.md` for the record contract and `jq` examples.

## OpenClaw and Operations

Open Automations to inspect six active Groundhog schedules. The combined
job inherited the original Garmin schedule and its older history. Earlier
entries cannot establish that the combined command has run.

Use the read-only Operations app in OpenClaw or the portal path
`/groundhog/tradingview/operations`. Last success and attempt history come
from local SQLite. Upcoming times are planned Phoenix slots. Check Automations
for enabled state. The view reads aggregate queue ages and the latest dates
for equities, Bitcoin and signals. It does not infer missing personal activity
from an empty sync. Stock coverage is assessed by latest date across symbols.
The browser chart retains its edit controls. The OpenClaw adapter exposes
only app-visible read tools over stdio. In a local Ollama conversation,
open Apps and choose Groundhog Operations or Groundhog chart. The adapter
runs as `python -m chart_app.readonly` from the shared checkout. It needs
the OpenClaw Apps sandbox and permissions for only the four view tools.
Use the portal if a session runtime lacks Apps support. Build the web
assets before starting either host. Restart the gateway after replacing
a running stdio adapter. Never expose the browser write API to the agent.

Confirmed Telegram deliveries have a local receipt keyed by outbox ID.
Retrying an unacknowledged item reuses that receipt. If Telegram accepted
the request but the sender died before saving the receipt, delivery is
ambiguous. Check delivery before replaying such an item.

## Weekly Supertrend Repair

Weekly bars are labelled with Friday by `resample("W-FRI")`; Groundhog excludes
that labelled bar until Friday arrives. If an earlier version recorded weekly
signals or alerts dated after the current Phoenix date, inspect and remove only
those premature artifacts before the next completed-week run:

```bash
cd /home/openclaw/apps/groundhog
venv/bin/python scripts/repair_weekly_supertrend.py --dry-run
venv/bin/python scripts/repair_weekly_supertrend.py
```

The repair removes dependent stock-alert semantic chunks, events, and outbox
rows together with invalid weekly signals and alerts. It leaves valid historical
records unchanged.

## Optional Daemon Mode

OpenClaw cron is the default deployment. Daemon mode is for a continuous
Groundhog process that polls for due tasks and runs `daily-stocks` once per
Phoenix business day after 5pm. Do not enable both modes: near 5pm they can
race to start the same job.

To switch from OpenClaw cron to daemon mode as `openclaw`:

```bash
openclaw cron disable 9ca75bbb-6e16-45db-a2eb-473bc13547ce
cp deploy/systemd/user/groundhog-daemon.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now groundhog-daemon.service
systemctl --user status groundhog-daemon.service
journalctl --user -u groundhog-daemon.service -f
```

The daemon handles `SIGTERM` and `SIGINT` cleanly. Its `Restart=on-failure`
policy lets systemd restart it after an unexpected process failure.

## Agent Direction

Keep OpenClaw as the chat, scheduling, and delivery layer. Groundhog should stay
focused on local data capture, analytics, and query tools.

A future long-running Groundhog agent should use an append-only `events` table
as its boundary with OpenClaw:

- Groundhog writes detected facts and signal events.
- OpenClaw reads or is triggered by those events.
- Delivery state remains outside Groundhog, except for local dedupe tables such
  as `stock_alerts`.

Groundhog's service-state MCP contract is documented in `docs/OpenClaw_MCP.md`.
Changes to those tool names or JSON result shapes require an OpenClaw contract
review.
