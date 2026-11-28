# Recovery and runtime

This document describes how CloudOps Copilot runs background work, plans and approves one recovery change, sends one guarded Kubernetes write, verifies the result, and survives a database restore. It also covers advisory resource reports and the security model. Workload scope, observation and baselines are specified in [intake-and-evidence.md](intake-and-evidence.md); diagnosis is in [diagnosis-engine.md](diagnosis-engine.md); entities and tables are in [domain-and-data.md](domain-and-data.md); HTTP routes, processes and connection checks are in [interfaces.md](interfaces.md). Operator procedures are in [operations.md](../operations.md).

Code paths are relative to `services/backend/src/cloudops/` unless they start with `scripts/`, `services/`, `config/` or a Compose file name.

| Availability label | Meaning |
| --- | --- |
| Default | Runs in the base `compose.yaml` stack (`db`, `migrate`, `api`, `worker`, `web`) without extra profiles or overlays. |
| Opt-in | Needs an explicit Compose profile, overlay file or trusted configuration file (for example `RECOVERY_POLICY_FILE`). |
| Lab-only | Exists only for the owned local K3s lab or a probe script; not product behaviour. |

## Runtime trust zones

### Processes and credentials

| Process | Entrypoint | Availability | Credentials it holds |
| --- | --- | --- | --- |
| API | `entrypoints/api.py` | Default | Database URL; read-only permit mount; scoped Kubernetes/Prometheus reader files when configured. No executor dispatch key. |
| Worker | `entrypoints/worker.py` | Default | Database URL; read-only permit mount; reader files; executor dispatch key and KRR request key (integration overlay only). |
| Observer | `entrypoints/observer.py` | Opt-in (`--profile observation`) | Database URL (own pool of 2); Kubernetes reader only. No jobs, no writer, no dispatch key. |
| Executor gateway | `features/recovery/gateway.py` `main()` | Opt-in (`compose.integration.yaml`, lab overlays) | The only Kubernetes writer credential; SQLite authority journal; external identity pin; dispatch key; database URL. Refuses to start unless `os.getuid() == 0`. |
| KRR runner | `services/krr/runner.py` | Opt-in (integration overlay, lab profile `lab-krr`) | Kubernetes reader and Prometheus read configuration; KRR request key. Read-only root filesystem, `cap_drop: [ALL]`, 32 MiB tmpfs. |
| `dispatch-admin` | `entrypoints/dispatch_admin.py` | Opt-in (profile `dispatch-admin`) | Writable permit volume. No database URL. |
| `executor-init` | `features/recovery/authority.py` | Opt-in (profile `maintenance`) | Writable executor authority and identity volumes. |
| `restore-admin` | `entrypoints/recovery_restore.py` | Opt-in (`compose.restore-admin.yaml`, profile `restore-admin`, release installations) | Database URL; read-only permit and executor authority mounts. |

### Component diagram

```mermaid
flowchart LR
  Browser["Browser (Viewer / Operator)"] -->|"cookie + Origin + CSRF"| API
  subgraph App["Application trust zone (reader credentials)"]
    API["api"]
    Worker["worker"]
    Observer["observer (opt-in)"]
  end
  DB[("PostgreSQL")]
  Permit[["job_dispatch volume: permit.json, permit.lock, audit.jsonl"]]
  Admin["dispatch-admin (host root)"]
  subgraph Exec["Executor trust zone (writer credential)"]
    GW["executor gateway :8081"]
    Journal[("authority.sqlite + admission.lock")]
    Pin[["identity pin (separate volume)"]]
    Sock["maintenance.sock (SO_PEERCRED uid 0)"]
  end
  KRR["KRR runner (opt-in)"]
  K8s["Kubernetes API"]
  Prom["Prometheus"]
  API --> DB
  Worker --> DB
  Observer --> DB
  API -. "read-only mount" .-> Permit
  Worker -. "read-only mount" .-> Permit
  Admin -->|"writes"| Permit
  API -->|"GET /targets/uid"| GW
  Worker -->|"POST /dispatch, GET /operations (bearer key)"| GW
  Worker -->|"bearer key"| KRR
  GW --> Journal
  GW --> Pin
  GW -->|"conditional JSON Patch"| K8s
  GW -->|"validate approved plan"| DB
  Sock --> GW
  API -->|"GET only"| K8s
  Worker -->|"GET only"| K8s
  Observer -->|"GET only"| K8s
  KRR -->|"GET only"| K8s
  Worker --> Prom
  KRR --> Prom
```

### Trust boundaries

1. **Reader versus writer.** API, worker, observer and KRR receive reader files only (`KUBE_READ_CONFIG`, `PROMETHEUS_READ_CONFIG`). The `Kubernetes` class in `features/workloads/kubernetes.py` sends `PATCH` only when a caller passes a patch, and only the gateway does that. In the lab (`config/lab/workload.yaml`), RBAC lets the writer `patch` only the named `checkout` Deployment in `demo`; its other grants are reads (the reader role and cluster Node/Pod reads for capacity). Neither the reader nor the writer account can read Secrets.
2. **Dispatch authority outside PostgreSQL.** Whether any job class may run is decided by `permit.json` on a host volume, never by a database row (`shared/dispatch_permit.py`).
3. **Executor isolation.** The gateway keeps its own SQLite journal, admission lock and an identity pin stored outside the journal directory (`authority.identity_path`, `authority.read_identity`). Maintenance happens only over a Unix socket whose peer UID must be 0 (`Gateway.maintain`). No application container mounts that socket or a Docker socket.
4. **Separate keys.** Only the worker mounts the gateway dispatch key and the KRR request key. The gateway compares the bearer value with `hmac.compare_digest` (`create_gateway_app`).

## Durable job engine

Sources: `shared/jobs.py`, `shared/dispatch_permit.py`, `entrypoints/worker.py`, `entrypoints/dispatch.py`. Status: Default.

### Jobs, attempts and checkpoints

- `Job` (unique per `(kind, subject_id)`): `state` in `queued | running | held | completed | failed | cancelled`, `attempts`, `max_attempts` (default 3), `lease_token`, `lease_until`, `due_at`.
- `JobAttempt`: one row per claim, with its own `lease_token`, final state (`running`, `succeeded`, `failed`, `expired`) and the permit `authority_id`/`generation` that admitted it. These permit columns are evidence only; they never grant permission.
- `JobCheckpoint`: committed stages, primary key `(job_id, stage)`, with a monotonically increasing `sequence` and a JSON `carry` of at most 16 KiB. A new attempt reuses committed stages (`committed_stages`).
- `entrypoints/dispatch.py` `PERMIT_CLASSES` maps the seven worker kinds to four permit classes: `analysis`, `collection` (collection, recovery reconciliation, recovery verification), `recommendation` and `recovery_execution`. The worker refuses to start if its handler set differs from this map. A kind outside the map is never claimed.

### Dispatch permit gate

`DispatchGate.admitted()` takes a **shared** `flock` on `permit.lock`, reads `permit.json` (at most 16 KiB, closed Pydantic schema) and yields an `Admission`. `_evaluate` denies with a reason when the file is missing (`permit_missing`), unreadable (`permit_invalid`), older than the highest generation this process has seen or past `valid_until` (`permit_stale`), in recovery mode with no classes (`recovery_mode`), or not listing the job's class (`class_denied`).

`dispatch-admin` writes a new permit under an **exclusive** lock with fsync and atomic replace. `enter-recovery`, `resume` and `exit-recovery` each increment `generation`; `renew` does not. `Admission.permits(kind, authority, generation)` is true only when the class is allowed **and** the attempt's recorded authority and generation equal the current permit's, so raising the generation retires every attempt admitted under the old one.

### Claim, lease, heartbeat and fencing

```text
claim_next(handlers, gate):                       # shared/jobs.py
  with gate.admitted() as adm, one DB transaction:
    kinds = handlers ∩ adm.kinds;  if empty: return None   # denied kinds consume no attempt
    loop:
      job = SELECT ... WHERE kind IN kinds AND (due_at IS NULL OR due_at <= now)
              AND (state='queued' OR (state='running' AND lease_until <= now))
            ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1
      if none: return None
      if job.state == 'running': mark its JobAttempt 'expired'      # takeover of a dead worker
      if job.attempts >= job.max_attempts: job.state='failed'; handler.failed(terminal=True); return None
      if handler.eligible(job.subject) is False: job.state='cancelled'; continue
      break
    job.attempts += 1; job.state='running'; job.lease_token = uuid4()
    job.lease_until = now + 30 s                                    # Settings.lease_seconds
    insert JobAttempt(number, lease_token, permit authority/generation)
    handler.started(job.subject)
    return Claim(...)
```

