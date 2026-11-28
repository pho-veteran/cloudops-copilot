# Domain, workflows and data model

This document describes the CloudOps Copilot domain: the concepts the system stores, the
state machines that govern them, the end-to-end workflows that connect them, who may do
what, and how all of it is laid out in PostgreSQL. Processes, HTTP routes and
integrations are in [interfaces.md](interfaces.md). Diagnosis internals are in
[diagnosis-engine.md](diagnosis-engine.md), and recovery and runtime internals are in
[recovery-and-runtime.md](recovery-and-runtime.md).

Code paths are relative to `services/backend/src/cloudops/` unless they start with
`services/`, `apps/`, `contracts/` or `runbooks/`.

## Availability labels

Every behaviour below is tagged with one of these labels.

| Label | Meaning |
|---|---|
| **Default** | Implemented and active in the default `docker compose up` stack (`compose.yaml`). |
| **Opt-in** | Implemented, but disabled until a trusted deployment operator supplies configuration files or credentials (for example `KUBE_READ_CONFIG`, `DIAGNOSIS_PROFILE_FILE`, `RECOVERY_POLICY_FILE`, `ALERT_INTAKE_CONFIG`). |
| **Fixture-only** | Produced by a labelled synthetic source. The default collection mode `COLLECTION_SOURCE_MODE=development_fixture` (`compose.yaml`) stores synthetic evidence that never satisfies live pack coverage and never authorizes a cluster write. |
| **Simulation-only** | Exists only in the browser simulation at `?simulation=1` (`apps/web/src/main.tsx`, `apps/web/src/demo/model.ts`). It keeps state in localStorage and makes no backend, Kubernetes or model calls. |

## Domain glossary

| Term | Definition | Source |
|---|---|---|
| Workload | One Kubernetes Deployment bound to `(cluster, namespace, name, uid)`. A changed Deployment UID creates a different persisted identity. Retired identities stay readable in history but cannot admit new work. | `features/workloads/models.py` (`Workload`) |
| Scope | The host-configured allowlist of Deployments. Synchronization resolves names to UIDs and records per-target state; it writes application metadata only and grants no writer authority. A singleton row stores the pinned cluster fingerprint and config digest. | `features/workloads/scope_config.py`, `reconcile.py` |
| Observation | A persisted, sanitized rollout-health reading of one workload by the separate observer process (**Opt-in**, `observation` Compose profile). | `features/workloads/observation_*.py` |
| Baseline | An immutable, Operator-confirmed known-good snapshot (`deployment-images-resources/v1`) built from two fresh, healthy, identical observations at least five seconds apart, confirmed within five minutes. All confirmed baselines are retained. | `features/workloads/baseline_service.py` |
| Incident | The unit of operator work for one workload. Origin is either `operator` (with an actor) or `alertmanager` (with a configured source ID), enforced by a database check constraint. | `features/incidents/models.py` (`ORIGIN_CHECK`) |
| Alert episode | One Alertmanager firing episode keyed by `(source_id, fingerprint, startsAt)`. An accepted episode binds exactly one incident and one Run. Episodes are never pruned because they are the deduplication identity. | `features/incidents/intake_models.py` |
| Investigation Run | One evidence-collection request for an incident with an immutable question, an absolute UTC window (15/30/60-minute preset or an explicit 1–60 minute interval) and an origin. At most one non-terminal Run exists per incident (partial unique index `one_open_run_per_incident`). | `features/investigations/models.py` |
| Job / attempt | A durable background work item (`jobs`) and each leased execution of it (`job_attempts`). Default budget: three attempts, 30-second lease, 5-second heartbeat. | `shared/jobs.py`, `shared/config.py` |
| Checkpoint | A committed, fenced stage of a job, for example `collect_source:<source_key>`, so a takeover reuses committed sources instead of reading them again. | `shared/jobs.py` (`JobCheckpoint`) |
| Evidence | One immutable record per `(run_id, source_key, catalog_version)` holding redacted, bounded payload, coverage, time relation and the SHA-256 of the canonical stored JSON. | `features/investigations/models.py`, `storage.py` |
| Source / catalog | The `standard_v1` catalog has five Kubernetes slots, six Prometheus query slots and `development_fixture`. | `features/investigations/catalog.py` |
| Pack coverage | Per-diagnosis-family coverage derived from required and optional sources for `crashloop_startup`, `oom_restarts`, `traffic_latency_errors`, `pending_unschedulable` and `image_pull`. Status is `available`, `partial` or `unavailable`. | `features/investigations/catalog.py` |
| Evidence pin | A retention hold on evidence content. Kinds are `latest` (last useful Run of an unresolved incident), `resolution` (saved resolution) and `analysis` (temporary hold during an Analysis). Unpinned content expires 30 days after collection. | `features/investigations/storage.py`, `features/diagnosis/pins.py` |
| Analysis | One bounded diagnosis of a Run (`purpose` is `operational` or `evaluation`), with at most 3 model calls, 1 repair and a 15-minute deadline. **Opt-in**: it requires a qualified model profile. | `features/diagnosis/models.py`, `lifecycle.py` |
| Finding: `RCAAdvice/v1` | The model's raw structured output. It cites evidence and runbooks only by alias (`E001`, `K001`) and contains no scope, endpoint or action parameters. | `features/diagnosis/advice.py` |
| Finding: `RCAResult/v1` | The server-normalized, evidence-bound result, with aliases resolved to exact citations. It is marked `machine_validation=structural_v1` and `quality=not_established`. | `features/diagnosis/advice.py` |
| Knowledge / runbook guidance | Immutable runbook document versions and chunks, indexed in generations. A Run guidance selection is the first saved full-text retrieval for a Run. It is methodology, not telemetry, diagnosis or execution approval. See [knowledge.md](knowledge.md). | `features/knowledge/*` |
| Plan | An immutable recovery proposal (`scale_deployment`, `restore_deployment_template` or `set_memory_profile`) with a content digest, target epoch and 5-minute TTL. | `features/recovery/models.py`, `service.py` |
| Approval | An Operator decision on an exact plan version and digest, bound to a session-scoped review receipt (`plan_reviews`). | `features/recovery/service.py` |
| Execution | One approved operation sent through the isolated executor gateway (**Opt-in**), holding a per-workload target lock (`one_recovery_per_target`). | `features/recovery/models.py`, `gateway.py` |
| Verification | Fixed-window post-change checks against a qualified profile (180 s for scale, 300 s for restore or memory), stored apart from Runs. **Opt-in.** | `features/recovery/verification*.py` |
| Inverse plan | A separately approved rollback derived by swapping the acknowledged before and desired states, available only inside a recorded rollback window. **Opt-in.** | `features/recovery/rollback.py` |
| Recommendation report | A versioned, advisory KRR resource report for one workload, with immutable terminal export bytes. There is no apply route. | `features/recommendations/*` |
| Handoff / resolution snapshot | Markdown composed from stored records only. Resolving an incident freezes a `HandoffSnapshot/v3` envelope (snapshot plus Markdown) on the `resolve` activity row. | `features/incidents/handoff.py`, `lifecycle.py` |

