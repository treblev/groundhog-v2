# Groundhog weekly workout planner handoff

**December 25, 2026.** Deployed on System76. The first live generation is scheduled for **Sunday, December 27 at 19:00 America/Phoenix** for December 28–January 3. The chart service was active and the portal returned HTTP 200. Delivery updated December 26: today’s workout goes inside the 05:30 brief. No Sunday whole-week message or separate 05:25 message. The first saved plan, combined morning-brief delivery and recurring job activation are still pending.

Read [the planner spec](Weekly_Workout_Planner.md) and [project instructions](../AGENTS.md). The local checkout is `/Users/vvv/Projects/groundhog-v2`. Production runs as `openclaw@192.168.1.38` in `/home/openclaw/apps/groundhog` with local DuckDB at `/home/openclaw/data/groundhog/groundhog.duckdb`. Use production for live status.

Planner changes are isolated on `codex/weekly-workout-planner`, based on the existing fitness-benchmark commit `a1f1345`. Unrelated local work is preserved separately on `codex/preserved-unrelated-work`. The exact pre-split state is retained on `backup/groundhog-before-planner-split-20261226`. Existing worktrees are unchanged. Avoid resetting or redeploying the entire repo.

This branch still needs reconciliation with the newer fitness workflow on `main` before merging.

## OpenClaw automations

All times are Phoenix. Use **Automations** in OpenClaw or `openclaw automations get <id> --json` on System76. Keep raw job output private.

| Job | State at handoff | ID |
| --- | --- | --- |
| groundhog-weekly-workout-first-run | Enabled once Dec 27 at 19:00. Deletes itself after success. | `835792dd-5ada-48ca-b5a0-275596ffd70d` |
| groundhog-weekly-workout-plan | Disabled until the first command succeeds. Sundays at 19:00, starting Jan 3 for Jan 4. | `a068b1d7-00a7-4af7-be61-4ba70449381a` |
| groundhog-weekly-workout-morning | Disabled. Retired separate 05:25 message. | `8b17dc9b-ab22-4892-97df-7a68bcaba70a` |
| Morning brief | Enabled daily at 05:30. Reads today’s workout and includes it verbatim above the market update. | `b03336d7-7b3a-42d4-8c57-f64fc7d977d7` |

The existing `groundhog-outbox-telegram` job processes messages every 30 seconds. The first run calls `scripts/weekly_workouts.py generate --week 2026-12-28 --model openai/gpt-5.6-luna` with the production venv, then enables the recurring job using shell `&&`. The recurring job uses `--next-week`. Both generation jobs have delivery disabled. Saving or replacing a plan no longer queues a whole-week Telegram event. Failure alerts remain enabled through the outbox.

The brief prompt is versioned at `deploy/openclaw/prompts/morning-brief.txt`. It runs `venv/bin/python scripts/weekly_workout_morning.py` in the production app directory. This reader prints today’s workout only, prints nothing on Wednesday/Sunday, and never writes or sends a message. Monday/Friday report a missing plan; Tuesday/Thursday/Saturday print the fixed wall-squat reminder. The brief sends one combined response through its existing Telegram delivery.

## What to check next

1. After Sunday’s run, check OpenClaw history and confirm the recurring job is enabled. The first job can disappear on success. Check for one saved row in `weekly_workout_plans` for December 28. From the production app directory, `venv/bin/python scripts/weekly_workouts.py show --week 2026-12-28` reads the plan privately.
2. Confirm Sunday saves the week without a `weekly_workout_plan_ready` outbox message. The portal at `/groundhog/tradingview/weekly-workout` shows next week on Sunday and the current week otherwise. Check Monday’s single 05:30 brief: only Monday’s workout, unchanged, above the market update. Confirm there is no 05:25 message. Issue #46 stays open until live delivery is verified.
3. If generation fails, inspect the error and the `weekly_workout_plan_failed` notice. The recurring job will stay disabled. After fixing the cause, rerun the first command once if needed and enable the recurring job after a successful save. If the plan already exists, check delivery and activation directly. Avoid `--replace` unless explicitly requested.

## Delivery change verification

- 40 planner, portal, benchmark and semantic-search tests passed, including from the isolated planner branch after building the chart assets.
- Production checks confirmed the 05:25 job is disabled, the brief remains enabled at 05:30 Phoenix, and its prompt matches `deploy/openclaw/prompts/morning-brief.txt`.
- Production reader checks passed for a workout day, a wall-squat day and both rest days. No legacy weekly/morning messages were pending. No Telegram test message was sent.
- The original mixed-tree regression run covered 419 tests: five MCP tracing tests failed and five tests were skipped. The tracing failures concern missing spans; this change does not modify tracing.
- The isolated planner branch regression run covered 411 tests after the chart build: the same five MCP tracing failures remained, two tests were skipped, and no other tests failed.
- The first live combined brief remains unverified.

## Gaps and decisions

- The spec called for four previews before saving. Jan 4 passed once. Jan 11 failed because a station exceeded its work interval. The prompt was tightened afterward. Jan 18 and 25 were skipped at the user’s request. No December 28 preview was run. The user wants short, targeted checks and stopped the preview loop at Jan 11.
- The morning reader is read-only. No workout text appears on Wednesday/Sunday, including when no plan exists. The first combined brief still needs live verification; no Telegram test message was sent during this change.
- Monday determines the annual brief. The private `data/training/2026.md` was created from the planner’s goals, layout and rules for Dec 28. The Jan 4 week uses `2027.md`. Both stay outside Git.
- Luna works through OpenClaw’s subscription login. Direct API billing failed. Keep the planner on the Gateway. Only eligible gym workout sections and generic rules/reference examples may go to Luna. Keep health data, results, annual briefs, credentials and private logs local. Never paste them into ChatGPT or GitHub.

The main implementation is in `agent/weekly_workouts.py`, `scripts/weekly_workouts.py`, `scripts/weekly_workout_morning.py` and `chart_app/weekly_workout.py`. Supporting changes cover events, schema, the portal route and navigation, and the training folder setting. System76 also needed `scripts/fitness_benchmarks.py` to start the chart service.