- **SKIP LOCKED** lets several workers claim different jobs without waiting on each other. Cancel and resolve paths use `retire_queued`, which also skips a locked job, so they never wait for a claimer.
- **Heartbeat.** `run_once` starts a `keep_lease` thread that every 5 s (`Settings.heartbeat_seconds`) upserts the `collector` row in `WorkerHeartbeat` and calls `renew(claim)`. If renewal fails, it sets `lease_lost`.
- **Fence.** `owned()` requires `state='running'`, the same `lease_token` and `lease_until > now()` on the database clock. `_fenced()` adds `Admission.permits(...)`. Every write that matters goes through `_fenced` under `gate.admitted()`: `checkpoint`, `finish`, `defer_owned` (through its caller), and the reconciliation and verification runners.
- **Call-start admission.** `start_call(claim, gate)` is a short fenced transaction run immediately before each external call (source read, KRR request, executor dispatch). The worker wraps it as `_require_dispatch`, which raises `Interrupted` on failure. Neither the host lock nor any database lock is held across the network call.
- **Lock order.** Host shared permit lock first, then one short PostgreSQL transaction; never the reverse.

```text
finish(claim, handler, result | error):
  with gate.admitted(), DB transaction:
    if not _fenced: return False                 # obsolete result is dropped
    if error: job → 'failed' if attempts >= max else 'queued'; handler.failed(...)
    else:     handler.publish(result); optional final checkpoint; job → 'completed'
    clear lease
defer_owned(db, claim, due_at):                  # same transaction as the feature outcome
  attempt → 'succeeded'; job → 'queued' with due_at (or 'held' if due_at is None); clear lease
```

Periodic work (reconciliation polls, verification slots) waits with `defer_owned` instead of holding a lease. Each poll is a new attempt, so `max_attempts` bounds the total number of polls.

### Deferred runs and capacity

The queue limit is 100 active (`queued` or `running`) jobs (`Settings.queue_limit`, `features/investigations/promotion.jobs_full`). Manual work is rejected with `409 queue_full` when the queue is full. Automatic Alertmanager admission (`features/incidents/service.py`) instead creates a Run with `queue_reason='capacity'` and no Job, until `DEFERRED_RUN_LIMIT` (default 100, range 1..1000) deferred Runs exist; then it returns `503 capacity_exhausted`. On every worker cycle, `promote_deferred(limit=5)` promotes the oldest deferred Runs, each in its own short transaction under `gate.admitted()`. It stops while `collection` is denied or the queue is full, invalidates proposed recovery plans for that incident and inserts the collection Job.

### Crash semantics

| Failure | Effect |
| --- | --- |
| Worker dies mid-attempt | The lease expires after at most 30 s; the next `claim_next` marks the attempt `expired` and starts a new attempt if budget remains. Committed checkpoints are reused. |
| Worker loses its lease but keeps running | `lease_lost` stops it at the next `start_call`; any later `checkpoint`/`finish` returns `False` and writes nothing. |
| Permit generation changes | All existing attempts fail `_fenced`. Work already past `start_call` may complete its network call but cannot publish. A fenced attempt still counts toward `max_attempts`. |
| Budget exhausted | `handler.failed(..., terminal=True)` records the feature-level failure. |

**No exactly-once external call.** The engine gives at-most-once *publication* per attempt, not exactly-once side effects. A call admitted by `start_call` may be repeated by the next attempt after a crash. Read-only calls (collection, KRR) accept this. The one non-idempotent call, the executor dispatch, is protected separately by the persisted `Execution.dispatch_started_at` marker and by the gateway's per-operation journal (see [Approval and execution safety](#approval-and-execution-safety)).

## Workload scope and baselines

Recovery acts only on a workload whose identity is a live Deployment UID. The full rules are in [intake-and-evidence.md](intake-and-evidence.md); the parts recovery depends on are:

- **UID binding.** `features/workloads/reconcile.sync` resolves configured names to Deployment UIDs and publishes them under a cluster fingerprint pin `SHA256(normalized_server + "\n" + SHA256(CA_DER))`. A new UID retires the old workload identity and inherits no baseline. Every publication advances the workload's `observation_epoch`. Live reads re-check the UID: `Kubernetes.deployment` raises `target_changed` when `metadata.uid` differs.
- **Confirmed baseline.** `features/workloads/baseline_service.py` stores an immutable `Baseline` only after two fresh, complete, healthy observations 5 s to 5 min apart with the same identity, epoch, generation and envelope digest, and no restarts in between. The first observation is taken by a Viewer or Operator; only an Operator confirms. The envelope `deployment-images-resources/v1` holds the identity, per-container image, CPU/memory request/limit strings and configuration reference identities. It excludes Secrets, environment values and command lines. Confirming a baseline never patches Kubernetes.

## Recovery planning

Sources: `features/recovery/plans.py`, `service.py`, `policy.py`, `capacity.py`, `fields.py`, `features/workloads/kubernetes.py`.

### Templates

| Template | Desired state | Extra eligibility |
| --- | --- | --- |
| `restore_deployment_template` | Containers copied from a confirmed v1 baseline | Baseline digest and second observation present; same identity; same container set and identical configuration references; non-empty supported diff; all restored images in `qualified_images`. |
| `set_memory_profile` | Named profile's memory request/limit on its listed containers | Profile for this UID; current memory request in `(0, profile.request]` and current limit `< profile.limit` (a real increase). |
| `scale_deployment` | Absolute replicas | Replicas differ from current; bound 1..3 (`ScaleSelector`); capacity for the added Pods. |

`plans.desired_fields` builds all three. Advice-origin plans (`AdvicePlanRequest`, `origin: analysis_advice`) name the exact `run_id` and `analysis_id`, the template, a rationale and exactly one selector: `baseline_id`, `profile_id` or `replicas`. They additionally pass `plans.advice_source`: the Run and operational Analysis must be the incident's latest completed ones, the result must be `supported` and name this template, and every cited evidence entry must still resolve to the same SHA-256 and entry digest. Plan generation never calls a model. The model never chooses parameters; the profile, baseline or replica count comes from trusted policy or the Operator.

Operator manual scale (`service.propose`) has two forms:

- Without a qualified verification profile it builds the **legacy v1 content** (Default when an executor exists). The outcome is acknowledgement-only, with no automatic verification and no inverse.
- With a policy and a matching profile, `plans.manual_content` builds `RecoveryPlan/v2` content (Opt-in). Optional v2 extraction that cannot represent a valid manual-scale target falls back to the legacy path.

Advice-origin plans are always v2 and can be approved only with an active qualified verification profile.

### Eligibility checks

All builders run these checks inside the proposal transaction:

1. `service._available_locally`: the workload is `live_kubernetes`; no execution for it holds a lock or is classified `active`/`unrecognized` (`classification.classify`); no execution was created in the last 30 s (cooldown).
2. `service.available` calls gateway `GET /targets/{uid}`: the target must be `enabled` and not in `recovery_mode`. Its `epoch` is copied into the plan.
3. `Kubernetes.deployment` (UID match) and `Kubernetes.controllers`: any `autoscaling/v2` HPA, or `autoscaling.k8s.io/v1` VPA if that API exists, whose target name equals the Deployment raises `controller_conflict`.
4. `fields.selected`: unsupported configuration references make the plan manual-only.
5. Capacity. `Kubernetes.capacity_budget(deployment, additional_pods)` returns `capacity_unproven` unless all of the following hold:
   - requests use only `cpu`/`memory` (no extended resources);
   - **exactly one** node is schedulable (not `unschedulable`, no taints); the code refuses to aggregate across nodes;
   - the Pod template sets none of `affinity`, `nodeSelector`, `topologySpreadConstraints`, `volumes`, `tolerations`, `nodeName`, `runtimeClassName`, `schedulingGates`, `hostNetwork`, uses the default scheduler and has no `hostPort`;
   - the node is `Ready` with no Memory/Disk/PID pressure;
   - existing non-terminal Pods on the node plus `additional_pods × template requests` fit `allocatable` CPU, memory and Pod count. `pod_requests` sums init containers conservatively and adds Pod overhead.

   Legacy scale and the initial scale proposal check only the replica increase. For v2 plans, `capacity.candidate_capacity` (run again at read, decision and gateway admission) builds the candidate template and reserves the full desired replica count for scale, or `replicas + surge` Pods for restore and memory (surge from `maxSurge`, 0 for `Recreate`) while keeping all existing allocations, because old Pods may still be terminating.
6. `policy.safe_resources` bounds requests and limits by `max_cpu`/`max_memory`.

Any failure returns `{"state": "manual_only", reason}` instead of an error, so the UI shows a typed reason and next step instead of a plan.

