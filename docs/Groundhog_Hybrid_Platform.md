# Groundhog hybrid platform

**Decision accepted · Proposal B · Implementation pending**

Consolidate Groundhog locally first. Keep System76 as the authority for personal data and production workflows. Use AWS initially for an isolated market-data experiment. Expand cloud responsibilities only when measurements justify the cost and operational work.

The first milestone is one reliable answer to **“Did every expected job finish and produce fresh data?”** The cloud pilot comes after that.

## Why consolidate

The deployment review found seven enabled Groundhog commands in OpenClaw, a separate weekend crypto timer, six integration plugins and two production checkouts. A failed weekend job was invisible in OpenClaw's successful cron results. Groundhog's shared run history covered only daily stocks and weekend crypto.

A single release, a job registry and consistent execution records address those gaps. A gateway helps clients reach tools. It cannot tell us that a scheduled job never started or that an import produced stale data.

## Target architecture

| Component | Responsibility |
| --- | --- |
| OpenClaw | Conversations, schedules, approvals and notification delivery |
| Groundhog core | Domain logic, ingestion, job execution, events, queues, search and run history |
| MCP interfaces | Existing stdio tools and a proposed HTTP interface for additional clients |
| MCP Apps and browser portal | Interactive views shared across compatible hosts |
| Optional MCP gateway | Route tools, enforce access policies and audit requests across clients |
| Local DuckDB and Ollama | Authoritative records, analytics, private inference, vision and embeddings |
| AWS pilot | Private S3 snapshots and optional compute for approved market data |

Keep one application with internal modules for markets, fitness, health, spending, journal and calendar integration. Share database access, job tracking, notifications and tracing. Keep independently supervised workers where they need different lifetimes. A single release can run several processes.

OpenClaw triggers a job. Groundhog executes it, records the outcome and queues any notification. OpenClaw delivers the message. A delivery retry must never rerun ingestion.

### Interactive clients

The [TradingView implementation](../chart_app/server.py) already exposes an MCP App. The [browser host](../chart_app/web/host.js) discovers the chart tool, reads its UI resource and connects the sandboxed view to the server. Keep browser bookmarks and deep links. Reuse the same view in other [MCP Apps hosts](https://modelcontextprotocol.io/extensions/apps/overview) after compatibility testing.

Build Operations next. Add fitness, spending, health and journal views as their workflows stabilize. Start with direct local connections. Introduce a gateway only when multiple clients need shared routing or different permissions.

## Rollout

Each phase has a completion test. Approval of this direction does not deploy infrastructure, change schedules, authorize data transfers or replace protected interfaces.

### 1. Establish one production inventory

- Map every scheduled command, timer, worker, plugin, agent and MCP server to an owner, release, trigger and expected output. Include disabled entries separately.
- Investigate the weekend crypto failure. Capture launcher errors even when database initialization fails before a run record exists.
- Reconcile both checkouts, preserve local watchlist overrides and verify the chart build. Point each service at one versioned release with a rollback path.
- Add a read-only health command that compares expected runs with scheduler state, process health, completed runs and data freshness.

**Pass when** all services report the intended release and a simulated missed start, failed process and stale output each appear in one report. Verify rollback before retiring the old checkout.

### 2. Standardize jobs and simplify OpenClaw

Register each workload once. Keep the current entry points as wrappers during migration.

| Proposed job | Scope |
| --- | --- |
| `markets.daily` | Prices, signals and alerts |
| `markets.weekend` | Weekend crypto prices only |
| `fitness.sync` | Garmin extraction and incremental import |
| `fitness.progress` | Weekly or monthly progress, keyed by period |
| `journal.review` | Weekly review |
| `calendar.reminders` | Calendar reminders |
| `media.process` | Queued uploads |
| `search.index` | Semantic indexing |
| `notifications.deliver` | Outbox delivery |

Record job name, scheduled occurrence, run ID, attempt, timestamps, outcome, affected rows and sanitized errors. Distinguish a successful zero-row import from a missed execution. Track delivery separately. When DuckDB is busy, retain launcher failures outside the database for later reconciliation.

Preserve Phoenix schedules, including the weekday stock and daily Garmin starts at 5 PM. Measure lock waits and keep network work outside database locks. Test overlapping Sunday work. Any timer migration requires separate approval and a cutover that prevents duplicate triggers.

Keep deterministic commands out of model routing. Share plugin registration, tracing and error handling while preserving upload acknowledgements and approval checks. Review agent permissions before merging roles. Keep private inference local.

**Pass when** each registered workload has a visible outcome, retries produce no duplicate records or notifications, and the Operations MCP App shows upcoming jobs, last success, failures, queue age and stale datasets. Start with read-only controls.

### 3. Reuse MCP tools and apps

- Preserve the existing stdio contract. Add a local HTTP adapter over the same domain functions.
- Render the chart in a second compatible host. Check ticker selection, alert history, deep links in the browser and permission checks for edits.
- If a gateway is warranted, test tool discovery, UI metadata, resource reads, app-only tools and denied writes. Keep private tools local and retain the direct connection as a fallback.

**Pass when** the same chart works in both hosts, unauthorized writes fail, and existing OpenClaw commands still work with the gateway offline.

### 4. Prove the AWS path with a bounded pilot

1. Start offline with two synthetic symbols and one completed calendar year. Use real public prices only after confirming data rights and export approval. Never derive symbols from holdings or a personal watchlist.
2. Export only date, ticker, open, high, low, closing price and volume to Parquet. Reject extra fields and symbols. Preserve precision and nulls.
3. Review a Terraform plan for a private encrypted S3 bucket, scoped publisher and reader permissions, short-lived credentials, budget alerts and cleanup. Agree on a region and spending threshold before provisioning.
4. Query the snapshot from a disposable local DuckDB session using [S3 support](https://duckdb.org/docs/stable/core_extensions/httpfs/s3api). Compare local and remote results with SQL `EXCEPT ALL` in both directions. Repeat the export and disconnect AWS.
5. If useful, run the same query independently in AWS and evaluate [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) with public test tools only.

**Pass when** both comparisons return zero differences, reruns are idempotent, unauthorized reads and writes fail, and production continues with AWS unavailable. Keep personal records, prompts, logs, secrets and the production database file out of the pilot.

### 5. Decide where workloads belong

Compare local and hybrid operation using missed runs, lock wait time, chart latency, recovery time, independent availability and monthly cost.

| Evidence | Decision |
| --- | --- |
| Local operation meets requirements | Keep production local and remove unused pilot resources |
| Analysis needs to run while System76 is offline | Evaluate scheduled cloud queries over approved snapshots |
| Markets need an independent writable database | Pilot DuckDB on EC2 with EBS, one owning process and a tested restore |
| Concurrent file access remains a bottleneck | Benchmark [Quack](https://duckdb.org/quack/faq) in isolation against the existing lock strategy |
| Several clients require distinct tool permissions | Compare a local gateway with a managed gateway for public tools |

**Pass when** each proposed migration has a measured benefit, an owner, a cost estimate, a recovery test and a rollback plan. Moving private data or inference off the local system requires a separate decision.

## Existing operating references

Use the [Linux operations guide](Linux_Operations.md) for current deployment procedures, the [MCP tool guide](OpenClaw_MCP.md) for existing capabilities and the [service roadmap](groundhog_service_roadmap.md) for the original Groundhog and OpenClaw responsibilities.