## State machines

### Incident

Source: `features/incidents/lifecycle.py` (`transition`), `features/incidents/schemas.py`. **Default.**

```mermaid
stateDiagram-v2
    [*] --> open: create (Operator) or accepted alert episode
    open --> acknowledged: acknowledge
    open --> resolved: resolve
    acknowledged --> resolved: resolve
    resolved --> open: reopen
```

- Every transition requires an Operator and a reason, and appends an `incident_activity` row.
- Resolve fails with `409 execution_active` while an admitted execution blocks. In one transaction it retires unsent executions, cancels queued Runs (`incident_resolved`), invalidates proposed plans, pins referenced evidence and freezes the snapshot.
- Reopen re-pins the newest usable Run (`pin_latest_on_reopen`) and does not change saved snapshot bytes.
- A resolved Alertmanager notification sets only `alert_signal=resolved`. It never resolves, reopens or cancels anything ([intake-and-evidence.md](intake-and-evidence.md)).

### Investigation Run

Source: `features/investigations/states.py`, `schemas.py` (`RunState`, `OutcomeCode`), `collector.py`, `features/diagnosis/lifecycle.py`.

```mermaid
stateDiagram-v2
    [*] --> queued: admit (Job created, or deferred with queue_reason=capacity)
    queued --> collecting: worker claim
    queued --> cancelled: Operator cancel, resolve, scope retired, blocking execution
    collecting --> queued: non-final attempt failed (retry)
    collecting --> failed: attempts exhausted (collection_failed)
    collecting --> insufficient_evidence: analysis not configured (analysis_unavailable)
    collecting --> analyzing: Analysis admitted (opt-in)
    analyzing --> waiting_for_quota: provider 429
    waiting_for_quota --> analyzing: Operator resume
    analyzing --> completed: validated advice (analysis_completed)
    analyzing --> insufficient_evidence: abstention or context gap (analysis_insufficient)
    analyzing --> failed: typed failure (analysis_failed)
    analyzing --> cancelled: cancel with no call in flight
    waiting_for_quota --> cancelled: cancel with no call in flight
    waiting_for_quota --> failed: hold not resumed before deadline (deadline_expired)
```

- Non-terminal states are `queued`, `collecting`, `analyzing` and `waiting_for_quota`. Terminal states are `insufficient_evidence`, `completed`, `failed` and `cancelled`.
- Late collection callbacks never change a cancelled Run (`CollectionHandler.started/failed/publish` return early).
- A `collecting` Run, or one with a provider call `in_flight`, cannot be cancelled and returns `409 run_not_cancellable`.
- The `terminal()` helper in `features/diagnosis/lifecycle.py` maps any failed operational Analysis, including an expired quota hold swept by `expire_waits()` in `features/diagnosis/worker.py`, to Run `failed` / `analysis_failed`.

### Analysis

Source: `features/diagnosis/lifecycle.py` (`ACTIVE`, `terminal`, `cancel_unsent`), `features/diagnosis/worker.py` (`_wait`), `features/diagnosis/service.py` (resume). **Opt-in.**

```mermaid
stateDiagram-v2
    [*] --> pending: admitted at collection finalize
    pending --> analyzing: context committed, send admitted
    analyzing --> pending: retryable 5xx (due wait)
    analyzing --> waiting_for_quota: 429 (resume_required)
    waiting_for_quota --> pending: Operator resume after earliest retry
    analyzing --> completed: valid RCAResult
    analyzing --> insufficient_evidence: abstention
    pending --> insufficient_evidence: required context gap (no HTTP)
    analyzing --> failed: invalid output, deadline, outcome unknown, config changed
    pending --> failed: deadline expired, permit epoch changed (restore_quarantined)
    waiting_for_quota --> failed: deadline expired before resume
    pending --> cancelled: cancel or resolve
    waiting_for_quota --> cancelled: cancel or resolve
```

`ACTIVE = ("pending", "analyzing", "waiting_for_quota")`. A reservation that was admitted but never settled becomes `failed` with reason `provider_outcome_unknown` and is never replayed.

### Plan

Source: `features/recovery/api.py` (`state: Literal["proposed","approved","rejected","invalidated"]`), `service.py` (`invalidate`, `retire_unsent`, decision), `restore.py`. **Default** for the manual scale path; **Opt-in** for advice-derived v2 plans.

```mermaid
stateDiagram-v2
    [*] --> proposed: Operator proposes (TTL 5 min)
    proposed --> approved: approve (live preflight matches)
    proposed --> rejected: reject
    proposed --> invalidated: new Run, promotion, claim, resolve
    approved --> invalidated: queued execution retired before claim, or trusted restore cleanup
```