### Plan content, digest and lifecycle

The plan `content` holds workload identity, template, selector, policy id/version/digest, `before`, `desired`, `diff`, configuration references, target epoch, observed `resourceVersion` and `expires_at` (now + 300 s, `plan_ttl_seconds`). A qualified plan also holds `execution_capability = "conditional_dispatch_v2"`, the verification profile and its digest, and an optional inverse contract (`plans.qualify`). `ActionPlan.digest = SHA256(canonical JSON(content))` (`investigations/locators.digest`). Content never changes after insert; any change needs a new plan. A preview saved while unqualified never gains authority when configuration later changes; prepare a new plan.

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> approved: decide(approve) with matching version, digest, receipt
  proposed --> rejected: decide(reject)
  proposed --> invalidated: new plan, new Run or collection claim, deferred promotion, resolve, restore cleanup
  approved --> invalidated: retire_unsent before claim, or restore cleanup
```

Expiry is not a stored state: `expires_at <= now()` makes `read`, `decide`, the job claim and the gateway refuse the plan. Staleness is also derived. `service.read` recomputes live validity on every read (profile still current, target active, same epoch, `preflight(...) == content.before`) and reports `valid=false` with a reason; the row stays `proposed` until it is decided, expires or is invalidated. `service.invalidate(db, incident_id)` is called by every proposal, by a new Run (`investigations/service.py`), by a collection claim (`collector.CollectionHandler.eligible`), by `promotion.promote_deferred`, by incident resolve (`incidents/lifecycle.py`) and by `rollback.propose`.

## Approval and execution safety

### Review receipt and digest-bound decision

`service.read` issues a review token, stores only its hash in `PlanReview`, binds it to `SHA256(session.csrf_token)` and expires it at `min(plan.expires_at, now + 60 s)`. Reauthentication therefore invalidates old receipts. `service.decide` runs in two transactions so that no lock spans Kubernetes I/O:

```text
decide(plan_id, body{version, digest, review_token, decision}):
  T1 (no row locks): lock_principal(operator); _decision_rows(locked=False)
       → version and digest equal (compare_digest), plan proposed and unexpired, incident not resolved,
         receipt unconsumed/unexpired/bound to this session, no active Run (approve),
         require_plan + require_inverse for v2, workload active, _available_locally, queue not full
  live: authority = gateway target(uid); if approve: deployment, controllers, live = preflight(...)
  T2 (row locks, admission lock): repeat all checks with FOR UPDATE; identity tuple, plan tuple and
       authority.epoch unchanged; live == content.before
       if approve:                                    # transactional outbox
         Execution(state='queued', holds_lock=True); dispatch_request = frozen RecoveryDispatch/v2 (or v1 dict)
         Job('recovery_execution_v1', subject = execution.id)
       review.consumed = True; plan.state = approved | rejected
```

The approval, the frozen dispatch request and the job commit together: there is no approved plan without its job and no job without its approval. No mutation is replayed automatically, and the UI discards a pending confirmation when authority or the displayed plan changes.

### Worker execution

`service.execute(execution_id, before_call)` with `ExecutionHandler`:

1. `ExecutionHandler.eligible` (inside the claim) refuses and records `denied`/`not_sent` if the plan is no longer approved, the incident is resolved, the workload is inactive, the plan expired, or an inverse lost its authority. A job whose dispatch already started is always eligible, so it can only read receipts.
2. If `dispatch_started_at` is already set, the attempt may only read the gateway receipt, bounded by `admit_receipt_read` (deadline and `RECONCILE_ATTEMPTS = 6`). The mutation is **never** resent.
3. For v2, `verification.prepare` captures the 60 s pre-change window (see [Qualified verification](#qualified-verification)) and may end with `no_op` or `denied` before any write.
4. A second locked transaction rechecks `require_plan`, `require_inverse`, `state in {executing, rolling_back}`, `holds_lock`, plan approved and unexpired, `dispatch_request` unchanged and workload active. It then sets `dispatch_started_at = now` and `reconcile_deadline = now + 120 s`. This durable marker is committed **before** the call.
5. `before_call()` (`start_call`), then `POST /dispatch`. Any transport error becomes `outcome_unknown`.

### Gateway admission and the conditional patch

```text
Gateway.dispatch(body):                       # under flock(admission.lock) and the pinned journal
  prior = attempts[body.execution_id]
  if prior: return prior.result if prior.digest == SHA256(body) else 409 dispatch_conflict
  target = targets[uid]; require enabled, not recovery_mode, target.epoch == body.epoch
                                             # else 409 target_quarantined (not journaled)
  require body.expires_at > now              # else plan_expired
  current = kube.deployment (UID check); kube.controllers
  v2:     validate_intent(body, workload, current, journal); candidate_capacity; patch = conditional_patch
  legacy: kube.capacity; require resourceVersion and snapshot(current) == body.before; build 3-op patch
  re-check expiry
  on any check failure: journal attempt 'denied' with its code and reason; return receipt
  targets[uid].enabled = 0; journal attempt 'dispatching'; COMMIT (WAL, synchronous=FULL)
  try PATCH (application/json-patch+json)
     2xx                 → 'acknowledged', target re-enabled, receipt carries new resourceVersion
     404/409/422         → 'denied' (atomic precondition failed, nothing applied), target re-enabled
     anything else       → 'outcome_unknown', target stays disabled (quarantine)
```

`dispatch_validation.validate_intent` (v2 only) independently verifies, from the trusted policy file, the application database and the live object:

- the exact policy id/version/digest;
- `approved_plan`: the plan is approved with a decider, the original workload is active and live, the incident is unresolved, the TTL is not longer than policy, the execution is the active claimed one holding the lock, the plan digest recomputes, and template, epoch, expiry, before, desired, selector and policy all equal the request;
- the live selected fields and `resourceVersion` equal `before`;
- `field_scope`: scale changes only replicas 1..3; restore and memory never change replicas; memory never changes image or CPU; identical desired and before is `no_op`;
- resource bounds;
- the per-template check: `restore_baseline` (exact baseline digest and references), the named memory profile values, or `inverse_values` (see [Separately approved inverse](#separately-approved-inverse)).

The legacy v1 path has none of these database checks. It relies on epoch, expiry, UID/resourceVersion and `snapshot()` equality, replaces only `/spec/replicas`, and keeps its original wire and receipt format.

`dispatch.conditional_patch` is built by the gateway, never by the caller:

```json
[
  {"op": "test", "path": "/metadata/uid", "value": "<original UID>"},
  {"op": "test", "path": "/metadata/resourceVersion", "value": "<captured resourceVersion>"},
  {"op": "replace", "path": "/spec/template/spec/containers/0/resources/limits/memory", "value": "<profile limit>"}
]
```

The two `test` operations make the API server reject the whole patch if the object was replaced or modified since the approved observation. Only changed fields get a `replace`. Kubernetes RBAC cannot restrict JSON Patch paths, so this closed builder is the field boundary. An exact retry of the same execution id returns the journaled receipt instead of writing again; different content under an old execution id gets `dispatch_conflict`.

### Outcome classes

`RecoveryOutcome/v1` (`outcomes.project`) keeps three dimensions apart: `attribution` (`not_sent`, `acknowledged`, `denied`, `outcome_unknown`), `verification` (`not_performed`, `pending`, `passed`, `failed`, `inconclusive`) and `future_authority`. A Kubernetes acknowledgement alone never establishes application recovery. The execution state summarises them:

| State | When | Target lock |
| --- | --- | --- |
| `succeeded` / `rolled_back` | v2 acknowledged and qualified verification passed (an inverse gives `rolled_back`) | released |
| `no_op` | The pre-change check found the target already healthy; no gateway call | released |
| `failed` | v2 acknowledged; complete qualified observations failed a condition | released |
| `manual_intervention` | Denied, not sent, legacy v1 acknowledgement, or inconclusive verification | released |
| `outcome_unknown` ("uncertain") | Write admitted but no exact receipt within the reconciliation budget | **held** until root maintenance |

`classification.classify` fails closed: any contradictory combination is `unrecognized` and blocks new plans for the target. An unknown execution may remain visible in a resolved incident and keeps its lock until trusted proof. Queued or executing recovery blocks incident resolution and reinvestigation.

### Reconciliation

When the receipt is unknown and the 120 s deadline has not passed, `ExecutionHandler.publish` sets `reconciling` and adds `recovery_reconciliation_v1` with `max_attempts = 6`. `reconciliation.reconcile` increments `reconcile_attempts`, calls `start_call`, reads `GET /operations/{id}` and the live Deployment, and records whether the desired fields match. Only an exact gateway receipt changes attribution. Matching fields alone never do, because another writer could have produced them, and they cannot start qualified verification. Otherwise it defers 10 s (`RECONCILE_INTERVAL_SECONDS`) with `defer_owned`. On exhaustion, `exhausted()` keeps `outcome_unknown` with the lock held. `GET /operations/{id}` returns `404 operation_not_found` when no receipt exists; absence of a receipt does not prove that no write happened.

### Quarantine and root maintenance

A target is quarantined (gateway `enabled = 0`):

- at gateway start: recovery mode is set, every target gets a new epoch and is disabled, and interrupted `dispatching` attempts become `outcome_unknown`;
- while an admitted write awaits acknowledgement, and after an unknown result;
- after `enter_recovery` and after any other non-exit maintenance operation (each assigns a new epoch first);
- after any unexpected maintenance error (`maintenance_unavailable`, all targets disabled).

Only root maintenance over `maintenance.sock` lifts it. The Unix server reads the peer UID/PID with `SO_PEERCRED` and accepts no caller-supplied actor. The recorded actor is the isolated deployment root with UID, PID and deployment id, not a named individual. Non-root peers get a durable `maintenance_actor_denied` receipt. Operations:

| Operation | Effect |
| --- | --- |
| `status`, `target_status` | Read target state; `status` also lists the last 25 audit rows and up to 100 unknown attributions with their safety exclusion. |
| `enter_recovery` | Must name every configured target. Disables all of them with new epochs and sets recovery mode. No proof needed. |
| `enable_target` | New epoch, readiness proof, application-database cleanup, then `enabled = 1`. |
| `release_uncertain_target` | Same as `enable_target`, but the target stays disabled. Releases application locks and records exclusions for the proven attempts. |
| `exit_recovery_mode` | Must name every configured target, all still in recovery mode and all already enabled. Runs the proof again and clears recovery mode. |

Every mutating request needs a non-empty reason, 1..20 evidence references (each at most 512 characters) and exact, unique, configured targets. The `request_id` is idempotent by digest: a replay with the same content returns the original result with `replayed: true`; changed content under the same id records a separate denial. Evidence strings are audit references, not the safety proof. Every request, including denials, is written to the gateway audit table.

### Readiness proof and late-write exclusion

`Gateway.prove(uid)` runs for each target of `enable_target`, `release_uncertain_target` and `exit_recovery_mode`, under the admission lock. The only supported provider is `resource_version_fence_v1` (`EXECUTOR_PROOF_PROVIDER`); any other value makes these operations fail with `maintenance_proof_required`.

```text
prove(uid):
  current = kube.deployment (UID check); kube.controllers         # controller conflict refuses
  require healthy(current)          # else 409 maintenance_state_changed "Target is not fully ready"
  unresolved = attempts for uid in ('dispatching','outcome_unknown') without an exclusion
  each must parse as a supported request with uid and captured resourceVersion
                                    # else 409 maintenance_proof_required
  PATCH [test uid, test current resourceVersion, add annotation writer-fence = new nonce]
  re-read; wait up to 5 s for healthy
  require nonce present, healthy, and new resourceVersion ≠ every unresolved captured resourceVersion
  return proof {nonce, resourceVersion, observed_at, excluded_attempts, snapshot}
