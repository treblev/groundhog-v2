# Weekly workout planner

> **Status: merged and deployed.** [PR #61](https://github.com/treblev/groundhog-v2/pull/61) is merged into `main`; code release `56f5bcc` is deployed. The 05:30 brief, disabled 05:25 job and disabled whole-week delivery were verified live. The first generation is scheduled for Sunday, December 27, 2026 at 19:00 Phoenix for the week of December 28; recurring generation starts after a successful save.

## Goal

Write two varied, intermediate workouts a week, for Monday and Friday mornings.

- General fitness. No event training and no week-to-week progression.
- Effort about 7/10, with loads that leave 2–3 reps in reserve.
- 45 minutes: 5 warm-up, 35 main, 5 cooldown.
- Different movements and formats each week.
- The twice-yearly Kelly benchmark tracks improvement. No workout logging or feedback is needed.

## Weekly layout

| Day | Plan |
| --- | --- |
| Monday AM | Planned workout |
| Tuesday | Own lower-body workout + wall squats |
| Wednesday | Nothing planned |
| Thursday | Own lower-body workout + wall squats |
| Friday AM | Planned workout |
| Saturday | Wall squats |
| Sunday | Nothing planned |

Wall squats are 4 × 2 minutes with 2 minutes rest, 14 minutes total. A scheduled benchmark replaces the Monday or Friday workout and keeps its exact protocol. If its initial appointment falls on another weekday, keep that date; its morning delivery takes priority over the normal reminder or rest day.

## How a week is made

Runs Sunday at 19:00 Phoenix, after the existing 17:00 and 18:00 jobs.

1. **Check the week.** Reserve any benchmark. Write only the open slots.
2. **Find.** Local Ollama embeddings pick about five past gym workouts per slot. Skip sources used in the last 28 days. If too few remain, allow the oldest used ones again.
3. **Write.** OpenClaw's configured Luna model writes each workout from those sources, the reference set and the training rules below.
4. **Check.** Python validates the result. On failure, send the reasons back to Luna. Stop after three attempts.
5. **Save.** Store the week in `weekly_workout_plans`. Do not send the week to Telegram.
6. **Alert on failure.** Save nothing and send a short Telegram message on Sunday night so the job can be rerun.

### Source filter

Judge each section of a gym day on its own, never the whole day.

1. **Use** sections headed `Fitness` or `Fitness + Performance`. Ignore Performance, Hyrox and all other sections.
2. **Reject** a section if its own text mentions rings or snatches. The same words elsewhere that day do not matter.
3. **Skip** sections with no workout in them, such as "Closed" or event notices.
4. **Send** Luna only the text of the section that passed.

| Gym day | Result |
| --- | --- |
| Fitness: DB rows and push-ups. Hyrox: DB snatches | Use the Fitness section |
| Fitness: DB snatches and V-ups | Reject |
| Fitness + Performance: run, lunges, step-ups | Use |
| Fitness + Performance: "Closed" | Skip |

## Training rules

- Main work uses two to four movements plus a run, row or bike.
- Include one or two hard movements per workout, such as thrusters, wall balls, burpees, box jumps, V-ups, renegade rows or hard bike efforts.
- Cover squat, hinge, push, pull and core across the week.
- Use at most one squatting or jumping movement on Monday, because Tuesday is a lower-body day.
- Rotate formats: AMRAP, EMOM, work/rest intervals, "every X minutes" and long rounds. Monday and Friday use different formats.
- Avoid repeating the previous week's main movements.
- No rings, snatches, advanced gymnastics or technical Olympic lifts.
- Box jumps step down. Give an easier swap for each hard movement.

## Reference set

These eight workouts set the difficulty. To change the level, change this set.

| # | Main 35 minutes |
| --- | --- |
| 1 | **AMRAP:** 400 m run, 15 push-ups, 15 wall balls, 15 sit-ups |
| 2 | **EMOM, 7 rounds:** 15 Russian KB swings / 12 DB push presses / 16 KB gorilla rows total / 45 s hard bike / rest |
| 3 | **Every 7 min, 5 rounds:** 400 m run, 12 DB thrusters, 15 V-ups, rest until the next round |
| 4 | **40 s on / 20 s off, 7 rounds:** DB floor press, DB bent-over rows, DB Romanian deadlifts, hard bike, full minute off |
| 5 | **Two 16-min AMRAPs, 3 min rest between:** A) 200 m run, 10 box jumps, 10 push-ups. B) 300 m row, 12 DB bent-over rows, 12 sit-ups |
| 6 | **Every 5 min, 7 rounds:** 300 m run, 15 Russian KB swings, 10 renegade rows total, rest until the next round |
| 7 | **3 rounds, 35-min cap:** 600 m run, 30 wall balls, 20 DB bent-over rows, 20 push-ups, 40 sit-ups |
| 8 | **45 s on / 15 s off, 7 rounds:** burpees, KB deadlifts, DB shoulder press, hard bike, full minute off |

Luna matches their level. It must not copy one.

## Python checks

- The main work fits 35 minutes, using a small table of estimated seconds per rep and per 100 m.
- In "every X minutes" formats, at least 60 seconds of rest remains per round.
- One or two hard movements, and no excluded ones.
- The week covers squat, hinge, push, pull and core.
- Monday's leg limit is met, and the two formats differ.
- The workout is not a copy of a reference or source workout.

