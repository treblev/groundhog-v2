# Groundhog hybrid platform

**Decision accepted · Proposal B · Implementation pending**

Consolidate Groundhog locally first. Keep System76 as the authority for personal data and production workflows. Use AWS for an external host heartbeat and a separate market-data experiment. Expand cloud responsibilities only when measurements justify the cost and operational work.

The first milestone is one reliable answer to **“Did every expected job finish and produce fresh data?”** The market-data pilot comes after that.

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
| AWS heartbeat | Detect missed System76 check-ins and notify independently of OpenClaw |
| AWS market pilot | Private S3 snapshots and optional compute for approved market data |

Keep one application with internal modules for markets, fitness, health, spending, journal and calendar integration. Share database access, job tracking, notifications and tracing. Keep independently supervised workers where they need different lifetimes. A single release can run several processes.

OpenClaw triggers a job. Groundhog executes it, records the outcome and queues any notification. OpenClaw delivers the message. A delivery retry must never rerun ingestion.

### Interactive clients

The [TradingView implementation](../chart_app/server.py) already exposes an MCP App. The [browser host](../chart_app/web/host.js) discovers the chart tool, reads its UI resource and connects the sandboxed view to the server. Keep browser bookmarks and deep links. Reuse the same view in other [MCP Apps hosts](https://modelcontextprotocol.io/extensions/apps/overview) after compatibility testing.

Build Operations next. Add fitness, spending, health and journal views as their workflows stabilize. Start with direct local connections. Introduce a gateway only when multiple clients need shared routing or different permissions.

**Gateway decision.** Drop Azure API Management from the plan. Neither AWS experiment needs an API gateway. Revisit an MCP gateway only under the criteria in phase 3.

## Rollout

Each phase has a completion test. Approval of this direction does not deploy infrastructure, change schedules, authorize data transfers or replace protected interfaces.

### 1. Establish one production inventory

- Map every scheduled command, timer, worker, plugin, agent and MCP server to an owner, release, trigger and expected output. Include disabled entries separately.
- Investigate the weekend crypto failure. Capture launcher errors even when database initialization fails before a run record exists.
- Reconcile both checkouts, preserve local watchlist overrides and verify the chart build. Point each service at one versioned release with a rollback path.
- Add a read-only health command that compares expected runs with scheduler state, process health, completed runs and data freshness.

**Pass when** all services report the intended release and a simulated missed start, failed process and stale output each appear in one report. Verify rollback before retiring the old checkout.

#### External heartbeat for System76

Learn IAM, EventBridge Scheduler and Lambda by detecting a problem local monitoring cannot report during a power or network outage. Run this exercise independently of the market pilot. A missed check-in means the host, network, credentials or sender may have failed. A fresh check-in proves only that the sender reached AWS. Keep job freshness checks separate.

```text
System76 ── outbound HTTPS every 5 min ──► private S3 object
                                                 ▲
EventBridge Scheduler ── every 5 min ──► Lambda ──┘ HEAD
                                          │
                                          ▼
                                CloudWatch alarms ──► SNS email
```

**Proposed lab defaults**

1. Review region, budget and Terraform plan before provisioning. Give the heartbeat its own resources and state so market lab cleanup cannot disable monitoring. Confirm the SNS email subscription and test delivery outside OpenClaw.
2. Run a small Linux sender independently of OpenClaw and DuckDB. Start manually in the lab. Get approval before installing a recurring host timer. Every five minutes overwrite one empty object at `heartbeat/host-01` in a private, encrypted, unversioned bucket. Use bounded timeouts and send no hostname, logs or personal records. No inbound home network access is needed.
3. Configure [EventBridge Scheduler](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-targets-templated.html) to invoke Lambda every five minutes with the flexible window off. Read S3's [LastModified](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadObject.html) and publish the age in seconds to CloudWatch. If the read fails, log a sanitized error and fail the invocation. Never substitute a zero age.
4. Send [CloudWatch alarm state changes](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/AlarmThatSendsEmail.html) to SNS. Alert on one five-minute period with age at least 900 seconds. Keep the prior state on missing age data. Use a second alarm on the age metric's sample count below one for two consecutive five-minute periods, treating [missing data as breaching](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/alarms-and-missing-data.html). Label this alert “Heartbeat checker unavailable.” Send recovery on return to OK. Measure actual delivery delay during testing.

**IAM exercise**

| Identity | Minimum access |
| --- | --- |
| Linux sender | Temporary credentials, for example via [IAM Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/introduction.html) with a managed certificate. Allow only `s3:PutObject` on the heartbeat key. |
| Scheduler execution role | Allow Scheduler to invoke only the checker Lambda. |
| Lambda execution role | Allow `s3:GetObject` on that key for HEAD, metric writes in the dedicated namespace and logging to its own log group. |
| CloudWatch alarms | Restrict publishing to the dedicated SNS topic to the expected alarms and account. |

**Pass when** the sender cannot read, list, delete or write elsewhere. Pause only the sender, verify one stale alert and one recovery after resuming. Pause Scheduler separately and verify the checker alarm and recovery. Confirm normal operation produces no repeated emails. Record detection time and estimated monthly cost before keeping the monitor.

**Rollback** Disable alarm actions, stop the sender and Scheduler, revoke sender access and remove only the heartbeat resources after reviewing the Terraform destroy plan.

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

Keep production on System76. Compare the same stock query against a local Parquet file and a private S3 copy. Disconnect AWS and confirm Groundhog still works. A failed export, expired AWS session or lab outage must leave local workflows available.

Complete 4.1–4.3 first. Stop there if remote storage meets the need. The archive, Lambda, gateway and K3s experiments are independent options.

#### 4.1 Build the first snapshot offline

1. Create a proposed exporter at `scripts/export_market_snapshot.py` with a local-only default. Develop against synthetic fixtures. For the pilot, select AAPL and MSFT for 2025 only with export approval and provider permission. Otherwise use synthetic data with the same schema. Never derive the export list from holdings or the full watchlist.
2. Read [stock_watchlist](../ingestion/schema.py) in a consistent read-only transaction outside the writer window. If the database is busy, defer the export. Keep [ingestion](../ingestion/stocks.py) and [signals](../analytics/signals.py) unchanged.
3. Select only the columns below. Sort by ticker and date. Write one Parquet file locally under the ignored data directory. Keep paths in the existing configuration system. Obtain approval before editing protected settings.
4. Inspect the output schema and values locally. Reject unexpected columns, symbols, dates, duplicate keys or missing requested symbols. Preserve source nulls and decimal precision.

| Allowed columns | Type |
|---|---|
| date, ticker | DATE, VARCHAR |
| open, high, low, closing_price | DECIMAL(10,2) |
| volume | BIGINT |

Exclude `created_at`, account details, holdings, notes, alerts, personal records, screenshots, logs and the database file itself. Apply the same boundary to object names, metadata, cloud logs and Terraform state.

**Pass when** the source and local file match in both directions using SQL `EXCEPT ALL` over the seven columns. Run twice and verify identical logical rows. Test an unexpected column and an out-of-scope ticker. Both must fail before upload.

#### 4.2 Provision a small AWS sandbox

1. Choose a region and a spending threshold before deploying. Start with a proposed **$5 monthly alert** and a second alert at 50%. [AWS Budgets](https://docs.aws.amazon.com/cost-management/latest/userguide/budgets-managing-costs.html) can report late. Alerts do not cap spending.
2. Define the sandbox in Terraform under a proposed `deploy/aws/market-lab/` directory. Review the plan before applying. Keep state and credentials outside Git. Tag resources by project and environment.
3. Create one private S3 bucket with [Block Public Access](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html), encryption at rest and a policy requiring HTTPS. Use short-lived credentials. Separate the publisher's write access from the analyst's read access. Scope both to the lab prefix and reserve deletion for cleanup.
4. Test with a synthetic object. Verify anonymous access fails, the analyst can read but cannot upload, and the publisher cannot write outside the approved prefix.

**Pass when** permission tests behave as expected, the budget alert destination is verified and a second Terraform plan shows no changes. No EC2 instance, managed Kubernetes cluster or always-on database is needed.

#### 4.3 Query S3 directly from local DuckDB

1. Confirm data usage rights before uploading real prices. Publish the validated file to an immutable key such as `market/v1/equities/year=2025/<snapshot-id>.parquet`. Derive the ID from canonical rows and schema. Skip an existing identical snapshot and reject conflicting content.
2. Use a disposable DuckDB session with [S3 support](https://duckdb.org/docs/stable/core_extensions/httpfs/s3api) and temporary credentials. Test the repository's pinned DuckDB version first. Keep secrets out of SQL history.
3. Run this query twice, substituting the exact S3 object URI and then the local file path. An exact path avoids counting old snapshots twice.

```sql
SELECT ticker, count(*) AS bars, min(date) AS first_day,
       max(date) AS last_day, arg_max(closing_price, date) AS latest_close
FROM read_parquet('<snapshot-uri>', hive_partitioning = false)
GROUP BY ticker
ORDER BY ticker;
```

4. Repeat the full row comparison from section 4.1 against S3. Record elapsed time, object size, requests and observed transfer cost. Remove AWS access from the lab session and rerun a local price lookup.

**Pass when** both comparisons match, the local lookup succeeds offline and a repeated upload creates no duplicate data.

#### 4.4 Expand the archive safely

1. Add approved years and symbols in batches. Keep equities and crypto separate. Start with annual files and measure before adding smaller partitions.
2. Rebuild changed years, including historical corrections. Upload new files first. Validate them, then publish a manifest listing exactly one active object per asset class and year. Use a single publisher. Readers load one manifest per query.
3. Simulate an interrupted upload and a corrected historical price. Verify readers see the previous complete snapshot until publication. Restore the prior manifest to test rollback.
4. Keep exports manual initially. [Production operations](Linux_Operations.md) use weekday OpenClaw stock runs and a separate weekend crypto timer. Any future automation needs explicit approval and must run independently after successful ingestion.

**Pass when** a correction replaces one value without duplicating a key, retries are harmless and failure leaves the previous archive readable.

#### 4.5 Try cloud compute with Lambda

Package DuckDB in a Lambda container image. Give it read access to the approved snapshot and write access only to a separate results prefix. Invoke it manually to calculate each symbol's monthly high and low. Use the snapshot ID and calculation version as the result key.

**Pass when** the result matches local SQL, a retry produces one result and the function succeeds with System76 offline. This proves independent analysis of an existing snapshot. Fresh data still depends on local ingestion. Consider EventBridge only if recurring cloud runs serve a purpose.

#### 4.6 Test a managed gateway if needed

Use [AgentCore Gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway.html) with public test tools only. Repeat the phase 3 compatibility checks and compare latency, permissions and cost with a direct connection.

**Pass when** the chart renders, denied actions stay blocked, and disconnecting the gateway leaves local tools available.

#### 4.7 Test concurrent access in a local K3s and Quack lab

1. Package the snapshot reader in Docker. Run it as a one-off Job in a dedicated single-node K3s lab namespace with CPU and memory limits. Start with a synthetic file and no production mounts.
2. Run one [Quack server](https://duckdb.org/quack/faq) with a dedicated persistent volume and an internal Service. Verify compatible client and server versions in the lab before changing any production dependency. Only the server opens the lab database file.
3. Connect two client Jobs through Quack. Write disjoint test rows concurrently, retry the jobs and check for duplicates. Recreate the server pod and verify the data survives. Test restore from a separate backup.
4. Keep OpenClaw and Ollama on the host. Run jobs manually. Later, test an OpenClaw command that starts one predefined lab task with narrowly scoped permissions. Keep production schedules intact.

**Pass when** two clients can share the database, a restart preserves rows and stopping K3s leaves production working. A single node still depends on System76.

### 5. Decide where workloads belong

Compare local and hybrid operation using missed runs, lock wait time, chart latency, recovery time, independent availability and monthly cost.

| Evidence | Decision |
| --- | --- |
| Local operation meets requirements | Keep production local and remove unused pilot resources |
| Low-maintenance historical storage is enough | Keep local DuckDB and S3 Parquet |
| Analysis needs to run while System76 is offline | Keep Lambda if the measurements justify it |
| Multiple engines need shared table history | Compare S3 Tables and Iceberg with the Parquet manifest |
| Markets need an independent writable database | Pilot DuckDB on EC2 with EBS, one owning process and a tested restore |
| Concurrent file access remains a bottleneck | Compare the local Quack benchmark with the existing lock strategy |
| Several clients require distinct tool permissions | Compare a local gateway with a managed gateway for public tools |

Use the same approved dataset and queries for each comparison. Measure storage, compute, requests and network transfer separately. If multiple clients need shared SQL while System76 is offline, trial Quack on EC2 with encrypted EBS, private connectivity, authenticated TLS and a tested snapshot restore. This remains a self-managed experiment.

**Pass when** each proposed migration has a measured benefit, an owner, a cost estimate, a recovery test and a rollback plan. Moving private data or inference off the local system requires a separate decision.

## Verification and cleanup

For implementation changes, run the offline regression suite with `python -m unittest discover -s tests -p 'test_*.py'`. Keep AWS integration tests opt-in. Verify existing local stock queries and scheduled job outcomes without triggering duplicate notifications.

To end the market and K3s labs, stop publishers and cloud triggers, revoke lab access, remove only lab objects and any versions, then review Terraform's destroy plan. Remove lab resources and check billing for retained storage or snapshots. Delete the K3s lab namespace and check for retained volumes. Production stays on System76 throughout the pilot.

## Existing operating references

Use the [Linux operations guide](Linux_Operations.md) for current deployment procedures, the [MCP tool guide](OpenClaw_MCP.md) for existing capabilities and the [service roadmap](groundhog_service_roadmap.md) for the original Groundhog and OpenClaw responsibilities.
