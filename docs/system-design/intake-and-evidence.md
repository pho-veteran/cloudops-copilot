# Intake and evidence

This document covers the path from a signal to stored evidence. Workload scope binds operator-approved Deployment names to immutable Kubernetes UIDs. The observer records sanitized rollout state for those identities, and an Operator can confirm a healthy baseline from two fresh reads. An authenticated Alertmanager notification or an Operator request then creates an incident and an investigation Run through bounded admission. A worker collects Kubernetes and Prometheus evidence for the Run's captured window, one durable checkpoint per source, but only while a trusted dispatch permit allows it. The stored evidence can then be compared across Runs and cited by exact locator.

None of these parts calls a model or authorizes recovery. The default base stack uses `COLLECTION_SOURCE_MODE=development_fixture` and the synthetic workload fixture. Live Kubernetes reads, Prometheus reads, observation and alert intake are opt-in deployment configuration. Full lab procedures are in [operations](../operations.md); feature acceptance results are in [the report](../report/results.md#feature-acceptance).

## Workload scope

Workload synchronization resolves an operator-approved name allowlist to immutable Kubernetes Deployment UIDs. It writes application metadata only. It does not enable an executor, copy baselines to a replacement, patch Kubernetes or establish workload health. The reader policy is separate from the UID-pinned executor (writer) allowlist, and discovery never enables a writer.

### Legacy UID-pinned configuration

The original list format remains valid for development fixtures and explicitly UID-pinned live entries:

```json
[
  {
    "cluster": "local-k3s",
    "namespace": "demo",
    "name": "checkout",
    "uid": "the-explicitly-pinned-live-uid",
    "source": "live_kubernetes"
  }
]
```

Legacy synchronization keeps its configured-UID authority and performs no name discovery. A fixture never becomes live because the application can reach a cluster. Do not mix legacy entries and versioned policy in one document. The local lab bootstrap still produces the legacy representation for reader and writer separately.

### Versioned live scope (schema v2)

```json
{
  "schema_version": 2,
  "cluster": {
    "key": "local-k3s",
    "fingerprint_algorithm": "server-ca-sha256/v1",
    "expected_fingerprint": "<independently approved 64-character lowercase fingerprint>"
  },
  "deployments": [
    { "namespace": "demo", "name": "checkout" }
  ]
}
```

- At most 100 unique Deployment names in one cluster.
- A matching legacy live key/UID keeps the workload UUID and its history. A cluster-key rename is rejected; it is not an identity migration.
- Once v2 is applied, an ordinary sync cannot downgrade to legacy authority. Do not rerun the legacy bootstrap over an active v2 policy without reconciling its output first.
- V2 retires fixture entries as removed and never binds their synthetic UIDs to a live target. An exact fixture/live identity collision rejects the sync; use a distinct live cluster key.

The reader `client.json` is provisioned through the trusted deployment channel. It holds one HTTPS server, one base64-encoded PEM CA certificate and the reader token. Only the expected server/CA identity goes into the scope policy; credentials stay in the private reader file.

### Cluster fingerprint

The fingerprint is `SHA256(normalized_server + "\n" + SHA256(CA_DER).hexdigest())`.

- The normalized HTTPS URL has a lowercase host, an explicit effective port and no trailing root slash. Credentials, query, fragment and non-root paths are rejected.
- The CA must decode to exactly one valid PEM certificate. Bundles and extra material are rejected. Hashing DER makes PEM line wrapping irrelevant.
- Normal synchronization never generates or updates the expected fingerprint. A value read from an untrusted replacement connection is not proof of continuity. The operator must establish independently that the reader configuration identifies the intended deployment before approving the value.

### Synchronization outcomes

| Outcome | Application behavior | Operator action |
|---|---|---|
| Same UID | Keep UUID, history and current admission | None |
| New UID | Retire the old identity; create or reuse the exact new identity; no inherited baseline or writer enablement | Inspect the replacement; writer maintenance stays separate |
| Kubernetes Deployment NotFound | Mark the target missing; close old identity admission; keep history | Correct the name or recreate deliberately, then sync |
| Removed from a valid policy | Close admission; keep saved records | Read history through incidents or saved identity inspection |
| 403, timeout or transport failure | Keep the prior identity and admission; publish unavailable with a classified reason | Restore the reader or connection and sync again |
| Never resolved | Configured target with no workload UUID/UID | Investigation and baseline preparation are unavailable until resolution |
| Wrong server/CA pin or invalid policy | Fail without publishing any identity or admission change | Reconcile the trusted host configuration; do not remove the pin |
| Superseded or config changed | Discard the staged reads | Run a new explicit sync after coordinated configuration changes |

Only a matching Kubernetes Deployment NotFound closes admission; a generic proxy 404 is unavailable. Missing and unavailable remain distinct.

The CLI exits nonzero for an invalid policy, a binding conflict and superseded publication. A valid partial batch exits zero with explicit unavailable counts and a stderr warning. This lets prior identities keep serving during reader outages; it does not claim every target was observed. Monitor counts and status, not the exit code alone.

### Synchronization bounds and fencing

- A 60-second scheduling budget, per-request timeouts and a 2 MB response cap. No new target request starts after the budget is exhausted; remaining targets are unavailable, never fabricated as missing.
- Network reads do not hold a database transaction.
- A database sequence fences publication across CLI processes, including after a newer process fails. An interrupted process cannot regain publication authority; retry explicitly.
- Database revision checks do not make filesystem edits transactional with PostgreSQL. Coordinate scope file changes and replace the file atomically.

### Reviewed CA/server rotation

Confirm continuity outside the application, update the trusted reader and the policy's expected fingerprint, then sync with the exact old binding:

```sh
python -m cloudops.entrypoints.cli sync-workloads --previous-cluster-fingerprint <exact-old-fingerprint>
```

Rotation requires the same cluster key, the same configured names and a successful read of every currently bound UID. Changed, missing or unreadable UIDs reject the rotation atomically. Do not combine rotation with a scope change or replacement. A different cluster with different UIDs needs a reviewed migration, not this flag. A successful rotation changes the reader binding only; writer policy and authority are unchanged.

### Scope API and UI

- `GET /api/workloads` keeps its active-workload UUID contract.
- `GET /api/workloads/scope?removed=false&limit=25&offset=0` returns configured target state, nullable saved identity and sanitized times and reasons. `removed=true` lists removed targets separately.
- `GET /api/workloads/{workload_id}` reads an exact saved identity, including inactive history.

All three routes need a current session; Viewer and Operator can read them. The scope reads never contact Kubernetes or create authority or jobs. No product endpoint runs synchronization, and a browser session grants no host-policy privilege.

The Workloads screen shows versioned scope status separately from persisted active identities. Missing and unavailable targets keep their source, attempt time and last successful lookup. A successful identity lookup is not health evidence. Removed targets are paginated behind an explicit toggle. Saved identity inspection and incident history keep the original UUID/UID and retirement reason. Older inactive records without recorded provenance stay labeled historical with an unavailable retirement reason.

Migration `0004_workload_scope` adds the scope-state and target tables and nullable retirement metadata. It preserves identity IDs, baseline JSON and digests, and account, session and history data, and it does not infer deletion or replacement for old inactive rows. Dropping scope binding metadata is not a safe authority rollback; use the quarantined backup recovery procedure before any downgrade.

### Configuration and operation

| Setting | Meaning |
|---|---|
| `WORKLOADS_FILE` | Scope policy file (legacy list or v2). Default `config/development-workloads.json` (fixtures) |
| `KUBE_READ_CONFIG` | Private reader `client.json` (server, CA, token) |

Lab commands use `LAB="docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml"`.

```sh
# Print the fingerprint of the mounted reader connection (prints only the fingerprint)
$LAB exec api python -c 'import json; from cloudops.features.workloads.scope_config import cluster_fingerprint; print(cluster_fingerprint(json.load(open("/run/cloudops-reader/client.json"))))'
# Explicit host synchronization (startup bootstrap also migrates, then syncs, before API/worker start)
$LAB exec api python -m cloudops.entrypoints.cli sync-workloads
# Rotation when startup migration cannot complete and the API is not running
$LAB run --rm migrate python -m cloudops.entrypoints.cli sync-workloads --previous-cluster-fingerprint <exact-old-fingerprint>
# Focused live scope probe against the fixed lab project
uv run --project services/backend python scripts/probe-workload-scope.py --ca tmp/local-https-root.crt
```

The scope probe only runs against `cloudops-e01-https`. It creates `scope26-a`, `scope26-b` and an unlisted Deployment, uses temporary reader-denial credentials and named probe accounts, removes only what it created, and leaves a v2 policy for the original `checkout`. The original checkout UID/spec and writer allowlist must stay unchanged. The optional `--other-reader <private-json-path>` checks a real authenticated 404 on a separately prepared empty second lab cluster and proves the original pin rejects that connection; never point it at a production cluster.

Evidence: [validation](../evidence/scope26-validation.json), [K3s/HTTPS outcomes](../evidence/scope26-live.json), [browser observations](../evidence/scope26-browser.json).

## Workload observation

The dedicated observer reads configured live Deployment identities through the host-configured Kubernetes reader and persists sanitized rollout observations. Inventory, detail and history APIs read PostgreSQL only; **Refresh displayed data** refetches the saved projection and issues no Kubernetes request. Viewer and Operator see the same evidence; only Operator can start a manual investigation.

Rollout observations are workload records, not investigation metric evidence. Application traffic, Prometheus health, referenced configuration contents and external effects are not verified by observation.

### Health and coverage

Health describes Kubernetes rollout evidence: `healthy`, `progressing`, `degraded`, `scaled_to_zero` or `unknown`. A complete collection can be degraded or progressing, and a successful collection is not proof of a healthy application.

- Pods count only after controller-owner traversal Pod → ReplicaSet → expected Deployment UID. Labels alone are insufficient.
- The current ReplicaSet must match the full Deployment PodTemplate, ignoring only the controller-added `pod-template-hash` label. Typed list items may omit TypeMeta; the reader validates the enclosing list kind and version.
- Terminal and terminating Pods are excluded from positive coverage. Active old-ReplicaSet Pods prevent a healthy rollout.
- Regular containers, init containers, native sidecars, missing status and known current failures are evaluated separately.
- Missing controller, Pod or source evidence stays nullable and yields partial coverage. Once a valid controller `observedGeneration` is present, omitted Deployment replica counters mean encoded zero; they do not erase complete unready or crash-loop evidence and its restart history. Explicit null or invalid counters stay incomplete.
- A read-window change, incomplete pagination or an ambiguous current ReplicaSet cannot establish a healthy state. Scaled-to-zero cannot establish a healthy baseline.

### Freshness

Freshness is separate from health. The last complete success is fresh at age ≤60 seconds and stale above 60 seconds.

- A newer denied, partial or failed refresh makes effective current health `unknown` at once, even while the prior success is young. That success stays historical until a later complete observation.
- A pending retry does not revive health invalidated by a failure. Pending reads lose positive health at their persisted deadline, including when the process dies.
- Browser badges age and downgrade without waiting for another server response. Restarting a stopped stack does not refresh old timestamps.

Last attempt, last success and last failure are separate timestamps. Reason codes such as `permission_denied`, `target_changed`, `attempt_timeout`, `lease_expired`, `coverage_changed`, `status_missing` and `budget_exhausted` are allowlisted classifications, not provider messages or diagnoses. An observation 404 never retires or adopts an identity; scope synchronization owns admission. Retired UUIDs stay readable and cannot create new investigations.

### Observer bounds

| Bound | Policy |
|---|---|
| Scope | At most 100 configured live identities; fixtures and inactive rows are not polled |
| Poll / stale | Due every 30 seconds; stale after 60 seconds |
| Concurrent leases | Global maximum 4 across processes, at most 3 scheduled; one per workload; one slot reserved for direct consumers |
| Attempt / lease | 12-second read deadline; 15-second lease; no unbounded renewal |
| HTTP | GET only, fixed HTTPS host and paths, trusted CA, no proxy inheritance or redirects, 4-second phase timeout within the total deadline |
| Collection | Page size 100; at most 200 ReplicaSets and 500 Pods per namespace and read window; at most 9 GETs |
| Payload | 2 MB per response, no compressed responses; sanitized observation ≤64 KiB; at most 100 owned Pods with 32 containers each |
| Failure retry | 30, 60, 120 seconds plus at most 3 seconds jitter; no recurring product Job |
| Retention | At most 1,024 complete observations and 1,024 attempt records per workload, also limited to 7 days; one bounded latest partial payload |
| Database | Separate observer pool of 2, no overflow; 3-second connect, 2-second pool and statement, 1-second lock timeout |

These are policy settings, not availability SLOs. Namespaces that exceed the bounds produce incomplete coverage. Overdue scheduling shows as poll lag or `budget_exhausted`; unattempted workloads are never stamped fresh. Startup spreads initial due times within 30 seconds, and selection favors the oldest due identities.

### Publication fencing

- Claims and publication use short independent transactions. No HTTP runs inside a database transaction, and SQL runs off the async HTTP cancellation loop.
- A database advisory lock enforces global lease admission, separately from incident admission.
- Final publication checks the current active identity, source, observation epoch, token, sequence and deadline. A late token cannot clear another producer's lease.
- Scope publication (legacy and v2) advances the observation epoch, including for unchanged UIDs and retire/re-add cycles, so a late read from an earlier authority window cannot publish.
- The reader verifies continuity of the host server/CA configuration around each read. That continuity hash is not the operator-established v2 fingerprint. For v2 scope, the claim also captures the pin from the committed scope binding, and the reader verifies it before any HTTP request.
- On database failure, attempts back off without logging connection strings or provider bodies. Expired leases lose publication authority and are swept. Shutdown cancels active HTTP; an interrupted claim can leave a lease that expires normally.
- Count and age cleanup also covers failure-only and retired histories. API reads suppress out-of-retention payloads even while the observer is stopped. Minimal timestamps and reasons may outlive expired full evidence.

### Observation DTO and sanitization

The version-1 DTO contains identity and epoch, read window, opaque Deployment and collection resourceVersions, generation and counters, the current ReplicaSet, owned Pod and regular/init container evidence, whitelisted `template_fields`, `config_references`, coverage, health, reasons and limitations. The [typed schemas](../../services/backend/src/cloudops/features/workloads/observation_schemas.py) define these fields independently of the public display DTO.

Sanitization happens before persistence, internal return and comparison. Environment literals, command/args, annotations, provider, Pod and Event messages, Secret and ConfigMap contents and credentials are excluded. Reference extraction keeps source identities and quantity strings; unsupported reference forms explicitly limit coverage. Undeclared CPU/memory fields stay absent; no null or zero quantity is invented.

Restart deltas require comparable Pod UID/container kind/name sets and nondecreasing counters. Replaced or missing sets return `coverage_changed` and a null delta. Observed changes compare the same sanitized fields and references and label compared IDs, times and generations. They do not assert unobserved rollout history, unchanged referenced content or a diagnosis.

### Direct observation consumer

`features.workloads.observation_service.observe_direct(workload_id, purpose)` is the internal async entry point for the purposes `baseline_candidate`, `baseline_confirm` and `recovery_context` (the [recovery context handoff](#recovery-context-handoff)). It acquires a real lease and does fresh reads through the same reader and evaluator.

Busy returns `budget_exhausted`, and unavailable or partial results never fall back to the dashboard cache. Unknown, inactive and fixture identities return classified failures without an attempt or network read, even when capacity is full; they are not retryable live targets. No public endpoint accepts a destination or raw query. Database availability errors propagate to the entrypoint's error handling and never authorize a cached candidate.

### Observation API

- `GET /api/workloads` and `GET /api/workloads/{workload_id}` include one shared freshness-aware summary; inventory batches its state and evidence reads.
- `GET /api/workloads/{workload_id}/observation` returns the persisted current or partial projection, labeled historical evidence and the last-complete comparison. Private template/reference extraction is not in public detail.
- `GET /api/workloads/{workload_id}/observations?limit=25&cursor=...` returns retained complete summaries ordered by observation time and UUID.
- `GET /api/incidents?workload_id=<UUID>&limit=25&offset=0` filters by exact identity before pagination. Without the filter, queue behavior is unchanged. Offset pagination is not an insertion-stable snapshot.

Unknown UUIDs return 404; malformed IDs and cursors return validation errors. A replacement UID never inherits the old UUID's incidents or baselines. Workload deep links use only `#/workloads?workload=<UUID>`. Manual intake preloads an exact selected workload even outside the first inventory page, and a retired selection cannot be submitted or silently replaced.

Migration `0005_workload_observations` follows `0004_workload_scope` in one Alembic chain. It adds three feature tables and a default-zero workload observation epoch, and it does not backfill health or rewrite incident, session or baseline data. A downgrade removes observation history, state, attempts and the epoch, so keep a backup if that evidence is needed.

### Configuration and operation

The observer runs under the optional `observation` Compose profile, so the fixture-only base stack stays runnable without Kubernetes. It has no inbound port and depends only on PostgreSQL, the configured scope and the fixed read-only connection. Never mount writer, dispatcher, KRR or executor material into it. A missing or expired reader configuration produces classified unavailable observations with bounded backoff; it does not make the API unready or turn fixtures into live data.

```sh
$LAB --profile observation up -d --build api worker https observer
$LAB logs --tail 50 observer
$LAB stop observer
```

`scripts/probe-workload-observation.py prepare --scope-size 100`, then `verify` and `cleanup`, exercise a separate `cloudops27_lab` database with labeled `scope27-*` Deployments. `prepare` writes the host reader and legacy scope files under ignored `tmp/observation27/`; point `KUBE_READ_CONFIG` and `WORKLOADS_FILE` at them. Stop scheduled polling before `verify` so comparisons are deterministic. Cleanup removes only matching fixture names and checks that the original checkout UID/spec and writer policy are unchanged.

Evidence: [live observations](../evidence/observation27-live.json), [budget and process isolation](../evidence/observation27-budget.json), [browser journeys](../evidence/observation27-browser.json), [validation](../evidence/observation27-validation.json).

## Healthy baselines

Baseline preparation uses new direct observations, independently of cached inventory health. In a live Workload, **Inspect live baseline candidate** shows the selected fields and the first observation. After at least five seconds, and within five minutes of the first read, an Operator explicitly confirms, which takes the second read. Viewer may inspect but cannot confirm.

### Candidate and confirmation rules

Both reads must be complete and healthy with the same identity, observation epoch, generation, declared image/resource digest, reference identities and comparable Pod/container restart counters. Scaled-to-zero, partial, denied, unhealthy or changed data cannot establish a baseline; after an error or expiry, inspect a fresh candidate. A new login cannot confirm a candidate from an earlier session. A repeated confirmation in the same session returns the original record, actor and time while the identity stays active and unchanged.

### Baseline envelope

The `deployment-images-resources/v1` envelope contains the cluster, namespace, Deployment name and UID, the sorted named regular containers with declared image and CPU/memory request/limit strings, and sanitized configuration reference identities.

The SHA-256 digest covers UTF-8 JSON with sorted keys, compact separators and omitted null reference/resource fields; container and reference order is canonical. Quantity strings are kept exactly, so this is declared metadata, not normalized resource equivalence. Replicas belong only to observation provenance. Environment literals, command/args, unsupported template fields, Secret/ConfigMap contents and credentials are excluded. Referenced contents, mutable image tags, application health and external effects stay unverified.

### Storage and history

Confirmation saves both sanitized observation summaries, actor, time, profile and digest immutably, so observation retention cannot erase them. All confirmed baselines are kept; there is no cleanup. Existing `legacy/v0` records keep their original JSON, digest, actor and timestamp and cannot be relabeled as v1. Old pending candidates need a fresh preview. The E07 scale snapshot and digest format is unchanged.

`GET /api/workloads/{workload_id}/baselines?limit=25&cursor=...` returns `{items, next_cursor}` in descending `(confirmed_at, id)` order. The opaque cursor is stable because confirmed records are immutable, and a newer insert does not shift later pages. `age_seconds` is computed at read time and is not part of immutable content.

No record is selected automatically. Successful confirmation selects its exact returned ID, and `#/workloads?workload=<UUID>&baseline=<UUID>` keeps the choice across refresh and sign-in. A missing selected record stays missing rather than switching to another.

### Recovery context handoff

`GET /api/workloads/{workload_id}/recovery-context` (owned by recovery) accepts an optional `baseline_id`.

- Without it the server returns `manual_only/missing`.
- With it, the server verifies the stored digest and the fresh live identity through the same bounded observation producer, then returns the exact saved record and provenance or an explicit missing, legacy, mismatch or unavailable reason.
- Configuration-reference differences, unsupported container-set differences and no supported difference stay manual-only. A nonempty supported image/resource difference returns `baseline_context/exact_plan_required`.
- Every response has `execution_eligible: false`. The route may persist read-only observation state but creates no plan, approval, job, execution or writer authority. Both roles can read it.
- Legacy context records can keep `restore_not_implemented`; their history is not rewritten.

Restoring a baseline requires a separately reviewed restore plan in the incident's Recovery review; see [recovery and runtime](recovery-and-runtime.md). Capture a fresh healthy baseline after recovery.

**Refresh selected recovery context** performs another direct read. Automatic focus/reconnect refetch is disabled, and cached context has a 30-second stale time. Session visibility boundaries still discard protected caches, so returning to the workspace can trigger a new bounded read. Per-workload leases and global reader limits apply; a busy or superseded read returns retry guidance, not an unhealthy claim.

### Configuration and operation

```sh
uv run --project services/backend python scripts/probe-workload-baseline.py --ca tmp/local-https-root.crt --workload-id <UUID>
```

The probe prompts for existing Operator and Viewer passwords (`--operator`/`--viewer` for other account names, `--password-stdin` for automation; passwords are never arguments or receipt fields). It creates only baseline and observation records, checks both roles against the recovery route and compares the Deployment and related incident, plan and execution records before and after. The receipt defaults to ignored `tmp/baseline28-live.json`. An unrelated target update during the probe invalidates its unchanged-target assertion.

Evidence: [baseline API receipt](../evidence/baseline28-live.json), [scale compatibility receipt](../evidence/baseline28-scale-regression.json).

## Alertmanager intake

Authenticated Alertmanager webhook v4 notifications become durable work: one incident and one initial investigation Run per firing episode, bound to a configured Deployment UID. Every authenticated per-alert outcome is visible under **Connections → Alert intake**. Intake never calls a model ([#36](https://github.com/pho-veteran/cloudops-copilot/issues/36)).

### Sender credential

Intake is disabled until the API has `ALERT_INTAKE_CONFIG` naming a read-only JSON file:

```json
{
  "schema_version": 1,
  "source_id": "lab-alertmanager",
  "cluster": "local-k3s",
  "token_sha256": "<64 lowercase hex characters>"
}
```

- `source_id` (`^[a-z0-9][a-z0-9-]{0,63}$`) becomes the trusted origin `Alertmanager · <source_id>`. Payload-level or per-alert `source_id`/`origin` claims are refused as invalid envelopes before any write or mapping read. Other unknown sender fields remain forward-compatible.
- `cluster` must equal the cluster key of the pinned v2 [workload scope](#workload-scope). Until it does, every new firing alert is retryable with `scope_unpinned`.
- `token_sha256` is the SHA-256 of a random sender token of at least 32 bytes. The API stores only the digest; Alertmanager reads the token from `credentials_file`.

An invalid file stops the API at startup. Rotate the token by updating both files and restarting the API. The credential is machine authentication only: browser cookies and sessions never grant intake, and the token is accepted by no Operator or Viewer endpoint.

### Webhook contract

`POST /api/intake/alertmanager` follows the [Alertmanager webhook sender](https://github.com/prometheus/alertmanager/blob/main/notify/webhook/webhook.go): a 2xx response is final and a 5xx response is retried.

| Response | Meaning | Recorded |
|---|---|---|
| `200` with `counts` | Every alert in the notification settled | Per-alert receipts |
| `401 intake_unauthorized` | Missing, wrong or repeated `Authorization`, or cookie-only request | Nothing; standard access log only |
| `503 intake_unavailable` | Intake is not configured | Nothing |
| `413 intake_too_large`, `415 intake_media_type`, `422 intake_invalid` | Body over 1 MiB, content type not `application/json`, or not a valid v4 envelope with 1–100 alerts | Nothing |
| `503 intake_retry` | At least one alert hit a transient condition | Receipts for every settled alert; retryable receipts where the database allowed them |

Authentication happens before the body is read, and the read stops at 1 MiB. Unauthenticated or malformed requests make no database write, cluster read or model call.

### Identity labels

Labels select candidates; ownership is always confirmed against the live cluster through the pinned scope reader. The reader uses fixed API paths, follows no redirects and enforces per notification a budget of 20 GET requests, an absolute 10-second network deadline and 1 MiB per response. In-flight reads are cancelled at the deadline and return `budget_exhausted`, never a late identity.

| Labels | Resolution |
|---|---|
| `namespace` + `deployment` | `GET` the Deployment; its UID must equal the configured active identity |
| `namespace` + `pod` | `GET` the Pod → its single controlling ReplicaSet → that ReplicaSet's controlling Deployment UID |
| Both | The Pod chain must name the same Deployment |
| `cluster` (optional) | Must equal the configured cluster |
| `alertname`, `severity` | Display and metadata only |

Severity is stored raw with provenance `alert_label` when it matches `^[A-Za-z0-9_.-]{1,32}$`; otherwise it is `Not provided`. Annotations are size-checked and discarded; they never reach persistence, responses or receipts.

### Episodes and outcomes

The deduplication key is `(source_id, fingerprint, startsAt)`. `startsAt` is normalized to UTC with nine fractional digits, so equivalent spellings match and nanosecond differences stay distinct. The bound Workload UID never changes once recorded.

| Situation | Firing alert | Resolved alert |
|---|---|---|
| New episode, identity verified | `accepted`, or `deferred` while dispatch capacity is full; creates one incident and Run | `ignored` (`resolved_before_admission`) terminal marker; no incident |
| New episode, permanent identity problem | `rejected` terminal marker with reason | — |
| New episode, transient problem | `retryable`, no marker; Alertmanager retries | — |
| Accepted episode | `duplicate`; updates last received time | `resolved_signal`; sets the incident alert signal only |
| Rejected or ignored episode | `duplicate` with the original reason; never creates work, even after a scope change | `duplicate` |

- A resolved alert never resolves, reopens or cancels anything. Lifecycle stays with Operators.
- A new firing `startsAt` is a new episode and a new incident. There is no merging by title or time proximity.
- An accepted episode keeps its incident and Run identities through cancel, resolve, reopen, redelivery and restart, and never consumes a second automatic admission.
- Each alert settles in its own short transaction, so a permanent rejection never discards valid alerts in the same batch.
- Capacity follows [request admission](#capacity). When dispatch is full, the Run waits as `queued/capacity` and the worker promotes it. When the deferred queue is also full, the alert is retryable and nothing is saved.

| Reason | Kind |
|---|---|
| `identity_missing`, `identity_invalid`, `identity_ambiguous`, `identity_changed`, `unsupported_identity`, `out_of_scope` | Permanent |
| `resolved_before_admission` | Ignored |
| `scope_unpinned`, `scope_changed`, `cluster_unavailable`, `budget_exhausted`, `capacity_exhausted`, `admission_conflict`, `database_unavailable` | Retryable |

`identity_changed` is permanent. An alert carries no UID, so a Deployment label whose live UID differs from the configured identity cannot be attributed safely to either the old or the replacement identity.

### Intake lock order

Intake takes the admission lock, then the episode row, then the shared scope-state lock, then the Workload, and only then lets admission create the Incident, Run and Job. Scope reconciliation takes the scope-state lock before workload rows and never takes the admission lock. A repeat takes the admission lock, the episode, then the Incident. Resolve takes the Incident first but never waits for the admission lock, so these orders cannot deadlock. All network reads happen before the transaction.

The reader captures the scope fingerprint and published sequence with each target's observation epoch, and admission rechecks them under the scope and workload locks. A publication, rotation, retirement or epoch change during the read yields retryable `scope_changed` without consuming the episode. A verified same-name replacement stays a permanent identity rejection. Known episodes are looked up before remapping or capacity enforcement.

### Receipts, retention and limits

`GET /api/alert-receipts` (Viewer or Operator) returns newest-first, keyset-paginated receipts and whether intake is configured. A receipt stores only: time, source, alert status, fingerprint, canonical start, `alertname`, namespace, target label kind and name, outcome, reason code and incident/Run/workload links. The newest 5000 receipts are kept and older ones are pruned after each delivery. Episodes are never pruned because they are the deduplication identity.

There is one configured source per deployment, with no rate limiting or mTLS. The intake lab injects alerts through the Alertmanager API; the retained lab separately routes measured errors through real Prometheus rules (see [real telemetry](#real-telemetry-in-the-retained-lab)).

### Configuration and operation

| Setting | Meaning |
|---|---|
| `ALERT_INTAKE_CONFIG` | Read-only intake JSON on the API; unset disables intake (`503 intake_unavailable`) |
| `DEFERRED_RUN_LIMIT` | Deferred automatic Run bound D (see [capacity](#capacity)) |

Generate a sender token and its digest:

```sh
python -c "import hashlib,secrets; t=secrets.token_urlsafe(32); print(t); print(hashlib.sha256(t.encode()).hexdigest())"
```

Sender configuration:

```yaml
route:
  receiver: cloudops
  group_by: [alertname, namespace]
receivers:
  - name: cloudops
    webhook_configs:
      - url: https://<cloudops-origin>/api/intake/alertmanager
        send_resolved: true
        max_alerts: 100
        http_config:
          authorization:
            type: Bearer
            credentials_file: /run/cloudops-intake/token
```

### Alertmanager local lab

The overlay `compose.alertmanager.yaml` runs `prom/alertmanager:v0.34.2`, pinned by digest, in the HTTPS proxy's network namespace, so `https://localhost:8443` and its TLS name work unchanged. `scripts/bootstrap-integration.py` writes the sender token to `tmp/e01-integration/intake-sender/` and only its digest to `tmp/e01-integration/intake-api/`. `CLOUDOPS_LAB_PROJECT` selects a separate disposable project (default `cloudops-e01-https`).

```sh
LAB="docker compose -p ${CLOUDOPS_LAB_PROJECT:-cloudops-e01-https} -f compose.yaml -f compose.https.yaml -f compose.integration.yaml -f compose.alertmanager.yaml"
# after bootstrap, starting api/worker/https and copying the proxy CA (see operations guide)
$LAB up -d --wait alertmanager
uv run --project services/backend python scripts/probe-alert-intake.py --ca tmp/local-https-root.crt
```

The probe pins a v2 scope for `demo/checkout`, signs in a disposable Operator and injects alerts with `amtool`. Through the receipts API it checks a 401 with no receipt for a wrong credential, a UID-bound incident for a Deployment alert, a duplicate on repeat, the same UID through a Pod owner chain, rejection out of scope, signal-only handling of a resolved alert, a new incident for a new firing start, and receipts without token or annotation. Remove the disposable project with `$LAB down -v`.

`scripts/probe-e03-integration.py` is the bounded integrated E03 probe (repeat, concurrent and mixed-batch delivery, capacity fill, cancellation, worker recreation and automatic promotion). It runs only against a disposable `cloudops-*` project; `cloudops-local` and `cloudops-e01-https` are refused. API and worker must share the same effective J, D and `COLLECTOR_DELAY_SECONDS`, with J and D each between 2 and 100, and both queues must be empty. The opt-in `--replace-owned-checkout` deletes and recreates the project's `demo/checkout` Deployment (with UID/resource-version preconditions) and requires a seeded old-UID unknown execution that still holds its lock; the writer allowlist stays pinned to the old UID. If the probe cannot verify its recreated worker, inspect `worker_restore` in the receipt and start that worker manually.

Evidence: [sender receipt](../evidence/intake36-sender.json) (including API/worker restart with duplicates preserved), [browser receipt](../evidence/intake36-browser.json); integrated results in [the report](../report/results.md#feature-acceptance).

## Request admission

Admission turns an Operator request or an accepted alert into an incident and investigation Run under fixed capacity bounds ([#35](https://github.com/pho-veteran/cloudops-copilot/issues/35)). A stored request window does not prove that telemetry covers it.

### Request contract

Every new Run stores an immutable request:

| Field | Values |
|---|---|
| Question | Operator text; the incident title (`title_default`) for a three-field create; `automatic` for trusted intake; `not_captured` for Runs created before this contract |
| Window | Absolute UTC start/end plus its source: `preset_15`, `preset_30`, `preset_60`, `explicit`, `legacy_default`, `automatic_default`. Earlier Runs keep no window rather than an invented one |
| Origin | `operator` with the signed-in actor, or `alertmanager` with the server-configured source ID. HTTP callers cannot choose either |
| Queue reason | `capacity` while an accepted automatic Run waits for a dispatch slot |
| Outcome code | `operator_cancelled`, `incident_resolved`, `scope_retired` or `execution_blocking` when pending work is cancelled |

- Presets are 15, 30 or 60 minutes (default 30). The server resolves them once, at first admission, using database time.
- An explicit window needs timezone-aware timestamps, spans 1 to 60 minutes and cannot end in the future. Invalid windows return `422 invalid_window` and admit nothing.

`POST /api/incidents` still accepts `workload_id`, `title` and an optional `description`; such a request gets the title as its question and a labeled 30-minute default window. `POST /api/incidents/{id}/runs` requires `{workload_id, reason, window}`. The `workload_id` must be the incident's own workload (`409 target_mismatch`), and a resolved incident must be reopened first (`409 incident_resolved`). An empty body only replays an already committed admission; a new empty body returns `422 run_reason_required`.

### Retries and idempotency

The idempotency key is scoped to the actor. The same key with the same input returns the original incident/Run IDs, window and the Run's current state, even if capacity or scope changed. The same key with different input returns `409 idempotency_conflict`.

Requests committed before the request contract keep their original signature; the legacy three-field create and the empty-body Run replay byte-for-byte. New requests use a versioned canonical signature, and an explicit window is hashed in UTC, so the same instant written with another offset is the same request. The web app keeps a pending key across dialog close and remount after an uncertain network failure, and discards it after a definite answer or a session change.

### Capacity

| Bound | Meaning | Configuration |
|---|---|---|
| J | Queued or running Jobs of every kind (collection, recovery, reports) | Shared `queue_limit` setting, default 100 |
| D | Accepted automatic Runs waiting with `queue_reason=capacity` | `DEFERRED_RUN_LIMIT`, integer 1–1000, default 100; API and worker refuse to start with another value |

- Manual admission with J full returns `409 queue_full`. Manual work is never deferred.
- Automatic admission (`admit_automatic`, used by [Alertmanager intake](#alertmanager-intake)) with J full and D available saves the incident and one `queued/capacity` Run without a Job. With both full it returns `503 capacity_exhausted` and saves nothing. The caller's `lookup` runs before any capacity check, so an accepted delivery always replays its original IDs.
- Each worker cycle promotes up to five deferred Runs, oldest first, before claiming work. Promotion rechecks the incident, workload scope and recovery executions, invalidates draft plans and creates exactly one Job. Deferred Runs are persisted, so promotion survives restarts. There is no fairness guarantee against a continuous stream of other admissions.

### Cancellation, resolution and claims

- **Cancel:** an Operator can cancel a `queued` Run, deferred or waiting for a worker. The Run becomes `cancelled`, its Job is retired without an attempt, and a `run_cancelled` activity records the actor and optional reason. Cancelling again returns the same Run. Other states follow the [cancellation boundaries](#cancellation-boundaries).
- **Resolve:** resolution cancels queued Runs, and `analyzing` or `waiting_for_quota` Runs whose `provider_call` is `none` (`incident_resolved`), in the same transaction as the saved snapshot. A Run already collecting may finish and store its evidence; it never reopens the incident or schedules more work.
- **Claim:** before each attempt, including a reclaim after lease expiry, the worker rechecks eligibility. A cancelled Run, a resolved incident, a retired workload identity or a blocking execution retires the Job without an attempt. Collector callbacks never change a cancelled Run.
- **Plans:** a draft plan proposed while a Run waits is invalidated at promotion; one proposed after the Job exists is invalidated at claim. Approval returns `409 run_active` while the incident has a queued or collecting Run, before the review receipt is consumed.

Execution states are classified in `features/recovery/classification.py`. `queued`, `executing` and declared future active states block new Runs, promotion, claims and resolution. An unrecognized state also blocks. A terminal unknown outcome allows a read-only investigation and keeps its target lock.

### Admission lock order

Admission and promotion serialize on one advisory lock. Cancellation and resolution lock the Incident, then its Runs, and retire a Job only with `SKIP LOCKED`; draft-plan invalidation follows the Run locks. A claimer locks the Job, then the Run. Cancellation therefore never waits for a claimer; the claimer sees the cancelled Run afterwards and retires the Job.

Approval performs live probes before taking admission or row locks, then rechecks fresh persisted state in its commit transaction. Legacy recovery proposal and read probes still hold Incident/Workload row locks during bounded live reads, so an attach waiting for those rows can indirectly hold the admission lock. This E07 contention is not a throughput or lock-free guarantee. The full order is in `features/incidents/coordination.py`.

### Configuration and operation

Set `DEFERRED_RUN_LIMIT` identically on API and worker. `COLLECTOR_DELAY_SECONDS` (0–300, default 2) delays the development collector.

Migration `0006_incident_requests` is additive and keeps all IDs, human text, evidence, resolution snapshots and admission hashes. A partial unique index enforces at most one queued or collecting Run per incident; the upgrade stops without changes if existing data violates it. A downgrade refuses to run when automatic origins, deferred Runs or cancelled Runs/Jobs exist (restore a pre-0006 backup instead), and drops request questions and windows saved after the upgrade.

## Kubernetes evidence

The optional `live_kubernetes` provider collects fresh Run-bound state, related events, current and previous logs and, when enabled, ConfigMap metadata. It uses the `standard_v1` slots, the checkpointed worker flow, evidence retention and exact historical source routes. Collection finishes as `insufficient_evidence` / `analysis_unavailable`; it produces no RCA and authorizes no recovery.

### Reader and permissions

The provider uses only the deployment-owned `KUBE_READ_CONFIG` JSON (`server` as one fixed HTTPS origin, `ca_data` as base64 PEM CA, `token` as a reader service-account token), with verified TLS, GET requests, no environment proxy and no redirects. It never uses an executor client, and the user question never chooses a path, selector or destination. Allowed cluster/namespace/Deployment identities come from [workload scope](#workload-scope).

The reader needs namespace-scoped `get/list` on Deployments, ReplicaSets, Pods and events, plus `get pods/log`. It needs no Secret, mutation or exec permission. The `pods/log get` grant can also authorize streaming; `follow=false` is enforced by the client, not RBAC.

### Scope, content and bounds

- The Deployment UID is verified before and after each source. Membership requires a unique controlling `apps/v1` Deployment → ReplicaSet → Pod UID chain in the configured namespace. Noncontroller, ambiguous and foreign references cannot establish it.
- Each log read is bracketed by the exact Pod name/UID/controller proof. A same-name Pod or Deployment replacement returns `identity_changed`, and no replacement content is published under the old UID.
- Stored state includes safe desired-template image/resource fields, revision identifiers and regular/init container state. Raw environment values, arbitrary labels and annotations, ConfigMap data and Secret contents are excluded.
- Logs request `timestamps=true`, `sinceTime`, `follow=false`, at most 200 tail lines and 32 KiB. Current/previous identity, container kind and redaction/truncation stay visible. Retained timestamps decide whether output extends past the captured end; collection time alone does not imply late output.
- One cancellable wall-clock deadline covers the whole source, including body streaming and final identity checks. The shared 5-second source share, 90-second attempt, response-byte, 10-Pod/20-container, 100-event and per-source storage limits apply. Pagination and producer cutoffs publish `partial/truncated` rather than claiming complete coverage. Selection uses stable UID/container order.
- `kubernetes.logs.previous` is the one exception to the 5-second share ([#172](https://github.com/pho-veteran/cloudops-copilot/pull/172)). A restarted container's previous log is readable only while its restarted instance exists. When the first previous-log read returns not ready, the adapter re-reads the scoped Pod every 2 seconds and reads the log again only when the container is running with a restart count above zero. The wait window is at most 90 seconds and keeps 15 seconds of the source's 110-second budget for the closing scoped reads. The shared 90-second collection deadline moves forward by the window time used, so other sources keep their budget. Once the wait starts, each attempt (time, elapsed milliseconds, container state, restart count, outcome) goes into the container's `attempts` entry of the stored payload and into the worker log; the log is the only record when the source ends unavailable, because an unavailable source stores no payload. A window that ends without a readable log leaves the gap as before.

### Coverage rules

A proven never-started, never-restarted container can make its log requirement `not_applicable`. A restarted container with missing previous logs remains a gap after the bounded previous-log wait, mixed successful and missing applicable reads are partial, and truncated required logs keep crash/OOM packs partial. Successful empty events describe the matching retained response, not historical absence. A legacy Run without a captured window yields `not_captured` with no live request.

### Optional ConfigMap metadata

Disabled by default. When enabled, the provider follows only declared workload-template references, requests `PartialObjectMetadata` and rejects unsupported or full-object responses. It never falls back to reading `data`/`binaryData`. Kubernetes RBAC cannot enforce metadata-only negotiation: a ConfigMap `get` grant authorizes the whole object, so metadata-only behavior is enforced by this client. No Secret grant or read is added.

### Inspecting stored evidence

In **Evidence**, a Kubernetes source shows the original UID, captured window, time relation, coverage, digest and retention. The bounded JSON keeps state, event and log context and the original log language after redaction. A capped log states that only a bounded tail is retained. Source selection keeps exact Run and evidence IDs across keyboard activation, reload and back. Viewers can inspect and export the same records.

### Configuration and operation

| Setting | Meaning |
|---|---|
| `COLLECTION_SOURCE_MODE` | `development_fixture` (Compose default), `live_kubernetes`, `prometheus`, `live_kubernetes,prometheus` or `none`; unset outside Compose means `none` (no adapters). Set on API and worker. The fixture cannot be combined with live providers. In Kubernetes-only mode, Prometheus slots stay explicit missing traffic coverage |
| `KUBE_READ_CONFIG` | Reader JSON (`server`, `ca_data`, `token`) |
| `KUBE_CONFIGMAP_ENABLED=1` | Enables ConfigMap metadata; also grant the reader `get` on the allowed referenced ConfigMap names. Compose forwards it to API and worker |

The lab reader Role in `config/lab/workload.yaml` includes `get pods/log`. `config/lab/kubernetes-incident-families.yaml` adds CrashLoop, OOM, Pending and ImagePull examples, and `config/lab/kubernetes-log-cap.yaml` adds a bounded noisy workload. Add their names to the scope and run `sync-workloads` before creating incidents. Apply these fixtures only to an owned disposable cluster.

Evidence: [acceptance receipt](../evidence/kubernetes47/acceptance.json).

## Prometheus metrics

The metric producer reads six fixed Prometheus query slots for the Run's exact workload, stores bounded evidence under the normal retention rules, and renders a chart, an accessible table and persisted timeline markers ([#48](https://github.com/pho-veteran/cloudops-copilot/issues/48)). With the default `development_fixture` mode, no Prometheus endpoint is contacted. Query templates and label bindings are deployment configuration, not user input.

### Read configuration

`PROMETHEUS_READ_CONFIG` names a read-only JSON file:

```json
{
  "schema": "PrometheusReadConfig/v1",
  "endpoint_id": "lab-prometheus",
  "producer_version": "prometheus/v3.5.0",
  "server": "https://prometheus.example:8443/prometheus",
  "ca_data": "<base64 PEM>",
  "token": "<optional bearer token>",
  "step_seconds": 30,
  "binding": {
    "deployment_uid_label": "deployment_uid",
    "namespace_label": "namespace"
  },
  "queries": {
    "request_rate": {"query": "sum by (namespace, deployment_uid) (rate(...))", "unit": "requests/s"},
    "error_ratio": {"query": "sum by (namespace, deployment_uid) (...)", "unit": "ratio"},
    "p95_latency": {"query": "histogram_quantile(...) with namespace/deployment_uid", "unit": "seconds"},
    "memory_working_set": {"query": "sum by (namespace, deployment_uid) (...)", "unit": "bytes"},
    "memory_limit": {"query": "sum by (namespace, deployment_uid) (...)", "unit": "bytes"},
    "restarts": {"query": "sum by (namespace, deployment_uid) (increase(...))", "unit": "count"}
  }
}
```

- `server` is one fixed HTTPS URL with an optional path prefix. Credentials in the URL, queries, fragments, backslashes and percent escapes are rejected. `step_seconds` is 30–300.
- Each of the six templates must bind both `{{namespace}}` and `{{workload_uid}}`; values are escaped before substitution. Every query must keep the binding labels in its returned series (for example `sum by (namespace, deployment_uid)`). An aggregation that drops them fails as unproven ownership.
- With Prometheus selected, the API starts with a missing or invalid configuration, keeps saved reads available and reports the source as unconfigured in Connections. The worker and source checks require a valid configuration before any read.

The client uses verified TLS from `ca_data`, no environment proxy, no redirects and a single connection. Each read has a timeout covering connection, headers and a slow body, a 2 MiB response cap and a 5-second share of the attempt deadline. Provider warnings are recorded as a count, never verbatim. Tokens, CA material and response bodies are never logged or stored.

### Binding and series identity

Every returned series must carry the configured UID label equal to the Run's immutable workload UID and the namespace label equal to the Run's namespace. Unmatched series are dropped, so a same-name Deployment replacement cannot align old series to the new UID. The label proof is stable across Pod churn and does not need a current Pod list.

A stored series has `uid`, `name`, `namespace`, `workload_uid`, `pod`, `container`, `unit` and `samples` as `[unix_seconds, value]` pairs.

- `uid` is the semantic series identity; arbitrary label values appear only through this digest.
- `name` is the retained `__name__` when present. Aggregation drops `__name__`, so the provider stores the configured query name (for example `Request rate`) rather than inventing a metric name.
- At most 25 series per query, in canonical `uid` order, and at most 20,000 samples per Run. The Kubernetes 10-Pod/20-container budget does not apply to series.
- Missing values are not zero. Non-finite or malformed entries are omitted and counted in `query_metadata.warnings`; `NaN`/`Inf` never become a point or a zero.

Each metric source also stores query metadata: `query_id` (for example `request_rate`), `query_version` `standard_v1`, `binding_version` `uid_label_v1`, `producer_version`, the `query` template and `resolved_query`, the UTC `window`, `step`, `unit`, sanitized `warnings`, and `source_identity` (`endpoint_id`, `cluster_id`, `namespace`, `workload_uid`). Evidence storage applies whitelisting, credential redaction, deterministic truncation, the 256 KiB per-slot allocation and canonical SHA-256.

### Coverage

| Situation | Coverage | Reasons |
|---|---|---|
| Finite samples, matching binding, no truncation | `available` | none |
| Some finite samples with step/boundary gaps, non-finite values or truncation; or valid and invalid series together | `partial` | `no_samples`, `truncated`, `stale` |
| Matching series but no finite samples | `unavailable` | `no_samples` |
| No series matches the configured identity | `unavailable` | `ownership_unproven` |
| Provider denied the read | `unavailable` | `forbidden` |
| Total deadline exceeded | `unavailable` | `timeout` |
| Provider, transport or JSON failure | `unavailable` | `source_unavailable` |
| Response exceeded the byte cap | `unavailable` | `truncated` |
| Run window was not captured | `unavailable` | `not_captured` |

The traffic pack requires `request_rate`, `error_ratio` and `p95_latency`. When those three are available, the pack can be `available` even while Kubernetes state, events or logs are missing. Other packs keep their missing required sources. No pack result is an RCA or a recovery authorization.

### Metric UI

For `series` evidence, the panel shows a bounded SVG chart, a series selector, an accessible sample table, query metadata and the timeline instead of raw JSON. An empty series prints “No finite samples were returned … Missing data is not zero”, and `ownership_unproven` is shown explicitly. The chart splits at missing query steps instead of interpolating, and isolated finite samples stay visible. Chart and table use browser-local time labels. Metadata and the timeline stay readable when payload content is unavailable or expired. The plot keeps a minimum width inside its own horizontally scrollable, keyboard-focusable region.

### Timeline

`GET /api/incidents/{incident_id}/runs/{run_id}/timeline` (operation `get_run_timeline`) returns at most 500 persisted markers in at most 128 KiB:

- the Run's captured window start and end;
- `WorkloadObservation.observed_at` markers with health, coverage and generation (rollout observation time, not a claimed deployment moment);
- incident activity with its recorded time and a bounded text excerpt;
- execution creation and finish times with execution/plan IDs and state.

Markers sort by time, kind and ID. Per-source, total-count and byte cutoffs set `truncated`, which the UI shows; execution timestamps are filtered to the window before the source limit. A missing window returns no markers and an explicit limitation. Alignment is correlation only. The endpoint authorizes the exact incident and Run, reads only PostgreSQL, never calls a provider and changes nothing. Both roles may read it.

### Metric bounds

Six slots, a 30-second default step, at most 25 series per slot, 2 MiB per response, a 5-second read share and a 90-second attempt deadline. The 20,000-sample and 8 MiB Run envelope limits stay authoritative. There is no migration, new table or background worker. Provider reads happen outside database transactions; publication stays inside the fenced checkpoint and finish transactions ([collection checkpoints](#collection-checkpoints)).

### Configuration and operation

| Setting | Meaning |
|---|---|
| `COLLECTION_SOURCE_MODE` | Include `prometheus` to install the adapter |
| `PROMETHEUS_READ_CONFIG` | `PrometheusReadConfig/v1` JSON above |

### Prometheus local lab

`compose.metrics.yaml` is an optional overlay on the disposable E01 lab. It adds a labeled metrics fixture (a lab source, not an application exporter, whose series carry the configured Deployment UID and namespace), the Prometheus scrape target and the Caddy `/prometheus/*` TLS route. Start the TLS proxy first so `scripts/bootstrap-metrics.py` can write the CA and read config before API and worker start; [operations](../operations.md) has the full sequence.

```sh
LAB="docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml -f compose.metrics.yaml"
$LAB up -d --build --wait --wait-timeout 240 --no-deps https prometheus metrics-fixture
uv run --project services/backend python scripts/bootstrap-metrics.py
$LAB up -d --build --wait --wait-timeout 240 api worker
METRICS_FIXTURE_MODE=finite|empty|nonfinite|gapped $LAB up -d metrics-fixture
printf '%s\n%s\n' "$OPERATOR_PASSWORD" "$VIEWER_PASSWORD" |
  uv run --project services/backend python scripts/probe-metrics.py \
    --ca tmp/e01-integration/prometheus/ca.crt --password-stdin
```

`finite` exposes all six sources, `empty` none, `nonfinite` emits `NaN`, and `gapped` intermittently omits series. After switching mode, restart `metrics-fixture`, create a new Run and pass the same mode to `probe-metrics.py --expect` (default `finite`). To isolate a mode, use `probe-metrics.py --window-minutes 1` and wait for the window to fill; Prometheus lookback can retain a recent sample when a scrape is omitted. The probe creates one incident and Run through the real API and worker, checks the six sources, metadata, timeline, Viewer reads and optional API/worker restart with unchanged evidence IDs and digests, and writes `tmp/prometheus48-receipt.json`.

### Real telemetry in the retained lab

The retained lab (`compose.lab.yaml` with `prometheus-real.yaml`) uses real telemetry and must not be combined with `compose.metrics.yaml`.

- The sample app exposes HTTP counters and duration buckets; a finite load driver requests `/work`, and Prometheus derives rate, error ratio and p95. Zero traffic can produce unavailable ratios and quantiles, never fabricated zero latency. Setup stamps the actual Deployment UID with conditional patches, and per-Pod discovery keeps namespace, Deployment UID, Pod UID and container at scrape time.
- Resource rules join on Pod UID, namespace and Pod name and record the Deployment UID at evaluation time, so an old same-name Pod's cAdvisor samples cannot attach to its replacement. If the cAdvisor `id` cannot prove Pod UID, resource samples are dropped and verification fails.
- Kubelet scrapes require the cluster CA, serving-name validation and a separate ServiceAccount with only the named node's `nodes/metrics` permission. There is no `nodes/proxy`, Secret read, insecure TLS or product-reader expansion.
- `verify` runs promtool configuration and rule checks with the pinned Prometheus image (including rejection of a reused Pod name with a different UID), target health and finite samples for both workloads. Measured errors flow through Prometheus rules → Alertmanager → authenticated HTTPS intake; intake receipts, not the rule file, prove delivery.
- Prometheus uses a persistent volume, 48-hour retention and a 2 GB block target plus WAL/head/compaction space. KRR stays on demand. Elapsed time, point count or a successful KRR exit does not qualify recommendations.

Evidence: [acceptance](../evidence/prometheus48/acceptance.json), [browser acceptance](../evidence/prometheus48/browser-acceptance.json), [API](../evidence/prometheus48/api.json), [empty](../evidence/prometheus48/empty.json), [non-finite](../evidence/prometheus48/nonfinite.json), [gapped](../evidence/prometheus48/gapped.json). Denied, timeout and oversized cases used a controlled transport; finite, empty, gapped and non-finite data used the real Prometheus query path against the labeled fixture, which is not a qualified production telemetry installation.

## Collection checkpoints and job dispatch

Collection commits each source as a durable checkpoint, and every background job class waits for a trusted dispatch permit stored outside PostgreSQL ([#46](https://github.com/pho-veteran/cloudops-copilot/issues/46)).

### Collection checkpoints

A `development_collection_v1` attempt reads its configured sources one at a time in canonical sorted source-key order. After each read, one short PostgreSQL transaction commits the evidence row with a `collect_source:<source_key>` checkpoint. The transaction requires the attempt's current lease token, an unexpired lease and the permit generation that admitted the claim. A final `finalize_collection` stage, inside the fenced finish transaction, records `source_not_configured` for slots without an installed adapter, derives pack coverage, replaces latest-useful pins and completes the Run.

- **Takeover:** after a worker dies, the next claim reuses committed sources without calling their adapters again. Run ID, evidence IDs and hashes do not change. The Run shows how many sources an attempt saved and reused.
- **Budget:** a job has at most three attempts. A transient source failure before the last attempt fails that attempt, and the next attempt resumes at the failed source. Source retries consume the same budget; adapters do no nested retries. On the last attempt a still-failing read is stored as unavailable (`timeout` or `source_unavailable`).
- **Fencing:** an expired, superseded or permit-retired attempt cannot checkpoint, finalize or overwrite committed evidence. When lease renewal fails, the worker stops at the next boundary, before another external call.
- **Cross-source bounds:** the Run-wide 10-Pod, 20-container and 20,000-sample budgets carry between checkpoints as digests. Batch and checkpointed publication both allocate in sorted source-key order, independent of adapter registration order, and takeover preserves that order, its payloads, hashes and coverage.
- **Failure:** when the attempt budget is exhausted, the Run ends `failed` / `collection_failed`. Committed sources stay readable, pack coverage stays unrecorded and an earlier Run's latest-useful pin is kept. A new investigation is needed to collect again.

Migration `0009_job_checkpoints` adds `job_checkpoints`, permit evidence on `job_attempts` and `investigation_runs.provider_call`. A job running during the upgrade has no checkpoints and collects from the start. Downgrade refuses to discard checkpoints.

### Cancellation boundaries

`POST /api/incidents/{incident_id}/runs/{run_id}/cancel` and `RunView.cancel` share one rule:

| Run state | Result |
| --- | --- |
| `queued` (including a retry after earlier work) | Cancelled; no new attempt; recorded work stays in history |
| `waiting_for_quota` or `analyzing` with `provider_call = none` | Cancelled before any provider call |
| `waiting_for_quota` or `analyzing` with a call in flight or no declared boundary | `409 run_not_cancellable`: "A provider call is already in flight; it cannot be withdrawn." |
| `collecting` | `409`: collection already started; committed sources remain |
| Finished | `409`: already finished |
| `cancelled` | Returns the same Run |

Resolving an incident cancels queued Runs and `analyzing` or `waiting_for_quota` Runs with `provider_call = none`; a collecting Run may finish.

### DispatchPermit/v1

`JOB_DISPATCH_ROOT` holds `permit.json`, `permit.lock` and an append-only `audit.jsonl`. Compose mounts the `job_dispatch` volume at `/run/cloudops-job-permit`, read-only for `api` and `worker` and writable only for the profile-gated `dispatch-admin` service, which has no database URL or writer credential.

```json
{
  "schema": "DispatchPermit/v1",
  "authority_id": "<uuid assigned at bootstrap>",
  "generation": 1,
  "mode": "normal",
  "allowed_job_kinds": ["analysis", "collection", "recommendation", "recovery_execution"],
  "valid_until": "<UTC time>",
  "issued_at": "<UTC time>",
  "operation": "bootstrap"
}
```

`allowed_job_kinds` lists permit classes. The trusted mapping in `entrypoints/dispatch.py` sends `diagnosis_analysis_v1` and `diagnosis_probe_v1` → `analysis`; `development_collection_v1`, `recovery_reconciliation_v1` and `recovery_verification_v1` → `collection`; `recommendation_report_v1` → `recommendation`; and `recovery_execution_v1` → `recovery_execution`. Any other kind is never claimed.

Dispatch is denied with a visible reason when the permit is missing (`permit_missing`), unreadable or malformed (`permit_invalid`), expired or older than a generation the reader already saw (`permit_stale`), in recovery mode (`recovery_mode`), or does not list the job's class (`class_denied`). Database rows record which authority and generation admitted an attempt, but no database value grants permission.

Checks run before deferred-Run promotion, inside each claim transaction, at each checkpoint and at final publication. Immediately before each source read, prepared KRR request or executor dispatch, a short call-start admission transaction holds the shared host permit lock and checks the live job token, unexpired lease and admitting generation. That admission is the linearization point: recovery ordered first denies the call; admission ordered first may leave work in flight. Recovery does not abort already-admitted network calls, but their late results cannot publish under a retired generation. The executor's own recovery mode, target epoch and final write check remain the authority for Kubernetes writes; executor target quarantine does not block collection or reports in normal mode.

### Trusted administration

The CLI runs as an allowlisted OS account (`JOB_DISPATCH_ADMIN_UIDS`, default `0`) that owns `JOB_DISPATCH_ROOT`, which must not be group- or world-writable. It refuses to run on Windows. Every change takes the exclusive file lock, writes the new permit with fsync and atomic replace, and appends an audit line.

```sh
compose="docker compose"   # add -p/-f options for a lab project
$compose run --rm dispatch-admin status
# Fresh install only: refuses when any earlier permit or audit exists.
$compose run --rm dispatch-admin bootstrap --fresh-install --reason "Fresh install" --evidence "<ticket or runbook>"
$compose run --rm dispatch-admin enter-recovery --reason "..." --evidence "..."
$compose run --rm dispatch-admin resume --class collection --reason "..." --evidence "..."
$compose run --rm dispatch-admin exit-recovery --reason "..." --evidence "..."
$compose run --rm dispatch-admin renew --days 30 --reason "..." --evidence "..."
```

| Operation | Effect | Generation |
| --- | --- | --- |
| `bootstrap --fresh-install` | Normal mode, every class; validity `--days` (default 30, at most 365). Never reads PostgreSQL; never inferred from restored rows | 1 |
| `enter-recovery` | Deny every class; waits for in-progress claim, checkpoint and call-start admission boundaries, not for admitted network calls | +1 |
| `resume --class <class>` | Allow one more class while in recovery mode | +1 |
| `exit-recovery` | Normal mode, every class | +1 |
| `renew --days N` | Set validity to N days from now (default 30, at most 365); in-flight attempts stay publishable | unchanged |

The three mode changes also extend validity to at least 30 days from now. `status` prints the permit, the current denial, the days remaining (`renewal_due` below 7 days) and the latest 25 audit entries. A collector-only installation needs only the bootstrap and never needs executor or writer credentials. Labs without a permit are upgraded by the same bootstrap; `scripts/bootstrap-integration.py` issues it once for the K3s lab.

### Supported restore order

1. `dispatch-admin enter-recovery`, so no class can be promoted, claimed or published.
2. When the executor is configured, its trusted `maintenance enter_recovery` for every target. New approvals then fail with `recovery_mode`.
3. Restore PostgreSQL by the supported procedure (see [operations](../operations.md)).
4. Resume classes explicitly with `dispatch-admin resume --class ...`. A write additionally needs the executor's `enable_target` and `exit_recovery_mode`; restored approvals reach the executor with a retired epoch and are refused.

This is a host trust boundary for the supported procedure. It does not detect an unannounced database rollback outside that procedure.

### Dispatch lock order and limits

- Host shared permit lock first, then one short PostgreSQL transaction (promotion, claim, call-start admission, checkpoint or finish). The host lock is never requested while a database lock is held, and neither lock spans a network call.
- Inside PostgreSQL, claim, checkpoint and finish lock Job → Incident → Run → Evidence. Cancel and resolve lock Incident → Run and skip a locked Job, so they never wait for a claimer.
- Every container in the local image runs as root, so write isolation comes from the read-only mounts. Never mount the volume writable into `api`, `worker` or test services.
- An attempt fenced by a generation change still counts toward the job's three attempts.
- POSIX hosts use shared/exclusive `flock`. Windows development hosts use a stricter exclusive byte-range lock for readers too; deployments run on Linux.

### Configuration and operation

| Setting | Meaning |
|---|---|
| `JOB_DISPATCH_ROOT` | Permit directory (`/run/cloudops-job-permit` in Compose) |
| `JOB_DISPATCH_ADMIN_UIDS` | OS UIDs allowed to run `dispatch-admin` (default `0`) |

Renew the permit before it expires; `status` reports `renewal_due` below 7 days. In an owned lab, fresh worker processes reused three committed sources with unchanged IDs and digests after process loss and finished all twelve catalog slots on attempt two. Recovery ordered before call-start admission made zero adapter calls, and a call admitted before recovery returned but could not publish. These checks used registered source/gateway contract fixtures, not live sources or a production restore. Receipts: [API](../evidence/job-dispatch/api.json), [browser](../evidence/job-dispatch/browser.json), [resumed view at 320px](../evidence/job-dispatch/resumed-checkpoint-320-dark.png).

## Run comparison and citations

Two stored Runs can be compared source by source, and any retained item can be cited by an exact locator ([#49](https://github.com/pho-veteran/cloudops-copilot/issues/49)). Viewing or comparing never starts collection, calls a provider, creates a pin, extends retention or authorizes recovery. No result is labeled RCA.

### Workspace behavior

In **Compare runs**, the reader picks both incident and Run IDs; IDs from older history pages work without loading earlier pages, and the simulation's comparison view is separate. Selection is explicit: a newer, failed or cancelled Run never replaces a chosen side, and failed or incomplete Runs still expose committed retained evidence. The source list keeps original coverage and content status with evidence IDs, hashes and reasons. **Show differences only** hides unchanged rows but keeps unavailable states. **Swap left and right** keeps the source and filter and reverses added/removed. An exact left or right evidence target opens its source metadata, retained content and focused citation region, with a return link (or browser Back). **Export loaded comparison** downloads JSON for the current page only, states that scope and includes a continuation cursor; it is separate from the immutable incident handoff export.

### Comparison and citation API

All routes require a session; Operator and Viewer can read them. Authentication failure is 401 and wrong incident/Run/evidence scope is 404.

| Operation | Route |
| --- | --- |
| `compare_runs` | `GET /api/incidents/{incident_id}/runs/{run_id}/compare` |
| `list_citation_targets` | `GET /api/incidents/{incident_id}/runs/{run_id}/evidence/{evidence_id}/citation-targets` |
| `resolve_citation` | `GET /api/incidents/{incident_id}/runs/{run_id}/evidence/{evidence_id}/citation` |

- Comparison requires `right_incident_id` and `right_run_id`, and checks both sides before returning either identity. Both roles can currently read all incidents; the two scoped checks keep a seam for future authorization, not a tenant model.
- Without source parameters the response is metadata-only. Semantic details need both `source_key` and `catalog_version`. Optional `changed_only`, typed `difference_status`, `limit` (1–100, default 50) and `cursor` apply to detail rows. A nonexistent source is 404. Catalog and payload versions are never silently merged.
- The `Compare/v1` response has explicit side identities, questions, windows and states, sorted source metadata, semantic rows with exact `CitationRef` values, reasons and a continuation cursor.
- A same-name replacement in the same cluster and namespace returns `identity_relation=replacement`, `status=not_comparable` and no value alignment. Unrelated pairs are 422. Retired workload history stays readable.

`CitationRef`:

```json
{
  "run_id": "<uuid>",
  "evidence_id": "<uuid>",
  "locator": {"kind": "field", "key": "v1_<64 lowercase hex digits>"}
}
```

Omitting the locator resolves source metadata, including an expiry tombstone. An exact target supplies `locator_kind` and `locator_key` together. Listing accepts optional `kind` and the same 1–100 paging bound. Exact content uses the lazy evidence-content route.

| State | Result |
| --- | --- |
| Wrong reference or exact target absent | 404; never switches to the latest or nearest match |
| Payload expired or purged | 410 for target and content reads; metadata and digest stay readable |
| Source content unavailable | 409 |
| Unsupported projection or ambiguous target identity | 409 with a sanitized reason |
| Incomplete or invalid locator, source pair or cursor | 422 |
| Cursor's stored comparison context changed | 409; reload the page |
| Serialized response over the hard cap | 413; use the individual source reads |

### Semantic identities

`locator_v1` is a deterministic read projection of the already redacted persisted payload; it never rewrites payloads or hashes. Keys encode kind plus semantic identity through SHA-256 and are scoped by evidence ID, so URLs carry no log text or sample values. Keys are not array indexes, JSONPath, file paths or external destinations.

| Kind | Identity |
|---|---|
| State fields | Semantic object path, Pod UID, container context, condition type; anonymous objects use a content identity |
| Events | Event UID when captured, otherwise canonical retained-content identity |
| Logs | Pod UID, container, current/previous context, captured timestamp and retained segment digest. Nested container wrappers pass their Pod/container context to log children; an absent Pod UID is never invented. A segment is not a raw line number |
| Series and samples | Canonical series context, labels and units; samples add a normalized timestamp. No interpolation or gap filling |

- Finite numeric sample values compare by numeric meaning (`1`, `1.0` and `"1.0"` are equal), including in duplicate-identity checks; previews and stored bytes keep the original representation. Ordinary state strings are not coerced.
- Identical duplicate identities are grouped with occurrence counts. Conflicting duplicates are marked ambiguous and link to the original source instead of resolving to one target.
- Sources sort by source key then catalog version; rows sort by kind and semantic identity.
- Added/removed means membership in the retained snapshots. Partial coverage cannot establish absence; gaps show unavailable states instead of zero or removal.

### Compatibility rules

Numeric sample comparison needs the same workload UUID and UID, a supported payload version, compatible windows and query metadata, known query, version, units, step and source identity, and complete coverage. Missing units or provenance, conflicting sample identities, incompatible context or an inconsistent embedded Deployment UID make values not comparable; windows stay visible. Correlation is never presented as causality.

Unknown historical versions keep metadata and original content when available. Known legacy fixture payloads are read through their declared version, and a legacy catalog is never aligned with a standard catalog because a source key matches. Legacy coverage shows as **Not captured (legacy)** regardless of content availability.

### Bounds and consistency

- No new tables, migrations, job kind, worker or diff cache. Existing pins and retention maintenance stay authoritative.
- Each request runs in its own read-only repeatable-read transaction, separate from session authentication. Summary reads leave payloads unloaded; detail reads load at most one source per side. No transaction spans a provider call or user interaction.
- Detail and target pages have a 128 KiB item budget besides the row count. Value previews stay under 1 KiB of UTF-8, labels under 240 characters, and the serialized response has a hard 256 KiB cap. Projection stays within the 20,000-sample Run ceiling; there is no pairwise sample product or unbounded string diff.
- Cursors are untrusted paging hints bound to exact IDs, source and catalog, filter, projection version and a stored context signature. Authorization repeats on every request. A source-set, pin or availability change can invalidate a cursor. An in-progress Run is a committed snapshot at read time.

The [mechanical benchmark](../evidence/comparison49/bounds.json) (25 series and 20,000 samples per side) measures Python time and traced memory, not live HTTP latency or capacity.

### Client state and handoffs

Protected comparison data is cleared at the session boundary and never stored in localStorage. URLs keep validated IDs, source, filter and opaque locator keys across reload and re-login. Changing the comparison source or filter clears the locator; selecting another evidence source keeps the comparison return context without reusing the old target. The difference-status filter is kept in the URL, and changing it clears the differences-only toggle. Duplicate or incomplete parameters are rejected by the route parser.

The handoff panel reads references from structured snapshot metadata and never parses rendered Markdown for navigation. A saved reference keeps its resolution ID and exact historical Run and evidence IDs. Missing legacy metadata stays not captured and is not backfilled from the newest Run. Saved snapshot JSON, frozen Markdown bytes and pin ownership are unchanged.

### Configuration and operation

No configuration is needed. `scripts/benchmark-comparison.py` reproduces the mechanical benchmark. `scripts/probe-comparison.py` makes read-only HTTP checks against existing loopback lab records (retained content hashes, exact citation resolution, wrong-scope denial, response bounds, optional saved report hash); it reads the password from stdin, never seeds data or calls a live source, and `--compare-with <before.json>` checks a post-restart run against an earlier receipt. The focused tests are `tests_unit/test_citation_projection.py`, `tests_unit/test_semantic_comparison.py`, `tests/test_run_comparison.py` and `tests/test_permissions.py` under `services/backend`.

Acceptance used DB-seeded persisted contract fixtures for Kubernetes, event, log and series shapes, not live collectors. Evidence: [before](../evidence/comparison49/before-restart.json) and [after](../evidence/comparison49/after-restart.json) restart, [validation](../evidence/comparison49/validation.json), [cleanup](../evidence/comparison49/cleanup.json).