In a benchmark week, apply the weekly coverage check only to what the open slot can reasonably cover.

## Privacy

Luna is an OpenAI model accessed through the OpenClaw Gateway. This planner is the only exception to the local-only rule in [AGENTS.md](../AGENTS.md).

- **Personal data sent:** eligible past gym workout section text only. The prompt also includes the fixed reference set and generic training rules. Previous-week repeat checks stay local; movement names are not sent.
- **Authentication:** OpenClaw uses the configured ChatGPT/Codex subscription sign-in for Luna. This is separate from the API key stored in the app's private `.env`; the planner does not use that key or API credits.
- **Never sent:** Garmin, sleep or other health data, workout results or notes, the annual brief's text, blood-pressure goals, names or account details.

The annual brief at `data/training/YYYY.md` stays local and outside Git. It can guide the local embedding search. Embeddings run on local Ollama.

## Storage

One row per week in the `weekly_workout_plans` table in Groundhog's DuckDB, keyed by the Monday date. In production that is `/home/openclaw/data/groundhog/groundhog.duckdb`.

Save the workouts, source workout IDs and dates, model name and creation time. A saved plan is final and has no approval step. Running the job again returns the saved week. Replacing it needs an explicit flag.

## Portal and Telegram

- The existing Groundhog portal exposes a read-only page for the coming week's saved plan. It never generates a plan.
- Sunday generation saves the whole week for the portal and daily brief. It sends no weekly Telegram message, including on retries or replacements.
- If generation fails, save no plan and queue one generic Telegram retry notice for that week.

## Morning delivery

The whole morning brief moves from 07:00 to **05:30 Phoenix**, with the day's workout at the top.

| Day | In the brief |
| --- | --- |
| Monday, Friday | Full workout, or the scheduled benchmark |
| Tuesday, Thursday, Saturday | One line: "Wall squats, 4 × 2 min" |
| Wednesday, Sunday | Nothing |

- The brief only reads the saved plan. It never generates one.
- The 05:30 brief runs `scripts/weekly_workout_morning.py` and includes its output verbatim at the top of the same message, followed by the market update. The brief's model must not rewrite reps, rest or times. No separate workout message is sent.
- On Monday or Friday, if no plan is saved, say so. Wall-squat reminders do not require a saved plan. Wednesday and Sunday produce no workout text unless a fixed benchmark is saved for that date.
- The old 05:25 workout automation is disabled. The reader never generates a plan or queues an outbox event.
- The deployed brief instructions are kept in `deploy/openclaw/prompts/morning-brief.txt`.

## Build order

1. Fix the source filter in `agent/weekly_workouts.py`, with a test for each row of the [source filter](#source-filter) table. **Done.**
2. Add the OpenClaw Luna call, reference set and Python checks. Review four sample weeks before saving any. **Done. Jan 4 preview passed; Jan 11 failed a timing check and the prompt was tightened. The user stopped further previews.**
3. Add the model name and explicit replace behavior to storage. **Done.**
4. Deploy the build to System76. **Done. Reconciled release deployed from `main`; portal returned HTTP 200.**
5. Add the Sunday job and failure alert (#46). **Scheduled for December 27. The first recurring run is January 3 after a successful save.**
6. Move the brief to 05:30 and add the workout (#46). **Done; today’s workout is included in the 05:30 brief. The separate 05:25 job is disabled.**

Groundhog invokes the OpenClaw Gateway CLI and passes the configured provider/model. The OpenClaw Gateway selects its saved subscription sign-in. The workout planner removes `OPENAI_API_KEY` from the CLI child environment to avoid using API-key billing by mistake.

## Current code

The local implementation is available through `scripts/weekly_workouts.py`:

```sh
python ingestion/schema.py
python scripts/weekly_workouts.py generate --week 2027-01-04 \
  --model openai/gpt-5.6-luna --preview
python scripts/weekly_workouts.py show --week 2027-01-04
```

- `--preview` validates without saving. Remove it to save; use `--replace` to explicitly replace a saved week.
- OpenClaw authentication and usage apply; the planner does not require OpenAI API credits.
- The annual training brief is required and used only for local source search. It is not sent to Luna. The Monday date determines the year. The December 28 week uses a private 2026 brief based on this document’s goals, weekly layout and training rules.
- Source filtering is section-local; `Fitness + Performance` is eligible and other sections do not taint it.
- A valid saved plan is final and is returned on later runs. Portal reads the whole week; the 05:30 brief reads only today’s workout.
- The first scheduled plan generation and combined morning-brief delivery are still pending; the Sunday job enables only after generation succeeds.

Tests:

```sh
(cd chart_app/web && npm ci && npm run build)
python -m unittest tests.test_weekly_workouts tests.test_weekly_workout_portal \
  tests.test_fitness_benchmarks tests.test_semantic_search \
  tests.test_fitness_workflow tests.test_readonly_apps tests.test_operations_view
python -m unittest discover -s tests -p 'test_*.py'
```

## Interval timing

Each cardio or movement item is a separate station. Complete its target within the work window; rest if finished early and stop at the timer if unfinished. Station rest follows every station, including the final one. Extra round rest is additional and occurs only between rounds. New interval blocks target 35 minutes and must last 33–37 minutes inclusive. Saved plans display their calculated main and total durations without being regenerated.