```

`healthy()` (`features/workloads/kubernetes.py`) requires desired replicas > 0, `observedGeneration` at least the current `generation`, and `readyReplicas`, `availableReplicas`, `updatedReplicas` and `replicas` all equal to desired. The proof therefore refuses a target that is not fully ready: an operator must repair it manually before product writes can be enabled.

After all proofs pass, one application-database transaction updates every execution of the target that holds a lock: `holds_lock = false`, `maintenance_released = true`; an acknowledged one becomes `manual_intervention`, the rest stay `outcome_unknown`. Unfinished verification is retired as `inconclusive`. The gateway then records `exclusions(attempt_id, request_id)` and the proof. If the application commit fails, gateway admission stays closed. Known acknowledgement or unknown attribution and the first verification finalization time are preserved.

Why the fence excludes a late write: every functional patch tests its captured `resourceVersion`. The fence patch is conditional on the current version and changes it. Kubernetes applies the two in some order. If a delayed functional patch lands first, the fence's `test` fails and maintenance is denied. If the fence lands first, the delayed patch's `test` fails. Either way, no old patch can apply after a successful fence. Elapsed time or an expired worker lease is never accepted as proof, and resourceVersions are compared for equality only.

### Writer enablement in the recovery lab

Lab-only (`writer` commands belong to the E10 S3 recovery lab). The readiness proof means the writer can be enabled only while the target is healthy. In the S3 lab's earlier R3 and R4 runs, the lab enabled the writer after the fault was observed, so memory and restore faults, which leave the target not ready, could never reach an action. PR #174 added `scripts/manage-local-lab.py writer enable --at-baseline`, which opens the writer at the trial's healthy baseline, before the fault, as a deployment would have product writes enabled before an incident. The executor, approval and recovery code, including `prove()`, are unchanged.

| Step | Guard |
| --- | --- |
| `writer enable --at-baseline` | The trial is a `recovery` trial in state `ready`, has no recorded `writer_baseline`, has no `fault.json`, and no unexpired eligible action exists. The trial's exact offered load must be running. If the permit is in recovery, `recovery_execution` is resumed. It runs `enable_target` and `exit_recovery_mode` (so `prove()` checks the healthy target) and records the target UID, epoch and time as `writer_baseline` in the trial. |
| Recovery fault injection | Normally requires every target closed (disabled and in recovery mode). For a recovery fault of a trial with `writer_baseline`, it accepts that one target open only if it is enabled, out of recovery mode and its epoch is unchanged. It still refuses an active or unresolved execution, an unknown write without a safety exclusion, and any unexpired eligible action. |
| Dispatch | Unchanged: the gateway still checks enablement, epoch, expiry and plan intent against the live target. |

Without `--at-baseline`, `writer enable` still requires a trial in state `observed`. `writer quarantine` enters dispatch recovery, runs `enter_recovery` and resumes `collection` and `recommendation`.

## Qualified verification

Sources: `features/recovery/verification_policy.py`, `verification.py`, `verification_evaluator.py`, `verification_sources.py`, `rollback.py`. Status: Opt-in.

Without a deployment-qualified profile, manual scale keeps its acknowledgement-only outcome and advice previews stay unavailable for approval. The worker never asks a model to approve parameters, verify a change or select an inverse.

### Trusted configuration

Keep these files outside the source tree and mount them read-only into the API and worker:

| Variable | Content |
| --- | --- |
| `RECOVERY_POLICY_FILE` | `RecoveryPolicy/v1`: resource, image and UID policy, `qualified_images`, `verification_policy`, optional inverse settings. |
| `RECOVERY_VERIFICATION_FILE` | JSON array of `RecoveryVerificationProfile/v1`, at most 64 KiB. The OpenAPI schema defines the closed fields and bounds. |
| `KUBE_READ_CONFIG`, `PROMETHEUS_READ_CONFIG` | Fixed-destination TLS read configurations. Never give these processes the gateway's writer or maintenance socket. |

Each profile names one original workload UID and template, exact desired regular-container images and resources, allowed absolute replicas, immutable runtime `sha256:` `image_ids`, the qualified sample/source version, a qualification reference, thresholds (`minimum_coverage ≥ 0.9`, `minimum_rps`, `minimum_load_ratio ≥ 0.9`, `maximum_error_ratio`, `maximum_p95_seconds`) and a source digest. Its `id` must match `RecoveryPolicy.verification_policy`.

The source digest (`source_digest()`) binds the Kubernetes reader server and CA and the Prometheus endpoint, producer, TLS CA, label binding and step; it excludes bearer tokens. A credential renewal can preserve the binding, while an endpoint, CA or profile change requires a newly qualified profile and a new plan. `configured_profiles` keeps only profiles whose digest equals the current binding, and `load_for` requires exactly one match. `require_plan` is re-run at read, decision, claim, dispatch and every verification slot. Missing, malformed, duplicate-applicable, stale-source or mismatched profiles cannot enable a v2 approval or produce `passed`. `GET /api/recovery-policy` reports the current qualified profiles without contacting either provider.

No default profile ships: there is no default traffic floor, memory pair or image. Qualifying the exact source and metric semantics and the workload scenario is a deployment-operator responsibility.

### Recovery query identities

Recovery has eight required query identities, separate from the six-query diagnosis catalog:

| Query | Required signal |
| --- | --- |
| `request_rate` | Actual served request rate for the original UID/namespace |
| `error_ratio` | Request-derived error ratio |
| `p95_latency` | Request-derived latency histogram percentile |
| `requests` | Monotonic completed-request counter for each `pod_uid` |
| `sample_time` | Actual scrape timestamp of each corresponding counter |
| `resets` | Counter-reset count for each corresponding Pod |
| `offered_rate` | Independently observed attempted/ingress request rate, including attempts while the application is unavailable |
| `offered_sample_time` | Actual scrape timestamp of that offered-request counter |

Queries must bind `{{namespace}}` and `{{workload_uid}}`. The shared Prometheus transport keeps HTTPS validation, no proxy or redirect, a 4 s request bound, a 2 MiB response cap and a 25-series cap. Recovery keeps `pod_uid` for counter continuity; diagnosis payloads are unchanged. A query must not hide stale or replaced Pod series or fabricate zero traffic, and the offered-load source must stay independent of application availability.

### Verification algorithm

```text
prepare (before dispatch):
  reserve Verification row first; capture 60 s pre-change window (rollout, events, metrics)
  require offered traffic and complete rollout evidence           → else denied
  forward and already healthy with passing application metrics    → no_op (no gateway call)
  forward and healthy without a failed application symptom        → denied (symptom not established)
  an interrupted baseline reservation is never re-read against a new window → prepare a new plan