Expiry is not a stored state. A decision after `expires_at` returns `409 plan_refetch_required`, and a changed target returns `409 plan_changed`. The tracker's framework list (`awaiting_approval`, `stale`, `expired`) appears only in the simulation model (`demo/model.ts`, `PlanStatus`).

### Execution

Source: `features/recovery/classification.py` (`ACTIVE`, `TERMINAL`), `service.py` (`ExecutionHandler`), `verification.py` (`begin`, `finalize`), `reconciliation.py`. **Opt-in** (it needs the executor gateway).

```mermaid
stateDiagram-v2
    [*] --> queued: approval creates Execution and Job
    queued --> manual_intervention: retired or denied before any call
    queued --> executing: claim (forward)
    queued --> rolling_back: claim (inverse)
    executing --> no_op: already healthy, no gateway call
    executing --> verifying: typed ACK and qualified profile
    executing --> manual_intervention: ACK without qualified verification
    executing --> reconciling: outcome unknown, budget remains
    rolling_back --> verifying: typed ACK
    reconciling --> verifying: exact receipt found
    reconciling --> outcome_unknown: budget exhausted (lock kept)
    verifying --> succeeded: passed (forward)
    verifying --> rolled_back: passed (inverse)
    verifying --> failed: qualified condition failed
    verifying --> manual_intervention: inconclusive
```

- `classify()` maps each state to `active`, `terminal`, `terminal_unknown_locked`, `terminal_unknown_released` or `unrecognized`.
- `active` and `unrecognized` block new Runs, promotion, claims and resolution. Unknown states fail closed.
- Reconciliation allows at most 6 receipt reads within a 120-second deadline (`outcomes.py`).
- The tracker term `uncertain` corresponds to the implemented `outcome_unknown`.

### Verification

Source: `features/recovery/outcomes.py` (`Verification` literal), `verification.py`.

```mermaid
stateDiagram-v2
    [*] --> not_performed
    not_performed --> pending: ACK anchors fixed window
    pending --> passed
    pending --> failed
    pending --> inconclusive: missing, stale or insufficient coverage, retired
    not_performed --> inconclusive: acknowledged without qualified profile
```

`RecoveryOutcome/v1` reports three separate fields:

- attribution: `not_sent`, `acknowledged`, `denied` or `outcome_unknown`;
- verification: the state above;
- future authority: `target_locked`, `maintenance_proof_recorded_recheck_required` or `fresh_preflight_required`.

The first finalization time is immutable.

### Recommendation report

Source: `features/recommendations/worker.py`, `service.py` (`publish`), `schemas.py` (`ResultState`). The job is **Default**; numeric advice needs the opt-in KRR runner and qualification.

```mermaid
stateDiagram-v2
    [*] --> queued: Operator generate
    queued --> running: claim
    running --> queued: non-final attempt failed
    running --> available
    running --> insufficient_data
    running --> excluded
    running --> unavailable: tool unconfigured, failed, or attempts exhausted
```

Applicability (`current`, `stale`, `unknown`) is computed at read time and is not part of the export bytes. The tracker term `stale` is therefore a read projection, not a stored state.

### Why these are separate axes

