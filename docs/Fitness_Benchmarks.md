# Timed fitness benchmarks

A benchmark fixes the movements, equipment, scaling, scoring and rest rules for a repeatable test. Keep the same key for each attempt. Give a different test or scaling a new key. The calendar reserves one morning per benchmark and leaves the rest of the week available.

## Save and compare

Set `GROUNDHOG_DB_PATH` and initialize the database with `python ingestion/schema.py`. The examples below use a fictional course. Keep real data on the Groundhog host.

```sh
python scripts/fitness_benchmarks.py define course-v1 --name 'Course trial' \
  --objective 'Improve endurance' --first-date 2025-06-30 \
  --protocol 'Two laps of the marked course for time, including rest'
python scripts/fitness_benchmarks.py record course-v1 --on 2025-06-30 --seconds 600
python scripts/fitness_benchmarks.py week 2025-12-15
python scripts/fitness_benchmarks.py show course-v1
```

For a synced attempt, use its numeric Garmin ID and local activity date. The ID and date must match the same stored activity. The caller confirms the protocol was followed by choosing the series. Groundhog never guesses from a cardio activity's name.

```sh
python scripts/fitness_benchmarks.py record course-v1 --on 2025-12-15 --garmin-id "$GARMIN_ID"
python scripts/fitness_benchmarks.py --json show course-v1
```

Optional `--notes` and `--recovery-drop` (bpm) preserve information absent from the import. A duplicate submission is harmless. A conflicting time, protocol or reused activity is rejected. One official score per series per local date is supported.

## Scoring and planning

- `fitness_benchmark_results` keeps the original elapsed score including breaks. The activity link supplies available heart rate, training effect, zones and laps. A manual score carries no inferred Garmin data.
- `fitness_benchmark_progress` orders attempts by date and reports changes vs the previous attempt and initial score. Positive seconds saved means faster. A baseline has no previous comparison. JSON includes zone changes in seconds and heart-rate changes in bpm, calculated as current minus previous. Lap comparisons require the same number of laps.
- `fitness_benchmark_plan` supplies the objective, protocol and previous performance for each fixed morning. The first appointment uses the specified day. Subsequent dates are the Mondays of the weeks containing June 30 and December 21. The calendar extends automatically through two years beyond the current year or start year, whichever is later.
- `week` accepts any date within the Monday–Sunday week. Reserve the returned slots before filling regular workouts. An empty result leaves the week unchanged. These records do not send notifications or create calendar events.

## Annual training brief

Keep user-approved annual principles in the local, gitignored file
`data/training/YYYY.md`. The week’s Monday determines the year of the brief.
Read that file before selecting or adapting weekly workouts, then check
`fitness_benchmark_plan` for fixed appointments. Report a missing brief instead
of inventing personal objectives. Quarterly and monthly focuses can be added
when agreed with the user.

The brief is edited through discussion. It needs no objectives database,
embedding index or automated objective decomposition.

Use the [weekly planner](Weekly_Workout_Planner.md) to generate a source-grounded
plan from this brief and the stored Fitness sections. Scheduling and delivery
remain separate.