begin (on exact acknowledged receipt):
  ack must lie within [dispatch_started_at, now + 1 s]; deadline = ack + 180 s (scale) | 300 s (restore, memory)
  state = verifying; Job recovery_verification_v1(due_at = ack, max_attempts = window/30 + 3)
verify (each 30 s slot):
  slot = max(next_slot, floor((now - ack)/30)); persist next_slot = slot + 1 BEFORE reading
  read rollout/state/events/metrics; store sample once per slot; defer to next slot
  last slot: evaluate(); finalize()
```

`recovery_verification_v1` runs under the read-only `collection` permit class. The 180 s and 300 s windows, 60 s settling and 30 s slots are profile candidates that need measured qualification, not general service-level objectives. The ACK anchor, deadline, next slot, sample identity and maximum job attempts are persisted, so a killed worker can leave a missing slot but cannot resend the operation, repeat a slot, extend the window or inflate coverage. A late known acknowledgement keeps its original clock. Observations, bounded errors and read budgets are stored in `recovery_verifications`, apart from Runs, evidence and saved handoffs. Operators and Viewers read them at `GET /api/executions/{execution_id}/verification`; a legacy execution returns `verification_not_found`.

### Scoring rules

`evaluate` scores samples after the 60 s settling period: 5 for scale, 9 for restore and memory. Coverage must meet the profile minimum (at least 90%, integer rounding), and all identity, freshness and continuity checks still apply. Missing data is never filled with zeros.

| Result | Conditions |
| --- | --- |
| `inconclusive` → `manual_intervention` | Missing, late or wrong-identity samples; counter resets; Pod replacement after settling; missing or 403 metrics; stale, inadequate or falling offered traffic; coverage below minimum; deadline overrun, slot budget exhaustion, policy change or target change. |
| `failed` | Complete qualified observations with new restarts, a new OOM after acknowledgement, a new Warning event after settling, an unhealthy scored rollout, or an application threshold failure (minimum RPS, comparable load, error ratio, p95). |
| `passed` → `succeeded` | No inconclusive reason and no failure. |

Inconclusive wins over failed, which wins over passed. Further rules:

- The evaluator checks the original UID and desired fields, complete UID-owned Pod/ReplicaSet rollout, immutable runtime images, restart/OOM and event deltas, and served-request counter continuity.
- Event deltas keep the whole window. The `after_settling/v1` condition scores new Warning occurrences after the settling boundary, while expected startup probe warnings stay visible in the transition evidence. The adapter recognises singleton Events and series counts/clocks per the [Kubernetes Event API](https://kubernetes.io/docs/reference/kubernetes-api/core/event-v1/); an unrecognised missing counter stays incomplete.
- OOM checks inspect current and previous termination states, including owned failed Pods excluded from rollout counts. Historical terminations do not become new failures; an unknown or future termination clock is inconclusive.
- Pod/container restart counters keep their highest observed value through settling; a decrease or a missing compatible counter cannot be forgotten after later healthy samples.
- `passed` is post-change evidence, not causal proof. For memory it means observed mitigation, never a repaired leak.

The first durable finalization time is immutable (`finalize()` returns early when already finalized) and is what the inverse window uses.

### Separately approved inverse

Inverse proposals are opt-in for newly minted forward plans.

**Policy.** Set `inverse_policy = captured-old-state/v1` and explicitly `inverse_window_seconds: 600`, and qualify a verification profile for the exact captured old state. An omitted or null window keeps inverses disabled and is omitted from the canonical policy digest, preserving the pre-inverse fingerprint; a configured window is part of the digest.

**Safe old state.** `rollback.contract` stores the inverse safety contract and old-state verification digest in the forward plan before approval. `safe_old_state` requires positive requests and limits with request ≤ limit inside policy bounds, replicas 1..3, an exact original-UID/container entry in `inverse_qualified_states` for restore and memory, and restored old images present in `qualified_images`. A safe captured memory decrease uses the recorded values without selecting another memory profile; an image/resource restore uses the captured values without selecting another baseline. Unsafe old values stay manual-only even if they were deployed before.

**Window.** `rollback.arm`, called from `finalize`, creates a `RollbackWindow` only at the first durable finalization of a forward v2 execution that has an exact acknowledged receipt whose time equals the verification anchor, an unchanged contract, and finalization after the verification deadline. The window opens at `eligible_from = finalized_at` and closes at `deadline = verification.deadline + 600 s`, so a late finalization shortens the window and never renews it. Early retirement, an unknown acknowledgement, missing original qualification or a changed safety/source contract cannot arm a window. No read, restart, note, maintenance cleanup or later configuration can backfill one. An inconclusive forward result alone grants nothing.

**Proposal and approval.**

- `GET /api/executions/{id}/rollback` (Operator or Viewer) shows the window, current proposal availability, reason and the linked inverse execution.
- `POST /api/executions/{id}/inverse-plans` accepts only an Operator rationale. `rollback.propose` derives before and desired by exactly swapping the acknowledged request's selected states, keeps the original UID, template and configuration references, and limits the new 300 s plan TTL to the window deadline. Caller-supplied values are rejected.
- The inverse is a new plan (new id and digest, origin `inverse_rollback`, immutable `forward_execution_id`) that uses the normal session-bound review and approve/reject endpoints. Forward approval, review token or TTL cannot authorise it.
- After a rejection, another proposal is allowed within the same window. Once an inverse is approved, its operation identity stays reserved: a failed or unknown inverse is inspected or handed off, not retried with another inverse.

**Checks.** Review, decision, claim and dispatch re-check the window, policy, UID/epoch, exact fields, controllers and full candidate/surge capacity. In the gateway, `inverse_values` requires the forward attempt to be `acknowledged` in the journal, exactly swapped values, current inverse qualification, approved linkage and the fixed window, and allows one inverse per forward (`inverse_links`). The gateway does this without observer credentials. Retiring a named forward memory selector alone does not change the captured contract; a change to its resource/image bounds, qualification, policy version or observation profile does.

**Execution.** An inverse reserves a fresh comparable-traffic baseline and uses the same post-check protocol. It may start from a healthy forward result: the forward symptom/no-op rule does not suppress an explicit inverse. A qualified pass ends the child execution as `rolled_back`; failed or incomplete observations give `failed` or `manual_intervention`/`inconclusive`. An unknown acknowledgement keeps the shared reconciliation budget and quarantine, with no blind resend. The forward execution, its verification and saved export bytes stay unchanged.

### Retention and migrations

- `0015_recovery_verification` adds the bounded verification record without rewriting legacy plan, result or report bytes. Downgrade refuses to remove retained verification evidence.
- `0016_recovery_inverse` adds nullable plan linkage and the rollback-window record. It does not synthesise availability for legacy or already finalized plans and refuses downgrade while inverse authority or linkage is retained.
- Restore cleanup retires verification and inverse work through the execution and job fences and finalizes unfinished verification as inconclusive. Preserved timestamps never grant a new window after a restore.

### Owned local recovery sample

Lab-only.

- `config/lab/Dockerfile.recovery` reuses the request counter/histogram implementation. Its healthy image touches a bounded 160 MiB resident working set before readiness; the `bad-image` variant rejects startup. Two serving slots and a bounded queue create capacity-derived errors at fixed offered load.
- `recovery_load.py` runs 1–900 s at 1–30 RPS with at most 16 clients, counts actual attempts on `/metrics` port 8090 and reports response, transport and client-skip counts. It targets only the owned checkout Service on NodePort 30080.
- `config/lab/recovery-reset.json` resets only the disposable single-container `demo/checkout` sample. Stop the previous load, verify the owned cluster, container and Deployment owner label against the lab receipt, then render its four placeholders (original UID, fresh resourceVersion, qualified healthy image, new trial UUID) and apply it with `kubectl --kubeconfig <owned-lab-kubeconfig> -n demo patch deployment checkout --type=json --patch-file <rendered-owned-reset.json>`. Never use an implicit host context. The patch tests UID, resourceVersion and container name, restores the qualified image, resources and one replica, and starts a new Pod/counter cohort. Keep the rendered patch and before/after Pod identities as evidence. A reset after an action cannot be counted as that action's recovery.
- Before fault and load, check nested Pod cgroups, the K3s root limit, node allocatable and reserves, pressure conditions, existing and terminating allocations, and candidate/surge demand. A Docker limit or a Deployment ready counter alone is not enough. Do not change a fault flag or lower traffic during a positive trial and credit the approved action.

Evidence: the [R4 qualification record](../evidence/e07-r4-verification.json) holds the sample, profile and source fingerprints, a measured scale positive and missing-load control, retained failed diagnostics and the stopped-lab receipt; it qualifies only its recorded local scale scenario. The [R5 inverse record](../evidence/e07-r5-inverse.json) covers a separately approved scale inverse, independent load phases, natural plan and window expiry, unsafe-resource controls, a real worker restart and unchanged history. Memory and image selector independence for inverses rests on controlled-source API/gateway cases. Local scale qualification does not qualify restore or memory profiles, arbitrary image tags, production SLOs or leak repair.

## Restore invariants

Sources: `features/recovery/restore.py`, `entrypoints/recovery_restore.py`. Status: Opt-in procedure; the commands are in [operations.md](../operations.md).

Three authorities live outside PostgreSQL and are never part of a database backup: the host dispatch permit, the executor journal and the executor identity pin. A backup is one `pg_dump` snapshot. Its **cutoff** lies between two recorded `now(), pg_current_xact_id()` reads taken before and after the dump. Everything committed after the cutoff is lost.

```mermaid
sequenceDiagram
  participant Root as Host root
  participant DA as Host permit (dispatch-admin)
  participant GW as Executor
  participant DB as PostgreSQL
  participant RA as restore-admin
  Root->>DA: enter-recovery (generation + 1, every class denied)
  Root->>GW: maintenance enter_recovery (every configured UID, new epochs)
  Root->>DB: stop api/worker/observer, pg_restore, migrate
  Root->>RA: recovery_restore
  RA->>DA: read permit under shared lock, require recovery mode with no class
  RA->>GW: target_status requires every target enabled=false and recovery_mode=true
  RA->>DB: retire() deletes sessions and reviews, fails recovery jobs, retires executions, invalidates plans
  Root->>GW: enable_target per UID (fence proof), then exit_recovery_mode (all UIDs)
  Root->>DA: resume or exit-recovery to the saved state