Design decision D4 ([README.md](README.md#4-design-decisions), system tracker #3) requires incident, investigation, plan, execution and recommendation state to be independent. The code follows it:

- Each axis has its own table and its own transition owner, so one feature cannot overwrite another's state. Incidents are owned by `features/incidents`, Runs by `features/investigations`, Analyses by `features/diagnosis`, plans and executions by `features/recovery`, and reports by `features/recommendations`.
- Interactions go through narrow predicates instead of shared enums. Examples are `nonterminal_run()` (`investigations/states.py`) and `blocking_execution()` and `classify()` (`recovery/classification.py`).
- The separation keeps uncertainty visible. A resolved incident can still hold an `outcome_unknown` execution with its target lock. A `completed` Run grants no plan approval. Verification `inconclusive` is not success.

## End-to-end workflows

### (a) Alertmanager alert → incident → Run → collection (**Opt-in** intake)

```mermaid
sequenceDiagram
    participant AM as Alertmanager
    participant API as API (intake)
    participant K8s as Kubernetes reader
    participant DB as PostgreSQL
    participant W as Worker
    AM->>API: POST /api/intake/alertmanager (Bearer token)
    API->>API: authenticate before body read, max 1 MiB and 100 alerts
    API->>DB: lookup episode (source_id, fingerprint, startsAt)
    API->>K8s: resolve labels to Deployment UID (max 20 GETs, 10 s)
    API->>DB: admission lock, episode, scope, workload, then Incident + Run + Job
    Note over API,DB: Job queue full: Run saved as queued/capacity without Job
    API-->>AM: 200 counts, or 503 intake_retry
    W->>DB: promote up to 5 deferred Runs, then claim Job
    W->>W: read sources one by one, commit checkpoint per source
    W->>DB: finalize coverage, pins, then admit Analysis or end insufficient_evidence
```

Sources: `features/incidents/intake_api.py`, `intake_service.py`, `features/investigations/promotion.py`, `collector.py`, `entrypoints/worker.py`. Intake and collection details are in [intake-and-evidence.md](intake-and-evidence.md).

### (b) Manual investigation (**Default**)

```mermaid
sequenceDiagram
    participant O as Operator browser
    participant API
    participant DB as PostgreSQL
    participant W as Worker
    O->>API: POST /api/incidents (Idempotency-Key, CSRF) workload, title, question, window
    API->>DB: one transaction: Incident, Run (server-fixed UTC window), Job, admission record
    API-->>O: 201 incident_id, run_id
    O->>API: POST /api/incidents/{id}/runs (later reinvestigation)
    API->>DB: reject if non-terminal Run (409 run_active) or blocking execution
    W->>DB: claim, check eligibility, invalidate proposed plans
    W->>DB: per-source checkpoint commits (lease and permit fenced)
    O->>API: GET runs, evidence metadata, then /content on selection
```

Idempotency keys are scoped per actor. The same key with different input returns `409 idempotency_conflict` (`features/incidents/service.py`).

### (c) Collection → analysis → findings (**Opt-in** analysis)

```mermaid
sequenceDiagram
    participant W as Worker
    participant DB as PostgreSQL
    participant KN as Knowledge index (PostgreSQL)
    participant M as OpenAI-compatible endpoint
    W->>DB: finalize collection and admit Analysis + diagnosis_analysis_v1 Job
    W->>DB: acquire model slot (advisory lock 742070)
    W->>KN: pin exact Knowledge selection (or record runbook_not_selected)
    W->>DB: commit private context, safe summary, temporary analysis pins
    W->>DB: send admission: check lease, permit, deadline, budget, reserve call
    W->>M: one POST /chat/completions
    M-->>W: response
    W->>DB: validate RCAAdvice, resolve aliases, store RCAResult or next phase
    Note over W,DB: unsettled reservation is recorded as provider_outcome_unknown
```

Without a qualified profile, `admit()` sets the Run to `insufficient_evidence` / `analysis_unavailable` and sends no request (`features/diagnosis/lifecycle.py`). The context, prompt and validation steps are in [diagnosis-engine.md](diagnosis-engine.md).

### (d) Plan → Operator approval → executor → verification → resolution (**Opt-in** execution)

```mermaid
sequenceDiagram
    participant O as Operator
    participant API
    participant DB as PostgreSQL
    participant W as Worker
    participant G as Executor gateway
    participant K as Kubernetes
    O->>API: POST /api/incidents/{id}/plans (manual scale or analysis_advice)
    API->>DB: immutable plan (digest, target epoch, 5 min TTL)
    O->>API: GET /api/plans/{id} returns session-bound review_token
    O->>API: POST /api/plans/{id}/decision version, digest, review_token, approve
    API->>K: live preflight, compare with plan before state
    API->>DB: Execution (queued, holds_lock) + recovery_execution_v1 Job, consume review
    W->>DB: claim, recheck approval, incident, workload, expiry
    W->>DB: commit call admission (dispatch_started_at)
    W->>G: POST /dispatch (Bearer dispatch key)
    G->>K: conditional patch (UID, epoch, resourceVersion)
    G-->>W: typed receipt
    W->>DB: verifying + recovery_verification_v1 Job
    W->>DB: fixed-window slots, then succeeded, failed or manual_intervention
    O->>API: POST /api/incidents/{id}/lifecycle resolve
```

Sources: `features/recovery/service.py`, `gateway.py`, `verification.py`. Without a qualified profile, an acknowledged legacy scale ends `manual_intervention` / `inconclusive`. See [recovery-and-runtime.md](recovery-and-runtime.md).

### (e) Re-investigation and comparison (**Default**)

```mermaid
sequenceDiagram
    participant U as Operator or Viewer
    participant API
    participant DB as PostgreSQL
    U->>API: POST /api/incidents/{id}/runs reason, window (Operator only)
    API->>DB: new Run, earlier Runs and evidence unchanged
    U->>API: GET /runs/{left}/compare?right_incident_id&right_run_id
    API->>DB: read-only REPEATABLE READ snapshot of both sides
    API-->>U: Compare/v1 metadata, or semantic rows with CitationRef
    U->>API: GET /evidence/{id}/citation?locator_kind&locator_key
```

A same-name replacement Deployment returns `status=not_comparable`, and unrelated workloads return `422 unrelated_workloads` (`features/investigations/comparison_service.py`). Comparison never starts collection or creates pins.

### (f) Handoff, resolve and reopen with frozen snapshots (**Default**)

```mermaid
sequenceDiagram
    participant O as Operator
    participant V as Viewer
    participant API
    participant DB as PostgreSQL
    O->>API: GET /handoff/preview (current Markdown)
    O->>API: POST /lifecycle action=resolve, reason
    API->>DB: cancel queued Runs, invalidate plans, pin evidence (resolution)
    API->>DB: activity row with HandoffSnapshot/v3 snapshot + markdown
    V->>API: GET /handoff?resolution_id=... returns the same stored bytes
    O->>API: POST /lifecycle action=reopen
    API->>DB: state=open, re-pin latest useful Run, saved snapshot unchanged
```

Saved v1, v2 and unversioned snapshots keep their original renderer and bytes (`features/incidents/handoff.py`).

## Roles and permission matrix

Roles are `viewer` and `operator` (`users.role` check constraint, `features/access/models.py`). Route dependencies in `features/access/dependencies.py` decide access:

- `current_session` allows any signed-in role.
- `operator` requires the Operator role plus an exact Origin and CSRF match.
- `mutation_session` allows any role with Origin and CSRF.

| Capability | Viewer | Operator | Trusted host / maintenance |
|---|---|---|---|
| Read workloads, scope, observations, baselines, recovery context and availability | Yes | Yes | n/a |
| Read incidents, activity, handoff preview and export | Yes | Yes | n/a |
| Read Runs, evidence metadata and content, timeline, comparison, citations | Yes | Yes | n/a |
| Read analysis, model status and checks, Knowledge, Run guidance | Yes | Yes | n/a |
| Read plans (session-bound review receipt), executions, verification, rollback | Yes | Yes | n/a |
| Read and export recommendation reports, connection checks, alert receipts, operations | Yes | Yes | n/a |
| Create incident or Run, cancel Run, note, acknowledge, resolve, reopen | No (`403 permission_denied`) | Yes | n/a |
| Confirm baseline, create Run guidance, resume analysis, queue model probe | No | Yes | n/a |
| Propose plan or inverse plan, approve or reject plan | No | Yes | n/a |
| Generate recommendation report, run connection check | No | Yes | n/a |
| Log out own session | Yes | Yes | n/a |
| Provision accounts, change roles, revoke sessions | No | No | `cli account`, `account-role`, `revoke-sessions`, `revoke-all-sessions` |
| Purge expired evidence, build Knowledge index | No | No | `cli evidence-purge [--apply]`, `knowledge-index` |
| Issue or transition the dispatch permit | No | No | `dispatch_admin` (allowlisted OS UID) |
| Executor target enable or quarantine, restore cleanup | No | No | `recovery.maintenance` over Unix socket, `recovery_restore`, `diagnosis_recovery` |
| Alertmanager delivery | No | No | Machine Bearer token only, never a session |

No HTTP route issues dispatch permits, edits the Knowledge corpus, purges evidence or releases an executor target (`entrypoints/dispatch_admin.py`, `entrypoints/cli.py`, `features/recovery/gateway.py`). Both roles can read all incidents; there is no per-tenant ACL.

## Schema facts

CloudOps Copilot stores application state in one PostgreSQL 17 database (`compose.yaml`, image `postgres:17.12-bookworm`) through SQLAlchemy 2 ORM models. Each feature module owns its tables (`features/<feature>/models.py`). Shared job and heartbeat tables live in `shared/jobs.py` and `shared/database.py`.

| Fact | Value | Source |
|---|---|---|
| Migration tool | Alembic, applied by `cli bootstrap` in the `migrate` service before API and worker start | `entrypoints/cli.py`, `compose.yaml` |
| Migration count | 20 sequential revisions | `services/backend/migrations/versions/` |
| First revision | `0001_runtime` | `0001_runtime.py` |
| Head revision | `0020_operations_quota_wait_index` (down revision `0019_connection_checks`) | `0020_operations_quota_wait_index.py` |
| Table count | 44 application tables, each created by a migration and mapped by an ORM model | migrations, `__tablename__` in models |
| Startup guard | API, worker, observer and the maintenance and restore CLIs call `require_schema()` and refuse to run against an unmigrated schema | `shared/database.py`, `entrypoints/*.py` |
| Database triggers | None. Immutability is enforced by unique constraints, check constraints and service code | `migrations/versions/*.py` |
| Downgrade policy | Migrations 0006 to 0017 and 0019 refuse to downgrade when rows exist that the downgrade would discard | `migrations/versions/*.py` |

Conventions: primary keys are UUIDs (`uuid4`) unless noted, timestamps are `timestamptz`, and structured documents are `JSONB`.

## Tables by feature

### Access (E01): `features/access/models.py`

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id`, `username` (unique), `password_hash`, `role` | `role IN ('viewer','operator')`. Passwords are hashed with scrypt (`n=16384, r=8, p=1`) in `features/access/service.py`. |
| `sessions` | `token_hash` (PK), `user_id`, `csrf_token`, `expires_at` | The cookie token is stored only as a SHA-256 hash. Each session has its own CSRF token. |

### Workloads, scope, baselines, observations (E02): `features/workloads/models.py`, `observation_models.py`

| Table | Key columns | Notes |
|---|---|---|
| `workloads` | `id`, `cluster`, `namespace`, `name`, `uid`, `active`, `source`, `retirement_reason`, `observation_epoch` | Unique `(cluster, namespace, name, uid)`. `source` defaults to `development_fixture`. |
| `workload_scope_state` | `id=1`, `latest_sequence`, `applied_sequence`, `mode`, `cluster_key`, `fingerprint`, `config_digest` | Singleton (`CHECK id = 1`). Pins the cluster identity for versioned scope. |
| `workload_scope_targets` | `cluster`, `namespace`, `name`, `configured`, `workload_id`, `state`, `reason` | One row per configured name. Unique `(cluster, namespace, name)`. |
| `baseline_candidates` | `workload_id`, `digest`, `snapshot` | Preview captured before confirmation. |
| `baselines` | `workload_id`, `candidate_id` (unique), `digest`, `snapshot`, `confirmed_by`, `confirmed_at` | Immutable confirmed record. All are retained. |
| `workload_observation_state` | `workload_id` (PK), `next_due_at`, `lease_token`, `lease_until`, outcome and binding fields | Observer scheduling and lease state, separate from product jobs. |
| `workload_observations` | `workload_id`, `epoch`, `observed_at`, `payload`, `comparison` | Kept for 7 days and at most 1,024 rows per workload (`observation_settings.py`, `cleanup()` in `observation_service.py`). |
| `workload_observation_attempts` | `workload_id`, `sequence`, `started_at`, `outcome`, `reason` | Same retention bound as observations. |

### Incidents and alert intake (E03): `features/incidents/models.py`, `intake_models.py`

| Table | Key columns | Notes |
|---|---|---|
| `incidents` | `workload_id`, `title`, `description`, `state`, `created_by`, `origin_kind`, `origin_source_id`, `first_seen_at`, `last_seen_at`, `severity`, `severity_provenance`, `alert_signal` | Check `incident_origin`: an operator origin has an actor and no source, and an alertmanager origin has a source and no actor. |
| `admissions` | `actor_id`, `key`, `request_hash`, `incident_id`, `run_id`, `signature_version` | Idempotency record. Unique `(actor_id, key)`. |
| `incident_activity` | `incident_id`, `kind`, `text`, `actor_id`, `created_at`, `snapshot` | Notes and transitions. A `resolve` row stores the frozen `HandoffSnapshot` in `snapshot`. |
| `alert_episodes` | `source_id`, `fingerprint`, `starts_at_key`, `outcome`, `workload_uid`, `incident_id`, `run_id`, `signal` | Unique `alert_episode_key`. Check `episode_binding`: only `accepted` episodes link an incident and a Run. Never pruned. |
| `alert_intake_receipts` | `delivery_id`, `received_at`, `source_id`, `alert_status`, `outcome`, `reason`, plain ID links | No foreign keys, so pruning stays independent. The newest 5,000 are kept. |

### Investigations and evidence (E04): `features/investigations/models.py`

| Table | Key columns | Notes |
|---|---|---|
| `investigation_runs` | `incident_id`, `state`, `reason`, `requested_by`, `origin_kind`, `question`, `question_source`, `window_start`, `window_end`, `window_source`, `queue_reason`, `outcome_code`, `pack_coverage`, `provider_call` | Checks `run_origin`, `run_window` (start before end), `run_queue_reason` and `run_provider_call`. Partial unique index `one_open_run_per_incident`. Partial indexes `ix_runs_deferred` and `ix_runs_quota_wait`. |
| `evidence` | `run_id`, `workload_uid`, `source_key`, `source_kind`, `catalog_version`, `schema_version`, `payload_kind`, `observed_at`, `collected_at`, `requested_window`, `time_relation`, `coverage`, `query_metadata`, `sha256`, `redaction_policy_version`, `expires_at`, `payload` (deferred load) | Unique `(run_id, source_key, catalog_version)`. |
| `evidence_pins` | `evidence_id`, `kind`, `owner_id` (composite PK) | Kinds: `latest`, `resolution`, `analysis`. |

### Shared jobs and heartbeats: `shared/jobs.py`, `shared/database.py`

| Table | Key columns | Notes |
|---|---|---|
| `jobs` | `kind`, `subject_id`, `state`, `attempts`, `max_attempts` (default 3), `lease_token`, `lease_until`, `due_at`, `error` | Unique `(kind, subject_id)`. `subject_id` is a polymorphic UUID with no foreign key; it points to a Run, Analysis, model check, Execution or report depending on `kind`. |
| `job_attempts` | `job_id`, `number`, `lease_token` (unique), `state`, `started_at`, `finished_at`, `permit_authority`, `permit_generation` | One row per claim. States: `running`, `expired`, `succeeded`, `failed`. |
| `job_checkpoints` | `job_id` + `stage` (PK), `sequence`, `attempt_number`, `lease_token`, `permit_authority`, `permit_generation`, `committed_at`, `carry` | `stage` must match `^[a-z_]+(:[a-z0-9_.]+)?$`. `carry` holds the cross-source budget between checkpoints. |
| `worker_heartbeats` | `name` (PK), `observed_at` | Written every worker cycle and lease renewal (`entrypoints/worker.py`). |

### Knowledge (E05): `features/knowledge/models.py`

| Table | Key columns | Notes |
|---|---|---|
| `knowledge_document_versions` | `document_key`, `version`, `title`, `guide_kind`, `tags`, `applicability`, `source_path`, `provenance`, `content` (bytes), `content_sha256`, `metadata_sha256` | Unique `(document_key, version)`. |
| `knowledge_chunks` | `document_version_id`, `chunker_version`, `ordinal`, `heading_path`, `heading_locator`, `start_byte`, `end_byte`, `content`, `content_sha256` | Unique chunk identity. Checks on ordinal and byte offsets. |
| `knowledge_generations` | `fingerprint` (unique), `source_digest`, chunker, index, search and ranking versions, `config_digest`, counts | One indexed corpus snapshot. |
| `knowledge_generation_documents` | `generation_id`, `document_version_id`, `search_vector` (tsvector, GIN) | Generation membership with full-text vector. |
| `knowledge_generation_chunks` | `generation_id`, `chunk_id`, `document_version_id`, `search_vector` (tsvector, GIN) | Composite foreign keys keep each chunk inside its document. |
| `knowledge_index_attempts` | `fence`, `phase`, `outcome`, `source_digest`, `generation_fingerprint`, `reason` | One row per CLI index run. |
| `knowledge_index_state` | `id=1`, `active_generation_id`, `current_attempt_id`, `last_success_attempt_id`, `fence` | Singleton control row. This is the only mutable Knowledge pointer. |
| `knowledge_selections` | `run_id`, `generation_id`, `consumer`, `request_identity`, `actor_id`, `payload` | Unique `(run_id, consumer, request_identity)`. |
| `knowledge_selection_chunks` | `selection_id`, `ordinal` (0–9), `generation_id`, `chunk_id` | Exact chunk references of a selection. |

### Diagnosis (E06): `features/diagnosis/models.py`

| Table | Key columns | Notes |
|---|---|---|
| `diagnosis_analyses` | `run_id`, `purpose`, `state`, `phase`, `reason`, `identity`, `dispatch_epoch`, `calls`, `repairs`, `wait_mode`, `earliest_retry`, `deadline` | Unique `(run_id, purpose)`. Check `calls` 0..3 and `repairs` 0..1. |
| `diagnosis_contexts` | `analysis_id` (PK), `digest`, `snapshot`, `summary` | `snapshot` is the private working copy. It is cleared at terminal states, while `digest` and `summary` remain (`discard_working_context`). |
| `diagnosis_calls` | `analysis_id`, `number`, `lease_token` (unique), `phase`, `request_digest`, `admitted_at`, `settled_at`, `receipt` | The send reservation is committed before HTTP. |
| `diagnosis_results` | `analysis_id` (PK), `payload` | Immutable `RCAResult/v1` (or abstention). |
| `diagnosis_checks` | `actor_id`, `idempotency_key` (unique), `identity`, `state`, `deadline`, `receipt` | Fixed harmless model probes. |
| `diagnosis_resumes` | `idempotency_key` (PK), `analysis_id`, `actor_id` | Replay record for Operator resume. |

### Recovery (E07): `features/recovery/models.py`

| Table | Key columns | Notes |
|---|---|---|
| `action_plans` | `incident_id`, `workload_id`, `version`, `template`, `origin`, `source_analysis_id`, `forward_execution_id`, `content`, `digest`, `target_epoch`, `state`, `rationale`, `expires_at`, `decided_by` | Immutable `content` and `digest`. Only `state` and decision fields change. |
| `plan_reviews` | `plan_id`, `token_hash` (unique), `session_binding`, `expires_at`, `consumed` | Session-bound review receipt (binding is the hash of the session CSRF token). |
| `recovery_executions` | `plan_id` (unique), `workload_id`, `state`, `holds_lock`, `maintenance_released`, `result`, `dispatch_request`, `dispatch_started_at`, `reconcile_deadline`, `reconcile_attempts` | Partial unique index `one_recovery_per_target` on `workload_id WHERE holds_lock`. |
| `recovery_verifications` | `execution_id` (PK), `profile`, `profile_digest`, `baseline`, `acknowledged_at`, `deadline`, `next_slot` (0..11), `samples`, `result`, `finalized_at` | Check `verification_window`: `deadline` is null or after `acknowledged_at`. |
| `recovery_rollback_windows` | `forward_execution_id` (PK), `eligible_from`, `deadline`, `policy_digest`, `inverse_execution_id` (unique) | Check `deadline > eligible_from`. |

### Recommendations (E08) and connections (E09)

| Table | Key columns | Notes |
|---|---|---|
| `recommendation_reports` | `workload_id`, `state`, `requested_hours`, `tool_version`, `schema_version`, `input_identity`, `profile`, `result_v2`, `export_text`, `export_sha256`, `created_by`, `finished_at` | Keyset index `(created_at, id)`. Partial index for qualified v2 history (`features/recommendations/models.py`). |
| `connection_checks` | `component`, `status`, `reason`, `source`, `created_by`, `idempotency_key` (unique), `attempted_at`, `deadline_at`, `binding_key`, `config_id`, `target`, `metrics` | Bounded explicit source-check receipts (`features/connections/models.py`). See [interfaces.md](interfaces.md#connection-checks). |

## Relationships

The diagrams show the main foreign keys; columns are listed in the tables above. `job_attempts` and `job_checkpoints` reference `jobs`, while `jobs.subject_id` has no foreign key.

### Core incident, investigation and evidence

```mermaid
erDiagram
    users ||--o{ sessions : owns
    workloads ||--o{ incidents : "targets"
    users |o--o{ incidents : "created_by"
    incidents ||--o{ investigation_runs : "has"
    incidents ||--o{ incident_activity : "logs"
    incidents ||--o{ admissions : "idempotency"
    investigation_runs ||--o{ evidence : "collects"
    evidence ||--o{ evidence_pins : "retained by"
    alert_episodes |o--o| incidents : "accepted binds"
    alert_episodes |o--o| investigation_runs : "accepted binds"
    workloads |o--o{ alert_episodes : "accepted binds"
```

### Workload scope, baselines and observations

```mermaid
erDiagram
    workloads ||--o| workload_scope_targets : "resolved as"
    workloads ||--o{ baseline_candidates : "previews"
    baseline_candidates ||--o| baselines : "confirmed as"
    users ||--o{ baselines : "confirmed_by"
    workloads ||--o| workload_observation_state : "schedules"
    workloads ||--o{ workload_observations : "observed"
    workloads ||--o{ workload_observation_attempts : "attempted"
```

### Diagnosis and Knowledge

```mermaid
erDiagram
    investigation_runs ||--o{ diagnosis_analyses : "analyzed by"
    diagnosis_analyses ||--o| diagnosis_contexts : "context"
    diagnosis_analyses ||--o{ diagnosis_calls : "calls"
    diagnosis_analyses ||--o| diagnosis_results : "result"
    diagnosis_analyses ||--o{ diagnosis_resumes : "resumed"
    investigation_runs ||--o{ knowledge_selections : "guidance"
    knowledge_generations ||--o{ knowledge_selections : "searched"
    knowledge_selections ||--o{ knowledge_selection_chunks : "cites"
    knowledge_generation_chunks ||--o{ knowledge_selection_chunks : "selected"
    knowledge_document_versions ||--o{ knowledge_chunks : "split into"
    knowledge_generations ||--o{ knowledge_generation_documents : "members"
    knowledge_generations ||--o{ knowledge_generation_chunks : "members"
    knowledge_chunks ||--o{ knowledge_generation_chunks : "indexed"
    knowledge_index_state |o--o| knowledge_generations : "active"
```

### Recovery

```mermaid
erDiagram
    incidents ||--o{ action_plans : "proposes"
    workloads ||--o{ action_plans : "targets"
    diagnosis_analyses |o--o{ action_plans : "source_analysis"
    action_plans ||--o{ plan_reviews : "review receipts"
    action_plans ||--o| recovery_executions : "approved into"
    recovery_executions ||--o| recovery_verifications : "verified by"
    recovery_executions ||--o| recovery_rollback_windows : "forward"
    recovery_rollback_windows |o--o| recovery_executions : "inverse_execution"
    recovery_executions |o--o{ action_plans : "forward_execution (inverse plans)"
```

## Job, attempt and lease mechanics

Source: `shared/jobs.py`, `entrypoints/worker.py`, `entrypoints/dispatch.py`, `shared/config.py`. The runtime design behind these rules is in [recovery-and-runtime.md](recovery-and-runtime.md).

| Job kind | Subject | Permit class |
|---|---|---|
| `development_collection_v1` | `investigation_runs.id` | `collection` |
| `diagnosis_analysis_v1` | `diagnosis_analyses.id` | `analysis` |
| `diagnosis_probe_v1` | `diagnosis_checks.id` (`max_attempts=1`) | `analysis` |
| `recommendation_report_v1` | `recommendation_reports.id` | `recommendation` |
| `recovery_execution_v1` | `recovery_executions.id` | `recovery_execution` |
| `recovery_reconciliation_v1` | `recovery_executions.id` (`max_attempts=6`) | `collection` |
| `recovery_verification_v1` | `recovery_executions.id` (`max_attempts` 9 for a 180 s window, 13 for 300 s) | `collection` |

- **Claim.** `claim_next()` selects the oldest eligible job (`ORDER BY created_at, id ... FOR UPDATE SKIP LOCKED`) whose state is `queued`, or `running` with an expired lease, and whose `due_at` is unset or has passed. It then asks the feature handler `eligible()`. A job the feature retires becomes `cancelled` without an attempt.
- **Lease.** Each claim issues a new `lease_token`, sets `lease_until = now + 30 s` and inserts a `job_attempts` row that records the permit authority and generation. A heartbeat thread renews the lease every 5 seconds.
- **Fencing.** Checkpoints, finish and call-start admission require the current lease token, an unexpired lease and the same permit generation. An older token cannot publish.
- **States.** Job states are `queued`, `running`, `held` (waiting for an explicit Operator resume, with no `due_at`), `completed`, `failed` and `cancelled`.
- **Lock order.** Host permit lock, then one short PostgreSQL transaction, never the reverse. No transaction or host lock spans a network call.

## Immutability, versioning and retention rules

| Record | Rule | Source |
|---|---|---|
| Evidence | Immutable per `(run_id, source_key, catalog_version)`. Identical republication keeps IDs, and conflicting content is rejected. SHA-256 covers the canonical post-redaction JSON. Purge clears only `payload`; metadata and digest remain, and reads return `410 evidence_expired`. | `features/investigations/storage.py` |
| Evidence retention | `expires_at = collected_at + 30 days`. `latest`, `resolution` and `analysis` pins hold content independently. Purge is the trusted `cli evidence-purge [--apply]` command. | `storage.py`, `retention.py`, `entrypoints/cli.py` |
| Run request | Question, window and origin are fixed at admission. Legacy rows keep `not_captured` instead of an invented window. | `features/investigations/models.py` |
| Baselines | Confirmed rows are never updated or deleted. Legacy `v0` rows keep their original JSON and digest. | `features/workloads/baseline_service.py` |
| Runbook versions | The same `(document_key, version)` with different bytes or metadata is rejected against all retained history. Removing a document changes only generation membership. There is no purge command. | [knowledge.md](knowledge.md) |
| Knowledge selection | The first successful selection for a Run is kept, including a saved no-match, even after reindexing. | [knowledge.md](knowledge.md) |
| Analysis | `diagnosis_results` is immutable. The private context snapshot is discarded at terminal states while the digest and summary remain. | `features/diagnosis/lifecycle.py` |
| Plans | `content` and `digest` are immutable. A changed target needs a new plan. | `features/recovery/service.py` |
| Verification | The first finalization time and result are immutable (`finalize()` returns early when already finalized). | `features/recovery/verification.py` |
| Resolution snapshot | `HandoffSnapshot/v3` and its Markdown are frozen on the `resolve` activity row. Reopen, later notes and later Runs do not regenerate it. Older v1, v2 and unversioned saves keep their bytes. | `features/incidents/lifecycle.py`, `handoff.py` |
| Recommendation report | `export_text` and `export_sha256` are written once in the fenced terminal transaction. `publish()` refuses a report that already has export text. Read-time applicability is excluded from the bytes. | `features/recommendations/service.py` |
| Report history | Keyset pagination over `(created_at, id)`. Replaced workload identities stay separate. | `features/recommendations/models.py` |

## State stored outside PostgreSQL

| Store | Location | Contents | Writer | Source |
|---|---|---|---|---|
| Dispatch permit | `JOB_DISPATCH_ROOT` (`job_dispatch` volume at `/run/cloudops-job-permit`) | `permit.json` (`DispatchPermit/v1`: authority ID, generation, mode, allowed classes, validity), `permit.lock`, append-only `audit.jsonl` | `dispatch_admin` only. API and worker mount it read-only. | `shared/dispatch_permit.py` |
| Executor journal | `EXECUTOR_ROOT/authority.sqlite` (`executor_authority` volume) | SQLite tables `control`, `targets` (uid, epoch, enabled, proof), `attempts`, `audit`, `exclusions`, `inverse_links` | Executor gateway process. **Opt-in** (`compose.integration.yaml`). | `features/recovery/gateway.py` |
| Executor identity pin | `EXECUTOR_AUTHORITY_PIN` (`executor_identity` volume), required to be outside the journal directory | `ExecutorAuthority/v1`: deployment ID plus the device and inode identity of the journal and its `admission.lock` | `executor-init` (`recovery.authority`) | `features/recovery/authority.py` |
| Gateway maintenance socket | `EXECUTOR_ROOT/maintenance.sock` | Unix socket authenticated by peer credentials (`SO_PEERCRED`). Not a store, but part of the authority boundary. | Gateway | `gateway.py` |
| Runbook sources | `runbooks/*.md`, `runbooks/catalog.json` in the repository | Reviewed corpus. It is read only by the trusted `knowledge-index` CLI. The searchable index itself is in PostgreSQL (`tsvector` columns). | Source control | [knowledge.md](knowledge.md) |
| Trusted configuration | Files named by `WORKLOADS_FILE`, `KUBE_READ_CONFIG`, `PROMETHEUS_READ_CONFIG`, `DIAGNOSIS_*_FILE`, `RECOVERY_*_FILE`, `ALERT_INTAKE_CONFIG` | Scope, read credentials, model and egress policy, recovery policy, intake token digest | Deployment operator | [interfaces.md](interfaces.md#external-integrations) |
| Simulation state | Browser localStorage (`cloudops-experience-v1`) | **Simulation-only** | Browser | `apps/web/src/App.tsx` |
