# Groundhog MCP Service Tools

OpenClaw connects to the `groundhog` stdio MCP server. Groundhog exposes local
facts, derived retrieval results, and state; OpenClaw chooses the user-facing
wording and delivery channel.

## Semantic Retrieval Architecture

`search_documents` is the read-only semantic retrieval boundary for stored
workout plans, historical weekly Supertrend alerts, user-authored ticker notes,
Garmin activity-progress notes, and generated summaries. Its supported domains are
`workout`, `stock_alert`, `stock_note`, `activity_progress`, and `summary`.

```text
workouts (authoritative rows)
  → whole-plan + recognized section chunks
  → local Ollama /api/embed batches
  → semantic_chunks (derived DuckDB rows)
  → query embedding + DuckDB list_cosine_similarity
  → one best chunk per workout, ranked evidence returned to the agent

stock_alerts (authoritative rows; weekly Supertrend flips only)
  → one derived alert chunk with ticker/direction metadata
  → local Ollama /api/embed batches → semantic_chunks

stock_notes (authoritative active user-authored ticker notes)
  → local Ollama /api/embed batches → semantic_chunks
  → query embedding + DuckDB list_cosine_similarity

derived_artifacts (daily_summary and weekly_review text)
  → local Ollama /api/embed → embedding on the same artifact row
  → query embedding + DuckDB list_cosine_similarity → stored summary text
```

The derived index stores the source workout ID and date, chunk kind/index,
optional section label, title, original chunk text, metadata, content hash,
embedding model, vector, and timestamps. A whole-plan `day` chunk is created
for every non-empty plan. Additional `section` chunks are created for recognized
Fitness, Performance, HYROX, Tread, Row, and Floor headings. The chunk text is
enriched before embedding with plan metadata and expansions for common workout
abbreviations (for example, `DB` → dumbbell and `EMOM` → every minute on the
minute).

The index is safe to rebuild: synchronization reads source rows, calls Ollama
outside a DuckDB write lock, then upserts only chunks whose content hash or
embedding model changed and deletes stale chunks. Workout rows are never
modified. Searches refresh the workout index by default; operators can also run
`python scripts/index_semantic_documents.py [--domain workout|stock_alert|stock_note|activity_progress|summary|memory|all]` or
add `--dry-run` to validate without writing.

Daily summaries and weekly reviews embed automatically when saved. They keep
their content, embedding, embedding model, and content hash together in
`derived_artifacts`; no copy is made in `semantic_chunks`. Unchanged content
and model reuse the existing vector. Failed embedding leaves the summary saved
and pending; summary search or `--domain summary` retries it. Search excludes
stale hashes, other models, and incompatible dimensions. Summary results are
generated interpretations; exact calculations still use structured records.

## Direct Command Boundary

Telegram `/ask` transport, spending screenshot ingestion, and ticker-note writes bypass
OpenClaw model routing. The registered OpenClaw
`groundhog-ask-router` command invokes the guarded Groundhog agent directly and returns only
its final output. The registered OpenClaw
commands `/expense` and `/expense-category` are provided by
`deploy/openclaw/plugins/groundhog-spending-router`. `/expense` durably queues
the exact attachment for the media worker, while `/expense-category` invokes
`ingestion.spending` directly. This deterministic route prevents the chat model
from treating an expense upload as a general image question or repeatedly
deciding whether to call a tool. Do not add an overlapping spending-write MCP
tool unless the direct-command design is intentionally replaced. The
`groundhog-stock-notes-router` plugin similarly owns `/stocks-add-notes`,
`/stocks-edit-notes`, `/stocks-delete-notes`, and `/stocks-notes`.

## Service Tool Contract

The Groundhog data, calendar, and Mac Reminders servers publish input and output
schemas in `tools/list`. Programmatic clients can read `structuredContent` and
fall back to the existing text block when talking to an older server. A tool
error uses MCP's `isError` field. For calendar operations, check the returned
`status` before treating a result as success.

Data tools with list results use a `rows` field. Semantic search also includes the
`domain`, which determines the fields in each row. SQL returns `columns` with
DuckDB names and types, plus positional `rows`, so duplicate column names are
preserved. Stock pagination retains its existing metadata. An empty row list
means the tool succeeded and found no matching rows.

Stock research uses a focused read-only tool set:

| Tool | Purpose |
| --- | --- |
| `query_stock_alerts` | Recorded events; exact types, buy/sell direction, relative dates, latest matching event per ticker |
| `summarize_stock_alerts` | Full counts and distinct tickers, grouped by ticker/type/direction/timeframe/day/week/month |
| `query_stock_signals` | Latest stored or historical SMA/Supertrend observations, including indicator alignment |
| `query_stock_prices` | Latest stored closes or historical OHLCV for one or many tickers |
| `compare_stock_performance` | First-to-last observed close changes, rankings, ranges, volume |
| `get_stock_moving_averages` | Weekly simple moving averages from completed Friday-ending weeks |
| `get_stock_overview` | Price, SMA50/200, current indicator observations, recent alerts, active notes |
| `get_stock_alert_outcomes` | Forward price changes over stored sessions, with incomplete horizons explicit |
| `get_stock_data_coverage` | Available sources, observed date coverage, and unsupported data categories |