```

| Invariant | Mechanism |
| --- | --- |
| A restored approval cannot replay. | `restore.retire` deletes every `LoginSession` and `PlanReview`, fails queued/held/running `recovery_execution_v1`, reconciliation and verification jobs, and invalidates proposed plans and the approved plans of retired executions. Independently, the restored `dispatch_request` carries an epoch that `enter_recovery` retired, so the gateway returns `target_quarantined` even after re-enablement. A reused execution id with different content gets `dispatch_conflict`. The permit generation change fences any restored attempt. |
| Absence of evidence is not evidence of no write. | Each active restored execution becomes `outcome_unknown` with the lock held, unless its result was already acknowledged (then `manual_intervention` without lock). `dispatch_started_at` and `reconcile_deadline` are set to now when unset, so the row cannot be dispatched as fresh work. |
| All targets are quarantined, including targets with no restored rows. | `enter_recovery` and `exit_recovery_mode` reject a target list that differs from the full allowlist; `closed_gateway_targets` refuses cleanup unless every configured target reports `enabled=false` and `recovery_mode=true`. |
| Authority cannot be recreated silently. | A missing or replaced journal or pin makes `read_identity` fail: the gateway refuses to start or returns `503 authority_unavailable`. `executor-init` is a separate trusted step and grants no enablement. |
| New writes need fresh human intent. | Cleanup neither enables the gateway nor supplies exclusion proof. After root enablement, a write still needs a new plan, a new session-bound review and a new approval. |

Other root maintenance must stay idle during the stopped-application procedure. The procedure does not detect an unannounced database rollback performed outside it.

## Resource recommendations

Sources: `features/recommendations/*`, `services/krr/runner.py`. Admission and stored reports are Default; live KRR invocation is Opt-in (runner and `RECOMMENDATION_SOURCE_POLICY` configured). Reports are advisory: there is no apply route and no shortcut to a recovery plan, and no model is involved.

### Report contract and API

The versioned report records the admitted workload identity and a fixed profile. Job phase, stored result and current applicability are independent. Typed CPU/memory values distinguish a quantity, a deliberate unset and unavailable advice; CPU is stored in cores, memory in bytes. A report can give usable CPU alongside excluded memory, with separate evidence, coverage and reasons per resource. Available advice needs matching source, tool and window provenance from the producer; an old runner receipt only shows that the tool ran and supplies no number.

| Route | Behaviour |
| --- | --- |
| `POST /api/recommendation-reports` | Operator only. `workload_id`, `requested_hours` 6..24 (default 6). At most one queued/running report per workload and the shared queue limit, checked atomically. Creates `recommendation_report_v1` (permit class `recommendation`). Endpoints, queries and flags are not user inputs. |
| `GET /api/recommendation-reports` | `items`, `next_cursor` and the feature's sanitised operating observation. `limit=1..100`, optional `workload_id`; pass the cursor with the same filter. Keyset order: descending `created_at` at full precision, then UUID. Replaced workload identities stay separate. |
| `GET /api/recommendation-reports/{id}` | The exact report, with bounded attempts, dispatch-pause reason and applicability. A missing id never falls back to the latest report. |
| `GET /api/recommendation-reports/{id}/export` | Stored JSON bytes. Queued/running reports return `409 report_not_final`. Failed and nonavailable terminal reports are exportable with their reasons. |

Only the six-hour profile is qualified and invokes KRR. Other allowed durations finish `insufficient_data` without a tool call; allowing a duration does not establish representative history.

### Immutable exports and applicability

`service.publish` validates that the output matches the admitted identity and profile, caps the payload at 256 KiB, and writes `export_text` (canonical JSON) and `export_sha256` inside the fenced `finish` transaction. `ReportHandler.eligible` refuses to claim a report that already has `export_text`, so a losing worker cannot replace it. Export bytes and hash stay unchanged across restarts, later reports, source outages and workload retirement.

Applicability is computed at read time and kept out of the export bytes. Known age of at least 24 h, or known identity, template or resource drift, gives `stale` (age is measured from the earliest possible analysis end of the query envelope). Otherwise an unavailable current observation gives `unknown`, and the rest is `current`. Identity checks read retained observations only; they never run KRR or change the cluster. Feature health separately shows the latest qualified report, worker freshness and configuration.

### Web app

Under **Workloads → Recommendations**, Operators choose a history window and click **Generate resource report**; generation analyses existing history and does not collect new hours. Viewers inspect and export but have no generation control. Report, workload filter, window and cursor live in the URL, so refresh and Back keep the selection; **Next report page** / **First report page** page through history, and **Workload report history** opens an inactive identity. **Job**, **Stored outcome** and **Applicability** are shown separately. Zero is a measured quantity, **Unset** is deliberate and **Unavailable** gives no number. CPU shows millicores with the exact stored cores, memory shows MiB with exact bytes, and per-Pod evidence shows UID/lifetime, scrape gaps and restart coverage. **Export selected report** checks exportability and then lets the browser download the stored JSON from the API; on rejection the selection is kept for retry. Generation is never replayed after session expiry.

### UID-bound source qualification

`SourceReader.read` and `qualify` produce a typed eligibility receipt, not numbers. They reuse `KUBE_READ_CONFIG`, `PROMETHEUS_READ_CONFIG` and the retained `WorkloadObservation`/`ObservationAttempt` records. `RECOMMENDATION_SOURCE_POLICY` points to a trusted private JSON file:

```json
{
  "schema_version": 1,
  "cluster_fingerprint": "<the committed 64-character cluster fingerprint>",
  "operator_managed_uids": ["<exact Deployment UID>"],
  "resource_managers": ["<reviewed manual resource-field manager>"]
}
```

This is an operator assertion about resource automation for these exact UIDs; review the deployment's actual management before setting it. A missing policy stays unavailable and is never assumed operator-managed.

`qualification.qualify` sets each resource to `eligible`, `insufficient_data` or `excluded`:

- Unknown resource managers, VPA or unsupported HPA metrics need manual review. A CPU/memory HPA `Resource`/`ContainerResource` target excludes that resource.
- VPA absence must be established by `GET /apis`; forbidden reads and arbitrary 404s never mean absent.
- Before/after controller checks also inspect the namespace's Deployment selectors and selected Pod shapes. Overlap, unsupported selectors, init/ephemeral/Pod-level resources or differing Pod resource/image fields prevent usable advice.
- Required reader permissions stay within the existing scoped reader: get the Deployment, list namespace Deployments/Pods/HPA, read API discovery, and list namespace VPA if its v1 API exists.

The fixed metric catalog is `container_cpu_usage_seconds_total`, `container_memory_working_set_bytes`, `kube_pod_info`, `kube_pod_owner`, `kube_pod_created`, `kube_pod_completion_time`, `kube_pod_container_state_started`, `kube_pod_container_status_restarts_total`, `kube_pod_container_status_last_terminated_reason`, `kube_pod_container_status_last_terminated_timestamp` and `kube_replicaset_owner`. Each query is an instant GET to `/api/v1/query` with `METRIC{namespace="<escaped namespace>"}[<raw-window-seconds>s]` at the recorded raw-input end; a one-second overfetch is discarded. Raw range vectors keep actual scrape timestamps, so `query_range` lookback cannot manufacture covered bins. KSM ReplicaSet names alone do not establish the Deployment UID: the retained observation chain must bind each Pod UID and ReplicaSet UID to the target ([KSM v2.20.0 Pod metrics](https://github.com/kubernetes/kube-state-metrics/blob/v2.20.0/docs/metrics/workload/pod-metrics.md)).

Observations keep a SHA-256 of the full canonical Pod template (covering environment, command and probes without storing them). Reports capture it as `pod_template_digest`; `template_digest` keeps its narrower name/image/CPU/memory meaning. A matching full digest is required throughout the window and before/after collection. Older observations without it stay unproven and are never backfilled, so a qualifying cohort needs the updated observer running before its warm-up. Older strict readers do not accept the extra field: stop or update older API, worker and observer processes before the new metadata is published.

Collector bounds: 45 s total deadline, 5/8 s phase timeouts, no redirects or proxy inheritance, trusted HTTPS CAs, at most 23 GETs, 8 MiB per response, 256 series per metric and 200,000 raw samples. Oversized, malformed, non-finite, negative, empty, duplicate-attribution or denied inputs stay nonavailable. Credentials and raw provider bodies never enter the receipt. Configuration, query and history digests bind provenance; a credential rotation alone does not change the configuration digest, but a rotation within one invocation fails closed.

Observation retention keeps at most 1,024 observations and 1,024 attempts per workload, bounded by seven days. At the nominal 30 s cadence this covers the 6h08m lab cap, but dense manual reads can evict the window, so readiness must inspect actual rows and failed-attempt gaps. Worst-case observation payloads are 64 MiB per workload (6.25 GiB over 100 identities) before database overhead.

### Coverage and memory suppression

`coverage.assess` counts distinct 60 s bins for **each** independently established Pod UID/container lifetime: ratio ≥ 0.95, longest gap ≤ 300 s including edges, and newest sample within 120 s of the lifetime end. One replica cannot compensate for another.

- CPU also needs real 75 s rate support; a new container's unsupported opening bins stay uncovered.
- Unknown lifetime edges keep the full denominator and explicit reasons. Pod creation/completion and container start data are independent of usage presence.
- Memory also needs covered restart samples and matching successful observation attempts. Failed or missing attempts, resets, unexplained in-window increments, unknown container lifetime and unresolved in-window container state (including a first termination before its restart counter increases) suppress it.
- Proven in-window OOM suppresses all numeric memory advice. An OOM reason without trustworthy timing stays insufficient rather than being called a recent OOM. A proven clean completed lifetime is distinct.
- After pre-window completed Pods are filtered out, each resource still needs at least one applicable evidence interval.

### Pinned KRR producer

**Image and keys.** Build `services/krr/Dockerfile` and set `CLOUDOPS_KRR_IMAGE_DIGEST` to its image ID (`docker image inspect --format '{{.Id}}' <built-image>`) before starting the integration services. Compose passes it as `KRR_RUNNER_IMAGE_DIGEST` to API, worker and runner; recreate all three together when the image changes. A known changed image makes saved advice stale without rewriting its export; a missing or invalid pin cannot produce qualified advice. Only the worker has `KRR_RUNNER_KEY`; the runner mounts the same key at `/run/cloudops-krr/key`. `KRR_RUNNER_URL` is a trusted root HTTP(S) address with no credentials, path or query, no redirects and no inherited proxy; never expose it publicly. The runner has no model or writer credentials.

**Provenance.** The base digest is `sha256:835bf3b6fec4d8f27d96d236a36542bd87bfcb4f12f3537f8dce7f886916ed9c`. Its embedded version is `dev`; all 52 installed Python source files match KRR release 1.31.1, commit `f21d482d6974699ccd5bb07ef9e208430fbcafeb`. Each invocation checks the canonical source-manifest SHA-256 `cb1a4ba977fe49accee4b7a2bab1e3ef25fbf8501b3f739ac49653b61a61540b`. `ReportProfile` records source release, commit, source hash, embedded metadata and wrapper image separately; older reports gain no invented provenance.

**Fixed CLI.** `simple` strategy, six-hour history, 1.25-minute timeframe, CPU percentile 95, memory buffer 15%, 100 required points, `--cpu-min 10 --mem-min 100`, `--max-workers 2`, JSON file output and stderr logging. The memory minimum is MiB despite the help text: exactly 104857600 bytes. HPA override, experimental OOM data, output sinks and arbitrary flags are disabled. The integration seam limits Deployment discovery to the namespace and exact `metadata.name`, captures loader statistics before native minima and rounding, and disables the remote version check; it does not alter upstream advice. CPU observation is the maximum of per-Pod 95th percentiles of 75 s rates; memory is the maximum working set on the 75 s subquery grid. Rounding is upward to 1 millicore or 1 MiB, then the fixed minimum. The CPU limit is deliberately unset. Per-resource eligibility always wins, including memory suppression.

**Query envelope.** Actual subprocess start and finish times define it: start is the invocation's UTC minute floor minus six hours, end is process finish, and raw CPU input begins 75 s earlier. Coverage is recomputed over this envelope on each attempt; admission time is never substituted.

**Source attestation.** KRR and coverage read the same `PrometheusReadConfig/v1` destination, CA and private authentication. Mount the private Prometheus directory at `/run/cloudops-prometheus:ro` in the runner and configure `PROMETHEUS_READ_CONFIG` in the worker. The runner uses fixed 4/8 s timeouts, allows only GET reads and POST query/query_range/series, and never falls back to the Kubernetes token. A keyed source attestation is compared at RPC admission, before and after KRR, and during coverage; only the opaque attestation is exported. The runner also compares the target scope before and after the run (`runner_target_changed`). Because native queries aggregate by Pod name and drop the UID, the producer rejects same-name usage series with a missing or unexpected `pod_uid`, or several UIDs for one contributing name.

**Bounds.** Runner: one concurrent invocation, 16 KiB request, `subprocess.run(timeout=120)`, 2 MB raw report, 256 KiB normalised response, 32 MiB tmpfs on a read-only container. Worker: `producer.RUNNER_DEADLINE_SECONDS = 150` across connect, headers and the full response, then the separate 45 s collector budget. SDK Deployment calls use 4/8 s connect/read timeouts. A worker loss can repeat a read-only invocation; leases, bounded attempts and the permit fence publication, not the external read. Raw KRR configuration, labels, annotations, source bodies, credentials and stderr are never stored. Allowlisted target, source, configuration and output failure reasons are kept; unknown provider reasons use a generic fallback.

The 138 s figure seen in lab receipts is the `--short` mode of `scripts/probe-resource-history.py` (`Recipe.cap = 3 + 3 × 15 + 90`). It bounds the owned-lab load recipe after preflight and marks results `short_harness_only`. It is Lab-only, is not a product KRR timeout and never qualifies advice.

### Report migration cutover

Upgrade API, worker and web together; rolling old and new producers is not supported. Keep the original application backup and dispatch audit.

1. Stop API admission and every old worker. Enter dispatch recovery with the trusted CLI to retire the generation; admitted network calls may finish but cannot publish. Keep recovery execution disabled.
2. Apply `0017_recommendation_reports`. It locks the report, job and attempt tables, snapshots each legacy export with the prior serializer and PostgreSQL JSONB order, and cancels queued/running legacy jobs while clearing leases. Report ids, state, reason, payload and timestamps stay intact; `migration_disposition` records legacy cutover versus interrupted work.
3. Start the upgraded services, verify legacy exports against the cutover receipt, and resume only the intended classes. Interrupted legacy jobs need an explicit new report; the new handler cannot reclaim a legacy row.

Byte compatibility is with the serializer at cutover. Legacy snapshots are never reinterpreted as qualified advice, and downgrade refuses to discard any version-two report.

### Evidence

- [R1 contracts](../evidence/e08-r1-contracts.json): PostgreSQL/API/worker restart, Viewer denial and immutable API bytes over a labelled fixture, with Edge captures of the [disabled queued export](../evidence/images/e08-r1-pending-export-320.png), [320 px light](../evidence/images/e08-r1-viewer-320-light.png) and [390 px dark](../evidence/images/e08-r1-viewer-390-dark.png) Viewer pages. No fixture result is a live KRR qualification.
- [R2 source smoke](../evidence/e08-r2-source-smoke.json): the installed reader against the owned K3s/Prometheus; its short history stays insufficient.
- [R3 producer](../evidence/e08-r3-producer.json): controlled numeric proof separated from the real short-history pipeline and restart/fencing checks.
- [R5 UI](../evidence/e08-r5-ui.json): controlled display and role checks, with the native download gate recorded separately.
- [R6 integrated](../evidence/e08-r6-integrated.md): the bounded live run, controlled cases, Edge export and lab cleanup mapped to the E08 gates.

## Security model

Connection checks and the passive health page are described in [interfaces.md](interfaces.md); they never write to providers.

### Sessions, roles and CSRF

- **Sessions.** Login (`access/service.login`) verifies an scrypt hash (n=16384, r=8, p=1) and spends the same work on unknown users through a dummy hash. It issues a random token in an `HttpOnly`, `SameSite=Lax` cookie, `Secure` when `COOKIE_SECURE=true` (the code default; the base `compose.yaml` sets `false`, which `shared/config.py` accepts only for an HTTP `localhost`/`127.0.0.1` origin), and stores only `SHA256(token)`. Lifetime is `SESSION_SECONDS` (1..28800, default 8 h). Role changes and re-provisioning delete the user's sessions; restore deletes all sessions.
- **Roles.** `viewer` reads and exports; `operator` also mutates. `access/dependencies.operator` checks the role before CSRF, and long operations re-check with `lock_principal(..., operator=True)` inside the transaction. Operator mutations reject a valid Viewer request before any domain or job change.
- **CSRF and Origin.** Every mutation needs exactly one `Origin` header equal to `WEB_ORIGIN` and exactly one `X-CSRF-Token` equal to the session's token (`check_csrf`, constant-time compare). Plan review receipts are also bound to the CSRF token hash and expire within 60 s.

### Credential separation

Reader files go to API, worker, observer and KRR; the writer only to the gateway; dispatch and KRR keys only to the worker; permit writes only to `dispatch-admin`; maintenance only to peer UID 0. No browser request accepts an endpoint, query or credential.

### Deliberate hardening limits

These gaps are accepted for the capstone scope and verified in source and Compose files:

| Gap | Fact |
| --- | --- |
| No login throttling | `access/service.login` has no rate limit, lockout or delay beyond the scrypt cost. |
| Shared database role | `api`, `worker`, `observer` and `executor` connect as the same PostgreSQL role `cloudops`. The gateway reads plans in `validate_intent` and updates executions in `maintain` with it. Database-level least privilege is not enforced. |
| Root containers | `services/backend/Dockerfile` sets no `USER`; the gateway requires UID 0; the KRR runner defaults to `0:0` (`CLOUDOPS_KRR_RUN_AS`). Write isolation relies on read-only mounts. The diagnosis gateway overlay runs as `65534`. |
| Unauthenticated target status | Gateway `GET /targets/{uid}` needs no key. It returns epoch, enabled flag and proof metadata on the internal Compose network; port 8081 is not published to the host in the reviewed Compose files. |
| Single-node capacity proof | Multi-node clusters, affinity, volumes and similar placements always end `capacity_unproven` (manual guidance). |

## Operator reference

### Configuration and operation

| Variable | Process | Meaning |
| --- | --- | --- |
| `EXECUTOR_URL` | API, worker | Gateway base URL (`http://executor:8081` in the integration overlay). Unset gives `503 executor_unavailable`. |
| `EXECUTOR_DISPATCH_KEY` | worker, gateway | Path of the bearer key for `/dispatch` and `/operations`. The gateway creates it (mode 0600) if absent. |
| `EXECUTOR_ROOT` | gateway, `restore-admin` | Authority directory (default `/var/lib/cloudops-executor`): `authority.sqlite`, `admission.lock`, `maintenance.sock`. |
| `EXECUTOR_AUTHORITY_PIN` | gateway, `executor-init` | External identity pin file on a separate volume (`/run/cloudops-executor-identity/identity.json` in the integration overlay). |
| `EXECUTOR_KUBE_CONFIG` | gateway | The Kubernetes writer configuration. |
| `EXECUTOR_ALLOWLIST` | gateway | JSON list of 1..100 unique target UIDs with cluster, namespace and name. |
| `EXECUTOR_PROOF_PROVIDER` | gateway | Must be `resource_version_fence_v1` (default) for any enable or exit. |
| `RECOVERY_POLICY_FILE`, `RECOVERY_VERIFICATION_FILE` | API, worker | Trusted recovery policy and verification profiles (see [Trusted configuration](#trusted-configuration)). |
| `JOB_DISPATCH_ROOT` | API, worker, `dispatch-admin` | Permit volume path. |
| `DEFERRED_RUN_LIMIT` | API | Deferred automatic Runs before `503 capacity_exhausted` (default 100, 1..1000). |
| `RECOMMENDATION_SOURCE_POLICY` | API, worker | Resource automation policy for KRR source qualification. In the lab: `$CLOUDOPS_LAB_DIR/recommendations/policy.json`, mounted read-only; create that private directory before upgrading a retained lab. |
| `KRR_RUNNER_URL`, `KRR_RUNNER_KEY`, `KRR_RUNNER_IMAGE_DIGEST` | worker (key), API/worker/runner (digest) | KRR runner address, request key and pinned image (set through `CLOUDOPS_KRR_IMAGE_DIGEST`). |
| `CLOUDOPS_KRR_RUN_AS` | Compose | Numeric `UID:GID` for the runner, matching the owner of mode-0600 credential files, for example `"$(stat -c '%u:%g' "$CLOUDOPS_LAB_DIR/krr/key")"`. |
| `SESSION_SECONDS`, `COOKIE_SECURE`, `WEB_ORIGIN` | API | Session lifetime, cookie `Secure` flag and the single allowed Origin. |

### Operator commands

Commands an operator runs (the full procedures, Compose project flags and lab variants are in [operations.md](../operations.md)):

```sh
# Pause or resume background work (host permit; every call except renew raises the generation)
docker compose run --rm -T dispatch-admin status
docker compose run --rm dispatch-admin enter-recovery --reason "<why>" --evidence "<reference>"
docker compose run --rm dispatch-admin resume --class recovery_execution --reason "<why>" --evidence "<reference>"
docker compose run --rm dispatch-admin exit-recovery --reason "<why>" --evidence "<reference>"

# Initialise executor authority once on a fresh install (never done by the serving gateway)
docker compose run --rm -T --no-deps executor-init python -m cloudops.features.recovery.authority ...

# Root maintenance inside the executor container
docker compose exec -T executor python -m cloudops.features.recovery.maintenance status
docker compose exec -T executor python -m cloudops.features.recovery.maintenance enable_target \
  --target "<UID>" --reason "<why>" --evidence "<reference>"
docker compose exec -T executor python -m cloudops.features.recovery.maintenance exit_recovery_mode \
  --target "<UID>" --reason "<why>" --evidence "<reference>"

# After pg_restore and migrate, with the app stopped, permit closed and all targets quarantined
# (release installation: add -f compose.integration.yaml -f compose.release-lab.yaml -f compose.restore-admin.yaml)
docker compose <release Compose files> run --rm --no-deps restore-admin
```

The executor starts in recovery mode with every target disabled, including after a container restart, so each restart needs a new `enable_target` and `exit_recovery_mode`. `exit_recovery_mode` needs every configured target, so with several targets run `enable_target` for each first. Refreshing lab credentials is done with writes quarantined, followed by a workload sync and an executor restart. Restore drills use a separate disposable project and a database whose name ends in `_test`.
