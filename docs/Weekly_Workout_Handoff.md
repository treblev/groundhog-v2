# Groundhog weekly workout planner handoff

**December 26, 2026 — deployed.** [PR #61](https://github.com/treblev/groundhog-v2/pull/61) merged the reconciled planner into `main`. Code release `56f5bcc` is deployed on System76. The production checkout is clean; the chart and media services are active.

The first live generation remains scheduled for **Sunday, December 27 at 19:00 America/Phoenix**, for December 28–January 3. First generation, combined morning-brief delivery and recurring job activation still need live verification.

Read [the planner spec](Weekly_Workout_Planner.md) and [project instructions](../AGENTS.md). Production runs as `openclaw@192.168.1.38` in `/home/openclaw/apps/groundhog`. Use production for live status. The shared checkout tracks `groundhog-v2/main`; its `origin` remote points to the legacy repository.

## Branch and integration

The merged planner carries the required benchmark support. Main’s activity reports, scheduler registry, Operations page, read-only app permissions and portal access controls remain intact. The planner adds its saved-week page and today-only reader.

The reader checks saved appointments before applying weekday defaults. A benchmark on Tuesday takes priority over the wall-squat reminder; a benchmark on a regular rest day keeps its fixed date and exact protocol. Ordinary Wednesday/Sunday mornings still have no workout text.

The unrelated work was already separated. Its commits and ignored artifacts remain untouched in the preservation worktree. The original state is retained on `backup/groundhog-before-planner-split-20261226`, and the planner before this rebase is retained on `backup/weekly-workout-planner-before-main-20261226`.

## OpenClaw automations

All times are Phoenix. Use **Automations** in OpenClaw or `openclaw automations get <id> --json` on System76. Keep raw job output private.

| Job | State at handoff | ID |
| --- | --- | --- |
| groundhog-weekly-workout-first-run | Enabled once Dec 27 at 19:00. Deletes itself after success. | `835792dd-5ada-48ca-b5a0-275596ffd70d` |
| groundhog-weekly-workout-plan | Disabled until the first command succeeds. Sundays at 19:00, starting Jan 3 for Jan 4. | `a068b1d7-00a7-4af7-be61-4ba70449381a` |
| groundhog-weekly-workout-morning | Disabled. Retired separate 05:25 message. | `8b17dc9b-ab22-4892-97df-7a68bcaba70a` |
| Morning brief | Enabled daily at 05:30. Reads today’s workout and includes it verbatim above the market update. | `b03336d7-7b3a-42d4-8c57-f64fc7d977d7` |

The existing `groundhog-outbox-telegram` job processes messages every 30 seconds. The first run calls `scripts/weekly_workouts.py generate --week 2026-12-28 --model openai/gpt-5.6-luna` with the production venv, then enables the recurring job using shell `&&`. The recurring job uses `--next-week`. Both generation jobs have delivery disabled. Saving or replacing a plan no longer queues a whole-week Telegram event. Failure alerts remain enabled through the outbox.

The brief prompt is versioned at `deploy/openclaw/prompts/morning-brief.txt`. It runs `venv/bin/python scripts/weekly_workout_morning.py` in the production app directory. This reader prints today’s workout only, prints nothing on ordinary Wednesday/Sunday rest days, and never writes or sends a message. Monday/Friday report a missing plan; Tuesday/Thursday/Saturday print the fixed wall-squat reminder. The brief sends one combined response through its existing Telegram delivery.

## What to check next

1. After Sunday’s run, check OpenClaw history and confirm the recurring job is enabled. The first job can disappear on success. Check for one saved row in `weekly_workout_plans` for December 28. From the production app directory, `venv/bin/python scripts/weekly_workouts.py show --week 2026-12-28` reads the plan privately.
2. Confirm Sunday saves the week without a `weekly_workout_plan_ready` outbox message. The portal at `/groundhog/tradingview/weekly-workout` shows next week on Sunday and the current week otherwise. Check Monday’s single 05:30 brief: only Monday’s workout, unchanged, above the market update. Confirm there is no 05:25 message. Issue #46 stays open until live delivery is verified.
3. If generation fails, inspect the error and the `weekly_workout_plan_failed` notice. The recurring job will stay disabled. After fixing the cause, rerun the first command once if needed and enable the recurring job after a successful save. If the plan already exists, check delivery and activation directly. Avoid `--replace` unless explicitly requested.

## Release verification

- The exact merged release was staged and built on System76 before switching services. A checkpointed production database backup and copies of the earlier uncommitted planner files were retained locally. Private configuration and the watchlist were unchanged.
- Chart assets build, including the Operations app. The schema script passed twice against both a fresh synthetic database and production.
- All 51 targeted planner, benchmark, retrieval, activity-report, Operations, read-only app and MCP tracing tests pass.
- The full offline suite passed locally and in production staging: 435 tests, with two opt-in live Ollama checks skipped. Tests used DuckDB 1.5.3 and OpenTelemetry SDK 1.45.2.
- All 26 production smoke checks passed. The weekly workout, chart and Operations HTTP routes returned 200.
- The earlier tracing failures came from a test environment missing the declared `opentelemetry-sdk` dependency. The SDK was installed only in a temporary isolated test environment; shared environments and tracing code were not changed.
- The 05:30 brief prompt is unchanged. No weekly Telegram send or separate 05:25 job is reintroduced.
- Live automation checks confirmed the brief is enabled at 05:30 Phoenix and its prompt matches the tracked file. Both Sunday generation commands have delivery disabled; the separate 05:25 job remains disabled.
- The current-day production reader matched its CLI output, contained no weekly header and created no notification events. No legacy weekly/morning notifications were pending. The latest scheduled brief reported successful delivery; it was not replayed.
- No weekly plan was saved yet. The first full generated-workout delivery still needs verification after Sunday generation and Monday’s brief. No unscheduled Telegram test message was sent.

## Gaps and decisions

- The spec called for four previews before saving. Jan 4 passed once. Jan 11 failed because a station exceeded its work interval. The prompt was tightened afterward. Jan 18 and 25 were skipped at the user’s request. No December 28 preview was run. The user wants short, targeted checks and stopped the preview loop at Jan 11.
- The morning reader is read-only. No workout text appears on ordinary Wednesday/Sunday rest days, including when no plan exists; a fixed benchmark takes priority. The first combined brief still needs live verification; no Telegram test message was sent during this change.
- Monday determines the annual brief. The private `data/training/2026.md` was created from the planner’s goals, layout and rules for Dec 28. The Jan 4 week uses `2027.md`. Both stay outside Git.
- Luna works through OpenClaw’s subscription login. Direct API billing failed. Keep the planner on the Gateway. Only eligible gym workout sections and generic rules/reference examples may go to Luna. Keep health data, results, annual briefs, credentials and private logs local. Never paste them into ChatGPT or GitHub.

The main implementation is in `agent/weekly_workouts.py`, `scripts/weekly_workouts.py`, `scripts/weekly_workout_morning.py` and `chart_app/weekly_workout.py`. Supporting changes cover events, schema, the portal route and navigation, and the training folder setting. System76 also needed `scripts/fitness_benchmarks.py` to start the chart service.