The LLM chooses the tool for weekly moving-average requests by default.
Set `GROUNDHOG_ASK_WEEKLY_SMA_ROUTING_ENABLED=1` to enable the direct weekly
SMA route. Set it to `0` or pass `--no-weekly-sma-routing` to
`python -m scripts.ask_groundhog` to let the LLM choose. These controls apply
when `GROUNDHOG_ASK_ROUTING_ENABLED=1`.
The LLM chooses tools for most other stock requests. Use `query_stock_notes`
for exact note matches and `search_documents` for meaning-based searches.

Tools accept optional `period` (`2w`, `14d`, `3mo`, `1y`, `today`, `yesterday`,
`this_week`, `last_week`, `this_month`, `last_month`, `ytd`, `all`) or explicit
inclusive dates. Numeric periods include the reference day; two weeks means
14 calendar dates. Weeks run Sunday–Saturday. `as_of` defaults to today in
the configured business timezone and bounds available observations. Future
reference dates, reversed ranges, and mixed relative/explicit windows are
rejected. Omitted dates mean all prior history; performance defaults to `1mo`.

Paged results include `rows`, page `count`, full `total_count`, `truncated`,
`next_cursor`, `window`, source name, and latest available source date. Requests
for all results must follow pagination. Aggregate totals cover all matching
records. Events and latest indicator state are separate concepts: filtering a
state by direction happens after selecting its most recent observation.

Price comparisons describe stored close changes, not portfolio profit or
dividend-adjusted total returns. Alert outcomes count stored sessions after
the first bar on/after an event; no later than `as_of` is observed. Incomplete
horizons never receive full-horizon returns. Snapshot notes are current active
text; historical revisions are not reconstructed by `as_of`.

| Tool | Input | Result | Ownership |
| --- | --- | --- | --- |
| `search_documents` | semantic query, domain, optional filters | JSON list of ranked semantic evidence | Groundhog refreshes its derived local index and reads canonical facts |
| `get_recent_events` | optional `limit` | JSON list of durable events | Groundhog reads facts |
| `get_pending_outbox` | optional `limit` | JSON list of pending delivery items and source event data | Groundhog exposes pending facts |
| `get_agent_run_status` | none | JSON list with the most recent job run | Groundhog exposes job health |
| `get_latest_alerts` | optional `limit` | JSON list of recent stock alerts | Groundhog exposes analytics results |
| `mark_outbox_delivered` | `outbox_id` | JSON list with the updated delivery record | OpenClaw confirms it delivered an item |

`mark_outbox_delivered` is idempotent. It does not send any message and does
not change the original event. OpenClaw must only call it after successful
delivery through its own configured channel.

The Linux deployment uses `scripts/openclaw_deliver_outbox.py` for Telegram
delivery. It reads pending rows through `get_pending_outbox`, sends through
OpenClaw's Telegram channel, and calls `mark_outbox_delivered` only after a
successful send response.

### `search_documents` contract

Required input: `query`. Optional inputs are `domain` (`workout`,
`stock_alert`, `stock_note`, `activity_progress`, or `summary`),
`top_k` (1–10, default 5), inclusive `start_date` and `end_date`, exact
case-insensitive `section`, and exact case-insensitive `structure_type`.
Stock-alert retrieval accepts exact case-insensitive `ticker` and `direction`
(`bullish` or `bearish`) filters. Ticker-note retrieval accepts `ticker`.

Groundhog embeds the query with the configured local embedding model, limits
candidate chunks to the same embedding model, applies supplied filters, and
uses DuckDB cosine similarity. Multiple matching chunks from the same workout
are deduplicated so the response contains one highest-scoring evidence item per
workout. Each result includes the stable `source_id`, workout date and metadata,
the matching chunk/section, its text, the full authoritative workout description,
and a similarity score.

Use this tool for requests by meaning, movements, equipment, format, similarity,
or training focus, plus historical weekly Supertrend alerts and ticker notes by
meaning or similarity. Use `get_workout_for_date` for a known date,
`query_stock_alerts` and `query_stock_notes` for exact filtered listings, and
`run_sql` for unsupported counts, aggregates, or current signal-state questions.
The deterministic `/ask` router enforces this distinction for confident routes;
the general agent remains the fallback for ambiguous requests.
Do not embed OHLCV bars or use semantic search for deterministic market calculations.

## Local LLM Boundary

Groundhog may use the configured local Ollama model to create daily summaries
and weekly reviews over stored facts. It may rank pending outbox items, but it
must not write raw health, activity, stock, signal, alert, or memory records;
change systemd configuration; or mark an item delivered. Generated summaries
are stored in `derived_artifacts` and require OpenClaw or user review before
any user-facing delivery.

Workout semantic search uses only local Ollama embeddings (`qwen3-embedding:0.6b`
in the current configuration). No workout text or query is sent to an external
embedding service. Embeddings rank stored evidence; they do not create workout
facts, schedule a workout, save a selection, or alter a plan.

The same local-only boundary applies to stock retrieval. Qualifying canonical
`stock_alerts` rows and active canonical `stock_notes` rows each supply their
own derived chunks. Only `supertrend_weekly_bullish` and
`supertrend_weekly_bearish` alert rows are indexed.
