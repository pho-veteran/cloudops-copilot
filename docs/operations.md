# Operations guide

This guide covers running, checking, releasing and restoring CloudOps Copilot: the local application, its HTTPS path, the local K3s integration labs, the triage demo, the pinned release package and backup/restore. The [root README](../README.md) has the quick start (`.env`, first start, dispatch permit, accounts) and the first interactive journey; this guide does not repeat them. Design and contracts live in [system design](system-design/README.md); the REST conventions and error codes are in [interfaces](system-design/interfaces.md#rest-api-conventions).

## Audience and availability

Operators use this guide to run and restore an installation. Contributors use it for checks and local verification. Deployment-root steps (dispatch permit, executor maintenance, restore cleanup, evidence purge) run on the host; no application role can perform them.

| Label | Meaning |
| --- | --- |
| Default | Present in `docker compose up` with the committed `.env.example`. |
| Opt-in | Requires trusted configuration or an extra Compose overlay. |
| Lab-only | Runs only inside an owned local or disposable lab project. |
| Fixture-only | Labeled synthetic data; never a live observation, diagnosis or execution proof. |
| Simulation-only | `?simulation=1` localStorage story; never promoted into API results. |

What each surface provides:

| Surface | Availability |
| --- | --- |
| Web/API/worker/PostgreSQL, accounts, incidents, Runs, handoff | Default |
| `development_fixture` investigation adapter | Default in Compose and `.env.example`; fixture-only |
| `live_kubernetes` and `prometheus` evidence providers | Opt-in (trusted read configuration) |
| Workload observer, Alertmanager intake | Opt-in |
| Bounded diagnosis | Opt-in; requires a matching trusted quality qualification. Default is network-free and unconfigured |
| Scale/restore/memory execution, maintenance | Lab-only isolated executor; qualified verification is opt-in |
| KRR resource reports | Lab-only pinned producer; qualified recommendations remain unavailable |
| HTTPS through Caddy | Opt-in (`compose.https.yaml`) and release package |

## Local application

### Configuration and accounts

Compose reads `.env`; see the committed `.env.example`. Use a URL-safe database password because the Compose connection URL interpolates it. Keep the exact loopback `WEB_ORIGIN` consistent with the browser URL. `COOKIE_SECURE=false` is an explicit HTTP-loopback exception; defaults outside this file use Secure cookies. No CORS origin wildcard or public registration is enabled.

`config/development-workloads.json` contains at most 100 configured identities. Bootstrap validates the complete file before changing the active allowlist. Sync is transactional; removed rows become inactive rather than deleting incident history. A UID replacement cannot reuse the old persisted workload identity. The collector never reads cluster state or Secret contents.

```sh
# Create/reset an account, set its role, and revoke prior sessions.
docker compose exec api python -m cloudops.entrypoints.cli account operator --role operator
docker compose exec api python -m cloudops.entrypoints.cli account viewer --role viewer
# Change only the role: keeps the stored password and account ID; previous sessions of that account are revoked.
docker compose exec api python -m cloudops.entrypoints.cli account-role viewer operator
# Revoke all active sessions of one account: keeps its password and role.
docker compose exec api python -m cloudops.entrypoints.cli revoke-sessions operator
# Apply current migrations and synchronize configured identities.
docker compose run --rm migrate
```

- Passwords are 12..256 characters and prompted. For automation, `account ... --password-stdin` reads one password from stdin. Keep passwords out of command arguments, output artifacts and source control.
- Calling `account` for an existing username resets its password and role and revokes its sessions. Do not repeat it as part of startup.
- Unknown accounts fail with one `error:` line and change no data. An invalid role is rejected by argument parsing with a nonzero exit before anything runs.
- A committed role change or revocation makes later requests carrying a revoked session fail with 401. Requests already authenticated, and already admitted jobs, are not cancelled.

### Browser session configuration and HTTPS handoff

The API validates browser configuration before its database startup check and before serving requests. `WEB_ORIGIN` is one exact browser-serialized origin; requests must match it literally.

| Origin example | `COOKIE_SECURE` | Use |
|---|---|---|
| `http://localhost:5173` | `false` | Local HTTP development |
| `http://127.0.0.1:5173` | `false` | Local HTTP development; also change the browser URL to this origin |
| `https://cloudops.example.com` | `true` | HTTPS deployment |
| `https://cloudops.example.com:8443` | `true` | HTTPS on a non-default port |
| `https://[2001:db8::1]:8443` | `true` | HTTPS with canonical bracketed IPv6 |

Rejected combinations:

- HTTP with Secure enabled, including on loopback. HTTPS with Secure disabled. Non-loopback HTTP.
- `0.0.0.0`, LAN addresses, `*.localhost` and IPv6 loopback do not receive the HTTP exception.
- `COOKIE_SECURE` accepts only `true` or `false`, case-insensitively, with no whitespace trimming or fallback.

Origin spelling: lowercase ASCII DNS names (IDNs in ASCII/Punycode form), canonical dotted-decimal IPv4 or compressed lowercase bracketed IPv6, and decimal ports 1..65535. Omit default ports (`:80` for HTTP, `:443` for HTTPS); browsers omit them in Origin. DNS labels contain letters/digits/hyphens, have no leading/trailing hyphen and fit DNS length bounds. A configured DNS trailing dot remains part of the exact origin. Credentials, paths (including `/`), query/fragment (even empty `?`/`#`), percent escapes, backslashes, whitespace/control characters, alternate numeric IP spellings and multiple origins fail validation. Invalid input is not echoed in startup errors.

Sessions:

- Cookies are opaque, HttpOnly, host-only (no Domain), SameSite=Lax and Path=/. HTTPS sets Secure.
- `SESSION_SECONDS` is an absolute lifetime of 1..28800 seconds, default 28800 (8 hours). Reading a session does not renew it.
- Logout deletes the server session and clears the cookie with matching scope/security attributes. Replaying a saved cookie after logout does not restore access.
- Session cookies belong only in HTTP cookie headers. The session-bound CSRF token is returned in the response, held in memory and sent as `X-CSRF-Token`. Never put either authority in URLs or persistent browser storage, or include passwords, tokens or cookie headers in diagnostics. Only theme preference and the separate simulation use localStorage.

Request checks, applied before any domain write:

| Condition | Result |
| --- | --- |
| Login without exactly one configured Origin header; missing, foreign, `null` or duplicate Origin on a mutation | `403 origin_denied` |
| Authenticated mutation with missing, wrong, cross-session or duplicate CSRF header | `403 csrf_denied` |
| Missing or expired session on a protected operation | `401 session_expired` |

Rejected logout does not revoke a valid session. Host and forwarded headers do not select the trusted Origin or cookie flags. Reads need no Origin or CSRF header and remain session-authenticated.

An HTTPS deployment is configured, for example, as:

```dotenv
WEB_ORIGIN=https://cloudops.example.com
COOKIE_SECURE=true
SESSION_SECONDS=28800
```

The deployment must provide TLS and a same-origin frontend plus `/api` reverse proxy that preserves API paths, cookie headers, the browser Origin and the CSRF header. Keep the backend reachable only through the intended internal path. Configure trusted proxy peers at deployment rather than treating arbitrary forwarded headers as authority. Check proxy and application logging rules so Cookie, Set-Cookie, CSRF and credentials are not logged.

Browser-through-proxy acceptance must show login, a Secure host-only cookie round trip, a session read, an authorized mutation, denial without the correct Origin/CSRF, and logout followed by unauthenticated session access. Inspect cookie scope/flags and confirm the session token is not in browser storage or URLs. The default Compose/Vite path remains HTTP development tooling. The configuration unit suite and `tests/test_access_browser_security.py` cover parsing/startup and PostgreSQL-backed HTTPS TestClient behavior; TestClient is API evidence and does not prove browser SameSite/HttpOnly behavior, real TLS, proxy forwarding or deployment logging.

### Browser navigation and account boundaries

- Navigation accepts only validated internal routes: `#/queue`, `#/workloads` (optionally with a workload and baseline UUID), `#/connections`, `#/knowledge`, `#/reports` and `#/incidents/<UUID>` with validated Run, evidence, resolution, comparison and plan/execution parameters. Unknown paths, external targets and unknown or malformed parameters fall back to the queue.
- A 401 removes protected query data, closes pending dialogs and requires sign-in at the same internal route. Signing in reads the selected saved records again; it never retains or replays a pending action. Mutations are never retried automatically.
- Logout, expiry and account changes discard protected queries, mutation state and dialogs. The transport rejects responses from an earlier authentication generation, including a body that finishes parsing after a new account signs in. A late 401 from an old generation cannot end a new session. A current authenticated 403 shows the permission/CSRF error and does not sign the user out or retry.
- Leaving a tab suspends its authority and clears protected views. Returning through focus, visibility or page restoration checks `/api/session` before rendering protected data or mutation controls. Failed connectivity shows an explicit retry state. No cookie, CSRF token or principal crosses tabs through localStorage or messages.
- Recovery approval follows the same boundary: dialog input and pending approval intent are discarded. After sign-in the client fetches the immutable plan/version, its live validity and a new session-bound review receipt, then requires a new explicit decision. The server rejects a pre-sign-in receipt even if its plan is still current.

### Local HTTPS exercise

Use an isolated Compose project and a URL-safe `POSTGRES_PASSWORD` in `.env` as in the README. The override fixes the origin to `https://localhost:8443` and enables Secure cookies for API, worker and migration. It removes the host API port, serves the compiled frontend through Caddy and leaves the Vite development service inactive. Only loopback port 8443 is published. PostgreSQL and CA material use project-specific named volumes. No cluster, model or executor is enabled. Use Docker Compose v2.24.4 or newer for the override.

```sh
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml up -d --build --wait --wait-timeout 120 api worker https
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml exec api python -m cloudops.entrypoints.cli account operator --role operator
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml exec api python -m cloudops.entrypoints.cli account viewer --role viewer
mkdir -p tmp
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml cp https:/data/caddy/pki/authorities/local/root.crt tmp/local-https-root.crt
uv run --project services/backend python scripts/smoke-https.py --ca tmp/local-https-root.crt
```

PowerShell users can create `tmp` with `New-Item -ItemType Directory -Force tmp`. The smoke script prompts for the two account passwords, creates one labeled persisted incident and records only incident/run IDs in `tmp/https-smoke.json`. Automation may pass `--password-stdin` with Operator and Viewer passwords on separate stdin lines.

The script validates the certificate chain and hostname with the exported CA, then checks static frontend delivery, anonymous denial, configured Origin, CSRF denial without admission, Operator admission, Viewer reads/denials, cookie scope, logout and old-token replay. CI runs the same exercise with disposable accounts and database. The proxy health check only shows that its local CA exists; the smoke request proves the TLS/API path.

For browser testing, open `https://localhost:8443` only after trusting this lab's root certificate through your normal development certificate setup. The commands above do not alter OS/browser trust or disable certificate validation. Caddy access logging is disabled and its default runtime logs do not include request bodies or session headers; do not enable request/header logging of credentials.

```sh
# Stop without losing local records or CA material.
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml down
```

This exercise creates no Kubernetes lab or executor; maintenance recovery stays unavailable in it.

### Source-aware evidence and retention

The persisted workspace reads stored Run/evidence records, never simulation state. The `standard_v1` catalog declares five Kubernetes slots, six fixed Prometheus query slots and the explicitly synthetic `development_fixture`.

| `COLLECTION_SOURCE_MODE` | Behavior |
| --- | --- |
| `development_fixture` | Set by Compose and `.env.example`. Installs the synthetic fixture adapter only. |
| `none` | Default for host processes without the setting, and the release overlay. Publishes honest `source_not_configured` outcomes for every slot. |
| `live_kubernetes` | Read-only server/ca_data/token JSON in `KUBE_READ_CONFIG`. ConfigMap metadata stays disabled unless explicitly enabled. |
| `prometheus` | Trusted `PROMETHEUS_READ_CONFIG` (below). |
| `live_kubernetes,prometheus` | Both live providers. Neither combines with the synthetic fixture. |

Unknown modes or adapter/query bindings fail closed and never silently select the fixture. Unconfigured providers remain explicit gaps.

Collection outcomes:

- Each completed batch stores all catalog outcomes and coverage for CrashLoop/startup, OOM/restarts, traffic latency/errors, Pending and ImagePull. Missing required sources and optional gaps stay distinct. Conditional logs can be `not_applicable`. A fixture never satisfies live pack coverage.
- Without qualified diagnosis configuration, completed collection ends `insufficient_evidence` / `analysis_unavailable`. When diagnosis is enabled, the [analysis lifecycle](system-design/diagnosis-engine.md#durable-analysis-lifecycle) atomically admits a bounded Analysis; required context gaps still abstain without a call.
- Only exhausted job/infrastructure failures end `failed` / `collection_failed`. Historical null outcomes remain null.
- Collection uses the fenced `development_collection_v1` job and its locked attempt budget (at most three). Reads run sequentially, within the four-read maximum, with a 5-second adapter deadline and a 90-second collection deadline per attempt. Previous logs are the exception: their adapter may wait up to 110 seconds for a restarted container, and the collection deadline moves by the wait it used. Adapters bound the actual underlying read; no timed-out read keeps running. The final attempt publishes unavailable source outcomes instead of inventing success. The worker runs this through durable [collection checkpoints](system-design/intake-and-evidence.md#collection-checkpoints) behind a [trusted dispatch permit](system-design/intake-and-evidence.md#dispatchpermitv1).

Storage:

- Records are immutable per `(run_id, source_key, catalog_version)`. Identical publication preserves IDs; conflicting content/provenance is rejected.
- Storage whitelists fields, redacts credential-shaped strings, truncates deterministically and hashes the stored canonical JSON. Redaction is not a general detector for every sensitive value. ConfigMap evidence permits identifiers/references only. Arbitrary raw Kubernetes objects and Secret objects are not accepted. Historical v1 payloads/hashes are not rewritten.
- `truncated` means fields, items or text were actually omitted by an allowlist or storage bound, including unknown fixture fields. Ordering and redaction alone do not reduce coverage. Missing/invalid metric samples keep `no_samples` semantics.

| Stored content allocation | Bound |
| --- | --- |
| Kubernetes state / events | 1 MiB / 512 KiB |
| Current / previous logs | 2 MiB each; 200 lines and 32 KiB UTF-8 per container |
| ConfigMap metadata / development fixture | 256 KiB each |
| Each of six metric query slots | 256 KiB; 25 series per query |
| Run-wide resources / samples | 10 Pods, 20 containers, 20,000 samples |
| All content / metadata envelopes | 7.5 MiB / 512 KiB; 8 MiB total |

Reading evidence:

- Run list/detail evidence is metadata-only: original coverage plus a separate current `content_status`, pin and expiry. The viewer fetches content only for the exact selected record.
- `GET /api/incidents/{incident_id}/runs/{run_id}/evidence/{evidence_id}` reads one metadata record; `/content` reads its bounded payload. Both roles may read.
- Wrong incident/Run/original UID relationships return 404. Unavailable content returns `409 evidence_unavailable`; expired content returns `410 evidence_expired`. Metadata and digest remain navigable after purge.

Retention and pins:

- Default payload retention is 30 days from collection.
- Resolution pins available referenced content in the same transaction as its frozen snapshot. Already-expired references remain honest tombstones. Historical resolutions were pinned conservatively during migration.
- An unresolved incident also retains its last useful Run with available/partial content, even when analysis is unavailable. Failed/all-unavailable successors do not replace that pin. A later useful Run replaces only latest-useful pins. Reopening selects the newest still-usable original-UID Run.

Purge is deployment-owner maintenance, never an Operator/Viewer endpoint:

```sh
# Inspect candidates; no payload is changed.
docker compose exec api python -m cloudops.entrypoints.cli evidence-purge
# Explicitly clear only expired, unpinned payloads; metadata/digest remain.
docker compose exec api python -m cloudops.entrypoints.cli evidence-purge --apply
```

Pinning and purge lock evidence rows in the same order and recheck availability and pins under the lock. Repeating apply is idempotent. Destructive verification must use an owned database ending in `_test`, separate from application data and from a concurrently running pytest database.

#### Evidence schema cutover (migration 0008)

Migration `0008_evidence_sources` preserves v1 IDs, payloads, hashes and frozen reports, maps them to `development_fixture` / `legacy_v1`, and does not invent historical windows or coverage. It removes one-evidence-per-Run uniqueness and adds independent pins. Queued/running job IDs, kinds, tokens and attempt budgets are not migrated or reset. Downgrade refuses to discard evidence or captured coverage. Take a deployment-owner backup and stop old consumers before this breaking transport/schema cutover:

```sh
docker compose stop api worker web
docker compose build api web
docker compose run --rm migrate
docker compose up -d api worker web
```

Update external consumers to `source_key` and metadata-only evidence, fetching `/content` explicitly. Do not mix old API/worker/web versions or hand-edit generated OpenAPI/TypeScript.

Receipts: [available pinned content](evidence/evidence-storage/available-desktop.png), [expired legacy metadata](evidence/evidence-storage/expired-390-dark.png), and job dispatch [API](evidence/job-dispatch/api.json) and [browser](evidence/job-dispatch/browser.json) receipts.

### Scoped Kubernetes and Prometheus evidence

Reader setup, UID checks, bounded state/events/logs and optional ConfigMap metadata are in [Kubernetes evidence](system-design/intake-and-evidence.md#kubernetes-evidence).

The `prometheus` provider installs the six fixed metric slots of `standard_v1`. It needs a trusted `PROMETHEUS_READ_CONFIG` with one fixed HTTPS endpoint, a verified CA, an optional bearer token and exactly the six configured query templates. Every returned series must bind the configured `deployment_uid` and `namespace` labels to the Run's immutable workload identity; unmatched series are dropped. `development_fixture` and `none` never contact Prometheus.

Metric evidence uses the same storage, retention, pin and checkpoint rules. Empty, gapped, non-finite, denied, timed-out, oversized and unproven-ownership results remain distinct from a real zero. There is no new table or migration. The read-only Run timeline endpoint projects stored rollout observations, incident activity and execution timestamps without claiming causality. The optional [metrics lab](system-design/intake-and-evidence.md#prometheus-local-lab) adds a labeled metrics fixture behind the Caddy `/prometheus/*` TLS route; the fixture is not a product application exporter.

### Work queue

The work queue (`#/queue`) searches, filters, sorts and pages incidents through the read-only `GET /api/incidents`. Lifecycle, alert signal, latest Run state and execution state are independent axes. The queue displays every relevant active, unknown or unsupported execution from the shared execution/lock classification. It renders no mutation controls.

- **Default view:** open and acknowledged incidents, last-seen descending with an incident-ID tie-break. **All lifecycle states** includes resolved records.
- **Operational views:** **Needs attention**, **Awaiting decision**, **Verifying**, **Blocked** and **Resolved**. Blocked includes a capacity-deferred queued Run, waiting-for-quota, failed/insufficient-evidence Run history and uncertain/manual-intervention execution state, and excludes resolved incidents. Active and unknown target-lock warnings stay visible on resolved incidents in other views.
- **Search:** title, case-insensitive and literal (wildcards escaped), or a prefix of the incident UUID. At most 160 characters.
- **Filters:** state, alert signal, origin, severity (exact free-form value, up to 32 characters) and workload UUID. A value that is not UUID-shaped is never sent; a well-formed unknown UUID shows the API error state.
- **Sorting:** created, first seen, last seen and severity, each with an `id ASC` tie-break. Missing values sort last. Severity is free-form, so its sort is alphabetical ascending (`A→Z`). `sort_order` has no UI control but remains a URL parameter.
- **Paging:** pages carry a server-generated creation-time/ID anchor at full timestamp precision, so inserts after the first page do not shift later pages. **Refresh new work** resets the anchor. Mutable sort values such as last-seen can still move rows; the queue is not a frozen snapshot. Filter, sort and view changes reset the offset. An empty later page keeps **Previous**. The queue refreshes every five seconds.
- **URL state:** search, filters, sort, offset, anchor and selected incident persist in the hash (`#/queue?search=timeout&state=open`) through refresh, sharing and back/forward. Only an internal queue route is accepted as a return target.
- **Workload history:** Related incidents includes all lifecycle states for the selected workload UUID, in created-time order.
- Severity and requester/acknowledgment attribution keep stored provenance; missing historical values stay unknown.

Receipts: [browser](evidence/work-queue/actual-browser.json), [API](evidence/work-queue/actual-api.json) and [Alertmanager to intake to queue](evidence/work-queue/actual-live-sender.json).

### Stored-data incident handoff

The incident workspace has a **Current handoff** and explicit **View saved resolution** selections in activity history. The preview is literal Markdown; HTML and human-authored text are not executed. Copy and download use the exact loaded server Markdown. Notes and lifecycle transitions refresh the current preview; explicit refresh picks up other later changes. Saved selections never fall back silently to another resolution or Run.

- `GET /api/incidents/{incident_id}/handoff/preview` returns the selected content, schema version and Markdown. `/handoff` download returns the same bytes when stored inputs are unchanged. Both roles may preview, copy and export; notes and lifecycle writes are Operator-only.
- Resolve freezes `HandoffSnapshot/v2` content and Markdown with reason, actor and timestamp, in the same transaction as lifecycle invalidation and queued cancellation. Saved `HandoffSnapshot/v1` envelopes keep their version, content and Markdown. Reopen, later notes/Runs and renderer upgrades never regenerate saved Markdown. Unversioned JSON-fence exports keep their original bytes. Unknown versions fail explicitly. Legacy evidence coverage shows **Not captured (legacy)**.
- Content comes from stored records: identity, Runs, evidence references, action outcomes, checks, questions, notes and counts, with usernames where recorded and IDs retained. Missing impact, findings and citations are shown as unavailable or unrecorded.
- Execution eligibility for resolve follows the recovery rules: a terminal unknown needs matching terminal job/result proof; transient unknown, active, unsupported or ambiguous states fail closed. The handoff still shows the unknown outcome, cross-incident plan attribution and retained target lock. Lifecycle changes never grant writer authority or unlock a target.
- Activity is keyset-paginated, newest first, with actor/time and an explicit total. List items never embed saved reports; read a selected report through preview/export. **Load older activity** keeps resolutions beyond the first 100 rows reachable. A full report stays proportional to its stored records rather than truncating history or locks.

Receipts: [producer](evidence/incident-handoff/producers.json), [upgrade](evidence/incident-handoff/upgrade.json), [history API](evidence/incident-handoff/history.json), [browser](evidence/incident-handoff/browser.json) and [corrections](evidence/incident-handoff/corrections.json).

### Recovery plans and review

The design is in [recovery and runtime](system-design/recovery-and-runtime.md#recovery-planning). Execution needs the isolated executor of the [integration lab](#local-integration-lab); the default stack has none.

Plan sources:

- **Manual scale:** `POST /api/incidents/{incident_id}/plans` with `{replicas, rationale}`, absolute replicas 1–3. New plans record `operator_manual`; historical rows keep an unavailable origin.
- **Analysis advice:** an Operator submits `origin: analysis_advice`, exact `run_id` and `analysis_id`, `template`, `rationale`, and exactly one selector: `baseline_id` for `restore_deployment_template`, `profile_id` for `set_memory_profile`, or `replicas` for `scale_deployment`. The source must be the incident's latest completed operational analysis and still resolve to the original live UID and exact retained evidence. Plan generation never calls a model. Ineligible inputs return a typed `manual_only` reason and next step; eligible inputs save an immutable `RecoveryPlan/v2` preview.
- A new plan can be approved only with its exact active [qualified verification profile](system-design/recovery-and-runtime.md#qualified-verification), current source/policy binding and live preflight. Old unavailable previews never gain authority retroactively; prepare a new plan after qualification.
- Status-only resourceVersion changes do not invalidate the reviewed field diff. Approval freezes the full dispatch request with a fresh resourceVersion. A later conflict requires a new plan.

`RECOVERY_POLICY_FILE` names a trusted JSON file conforming to `RecoveryPolicy/v1` (schema in OpenAPI), bounded to 64 KiB:

- Required fields: `id`, `version`, `workload_uids`, positive `max_cpu`/`max_memory`, `qualified_images`, `memory_profiles`, `verification_policy` and `inverse_policy`.
- Each memory profile records `id`, `version`, one original `workload_uid`, allowed `containers`, exact positive `request`/`limit` and a `qualification_reference`.
- No default memory pair or image is supplied. A missing, malformed or out-of-bounds file disables advice-derived previews.
- `GET /api/recovery-policy` (authenticated) shows the configured choices and canonical policy digest without contacting Kubernetes or a model.

Template rules: restore requires the confirmed selected-field baseline, matching container names/configuration references, qualified images, and positive CPU/memory requests and limits within policy bounds on both sides. It never reconstructs Secrets, environment or whole templates. Memory changes only the named containers' memory request/limit, with a strictly higher limit and nondecreasing request; CPU and image stay unchanged. Migration `0013_recovery_provenance` adds nullable provenance columns without rewriting old content, digests, decisions or saved handoff bytes.

Review in the UI:

1. Open the incident and select its exact Run. In **Recovery review**, prepare advice with the confirmed baseline, a named qualified memory profile or absolute replicas, or use **Prepare live scale plan** for manual intent. Neither calls the model. Viewers see history, provenance and exports without mutation controls.
2. Inspect the immutable UID, policy/source versions, before/desired fields, prerequisites and expiry. Open **Review approval** and decide explicitly for that version and digest. Receipt expiry is measured from `server_time` plus monotonic elapsed time; the database stays authoritative.
3. A changed receipt, stale plan, expired session or failed decision discards confirmation. Reading or signing in again never replays approval.

Selected plan/execution IDs stay in the incident URL. `GET /api/executions/{id}` reads an operation outside the newest history page. `GET /api/workloads/{id}/recovery-availability` reports gateway authority, all-history blockers, qualified templates and the latest five operations for the original UID; a healthy rollout or resolved incident does not unlock a target. Acknowledged/inconclusive, failed, no-op and rolled-back outcomes stay distinct in history, the queue and new handoffs. The [journey record](evidence/e07-r6-journeys.json) and its [320px approval](evidence/images/e07-r6-approval-320-light.jpg) view are lab evidence.

### Execution and reconciliation

- An explicit approval creates one Execution and outbox Job under the cross-incident target lock. Its final transaction rechecks the current session/account, Operator role and unexpired review after live reads, using the same User-before-session lock order as account maintenance.
- Resolve/reinvestigate can retire a queued, unclaimed execution in the same transaction. Once the Job claim wins, they return an active conflict.
- The worker commits call admission before the gateway request. A crash before HTTP is conservatively unknown and never authorizes another POST. After admission, takeover reads the same operation receipt instead of posting again.
- Unknown results enter `reconciling`: at most six receipt reads and a fixed 120-second deadline from first call admission. The counters survive process loss; takeover reads and the deferred `recovery_reconciliation_v1` Job share the budget, under the `collection` permit class, using only authenticated receipt reads and scoped Kubernetes observations. Receipt absence or matching desired fields does not establish a write outcome.
- Exhaustion records a terminal unknown with handoff evidence and keeps the target lock. Reasoned resolve, notes and read-only investigation remain available; future writes need trusted maintenance proof and a fresh preflight.
- `RecoveryOutcome/v1` keeps attribution, application verification and future authority separate. An acknowledged legacy scale ends `manual_intervention`/`inconclusive` until a qualified verification consumer is installed. Maintenance preserves a recorded ACK or historical unknown and records future safety separately.
- Qualified v2 operations use `recovery_verification_v1` under the `collection` permit class, keep the ACK-anchored fixed deadline and read budgets across process loss, and publish passed, failed or inconclusive verification.
- A forward plan may opt into the [captured inverse](system-design/recovery-and-runtime.md#separately-approved-inverse). `GET /api/executions/{id}/rollback` reports the fixed window and reason. `POST /api/executions/{id}/inverse-plans` takes only an Operator rationale, derives the exact captured inverse and requires a separate review/decision. A qualified pass ends the child `rolled_back`, preserving the forward result. Unqualified/unsafe old states, expired windows and unknown forwards stay manual-only.

| Migration | Effect |
| --- | --- |
| `0014_recovery_lifecycle` | Immutable request/call marker and persisted read budget. Active legacy rows are marked as possibly called. Downgrade refuses to discard call-admission evidence. |
| `0015_recovery_verification` | Verification evidence and first finalization time, independent of Runs and saved exports. |
| `0016_recovery_inverse` | Inverse window/linkage, without granting legacy history new authority. |

### Failure exercises

Run these only against the local development stack after creating an incident. Saved records stay readable throughout.

```sh
# Stop collection; queued work remains saved. Restart to resume.
docker compose stop worker
docker compose up -d worker
# Force failed fixture collection for a new investigation.
COLLECTOR_FAIL=true docker compose up -d --no-deps --force-recreate worker
# Restore the ordinary deterministic collector.
docker compose up -d --no-deps --force-recreate worker
```

- **Forced failure:** a new investigation has at most three failed attempts, ends `failed` and publishes no evidence. Restore the normal worker and explicitly start a new investigation; earlier Runs stay readable.
- **Interruption:** set `COLLECTOR_DELAY_SECONDS=60` on the worker with the same override pattern, start a Run, then `docker compose kill -s SIGKILL worker` while it is collecting. Restore the ordinary worker. After the 30-second lease expires (renewed every 5 seconds while alive), the next worker claims a new token. The old attempt is expired and cannot publish. Sources already checkpointed are reused with their original evidence IDs.
- **Pause dispatch:** `docker compose run --rm dispatch-admin enter-recovery --reason ... --evidence ...`. Queued Runs show **Dispatch is paused** and stay cancellable. Resume with `resume --class ...` or `exit-recovery`. See [trusted administration](system-design/intake-and-evidence.md#trusted-administration).

### Connections and health

- **Connections** polls the authenticated `GET /api/health`. Worker heartbeats are fresh for 45 seconds by default. Collection dispatch has its own status; collector setup describes configured adapters, not a successful collection.
- The Kubernetes row covers one deterministically selected scoped workload; complete observations for its current UID and reader binding are fresh for 60 seconds. Assessment uses database time. An older observation without a recorded reader binding stays historical until the observer publishes a new one.
- KRR connectivity stays unknown when the endpoint is configured and lacks a current observation. Open the exact workload in **Workloads** for recovery authority.
- Explicit Operator checks and saved receipts are described in [connection checks](system-design/interfaces.md#connection-checks).
- Liveness and readiness are public probes. Readiness requires the current Alembic head and returns sanitized `503 database_not_ready` otherwise. Worker loss leaves reads available; a database outage returns an actionable API error.

## Checks

### Focused checks

`./scripts/check-backend.sh` is the Compose path. It creates or reuses `cloudops_test`, applies migrations and clears that disposable database between tests. It never drops the application database.

Host backend tests against an already provisioned dedicated database:

```sh
uv sync --project services/backend --frozen
# Set TEST_DATABASE_URL to your own PostgreSQL psycopg URL ending in /cloudops_test.
uv run --project services/backend pytest -q services/backend/tests_unit services/backend/tests
uv run --project services/backend ruff check --config services/backend/pyproject.toml services/backend scripts services/krr
uv run --project services/backend ruff format --check --config services/backend/pyproject.toml services/backend scripts services/krr
```

Tests reject a missing or non-test database URL before clearing tables. Do not use a production or shared database whose name merely ends in `_test`. Ordinary background workers must not target the pytest database. The worker-interruption test makes the backend suite take at least 35 seconds. `uv run --project services/backend pytest -q services/backend/tests_unit` runs the configuration suite without PostgreSQL; CI and the Compose test service run both suites.

Contracts and web:

```sh
npm ci --prefix tools/contracts
uv run --project services/backend python scripts/contracts.py
uv run --project services/backend python scripts/test-contract-drift.py
# After an intentional backend contract change:
uv run --project services/backend python scripts/contracts.py --write
npm --prefix apps/web test
npm --prefix apps/web run build
```

The drift exercise uses a temporary schema/consumer copy and deliberately adds a typed operation: unsynchronized artifacts fail, regenerated ones pass, and the working tree is untouched. Export/check needs no runtime configuration, database, cluster credentials or worker. Never edit generated OpenAPI/TypeScript by hand.

Workload consumer checks (the read-only identity panel in `features/workloads`):

```sh
npm ci --prefix apps/web
npm --prefix apps/web test -- src/features/workloads
npm --prefix apps/web run build
```

### Authorization inventory checks

`services/backend/tests/permission_inventory.py` classifies every served operation. `permission_cases.py` supplies valid requests and success assertions, and `test_permissions.py` runs each operation as anonymous, expired, Viewer and Operator through real auth, cookies, role dependencies and PostgreSQL, without overriding the principal.

| Classification | Required behavior |
|---|---|
| Protected reads (`protected_read`) | Viewer and Operator read and export stored records; anonymous/expired get `401 session_expired`; no domain mutation |
| Operator domain mutations | Valid Viewer requests get `403 permission_denied` |
| Machine intake (`receive_alertmanager_notification`) | Sender credential only; any browser session, or none, gets `401 intake_unauthorized` |
| Protected observation (`get_baseline_candidate`, `get_recovery_context`) | Both roles save bounded read-only observation metadata; no execution authority or Kubernetes write |
| Protected review (`read_plan`) | Both roles get current validity and a session-bound receipt that grants no decision |
| Session self-service (`logout`) | Either role signs out its own session with valid Origin/CSRF |
| Account entry (`login`) | Wrong credentials get `401 invalid_credentials` |
| Public probes (`liveness`, `readiness`) | Public status only |

OpenAPI and docs routes (`/openapi.json`, `/docs`, `/docs/oauth2-redirect`, `/redoc`) are inventoried as explicit public routes. The guard fails on missing/stale entries, unknown classifications, duplicate IDs, unsupported mounts/WebSockets and unclassified non-API routes, and compares the live OpenAPI document with schema-visible routes. Reviewers must still inspect fixture assertion quality.

For a new operation, its feature owner must:

1. Define its permission semantics in the owning EPIC using the existing principal.
2. Register its operation ID, method, path and classification in the inventory.
3. Supply valid existing-record/body/header fixtures and meaningful success assertions.
4. Run all four actor states through the real request path and assert denial side effects. A missing record, invalid body or mocked principal is not authorization evidence.
5. Regenerate transport artifacts if needed and run the checks.

```sh
# No database or runtime credentials required:
uv run --project services/backend pytest -q services/backend/tests_unit/test_operation_inventory.py
# Requires a dedicated TEST_DATABASE_URL ending in _test; clears that database:
uv run --project services/backend pytest -q services/backend/tests/test_permissions.py
```

Denials compare fresh committed snapshots of domain records, admissions, jobs, evidence, attempts and account/session state. Workspace records are shared between roles; there is no tenant or per-user ownership. A Run must still belong to its URL's incident and original workload UID.

## Local integration lab

The `cloudops-e01-https` project is an optional, disposable lab. It adds a privileged K3s **lab container** (not a host kubeconfig or external cluster), scoped reader/writer credentials, an isolated executor, KRR and trusted maintenance. The default investigation collector stays synthetic; an Operator can separately propose an absolute scale using fresh live Kubernetes observations. Collector output is never a diagnosis or execution prerequisite.

### Start the isolated lab

Requirements: Docker Desktop/Engine with Linux containers, Compose 2.24.4 or newer, the README `.env` setup, and host Python/uv for setup/probe scripts. All published endpoints stay on loopback. Set `CLOUDOPS_LAB_PROJECT` to run these scripts against a separate disposable Compose project. To use verified release images instead of local builds, see [scoped lab with release images](#scoped-lab-with-release-images).

The bootstrap script also issues the fresh-install dispatch permit once and leaves an existing permit unchanged; collection, reports and execution wait until it exists.

```sh
uv run --project services/backend python scripts/bootstrap-integration.py
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml up -d --build --wait --wait-timeout 240 api worker executor krr https
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml exec api python -m cloudops.entrypoints.cli account operator --role operator
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml exec api python -m cloudops.entrypoints.cli account viewer --role viewer
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml cp https:/data/caddy/pki/authorities/local/root.crt tmp/local-https-root.crt
```

- Bootstrap applies `config/lab/workload.yaml` only to its own K3s service, waits for `demo/checkout`, captures its UID and creates separate eight-hour ServiceAccount tokens under ignored `tmp/e01-integration`. It never prints token values.
- Refresh credentials by rerunning setup with product writes quarantined, synchronizing workloads through the CLI and restarting the executor. A restart always requires new enable/exit proof. A changed Deployment UID keeps the prior identity as inactive history.
- The API mounts the read-only observation connection. The worker also mounts private dispatch/KRR request keys. Only the executor mounts the Kubernetes writer connection and maintenance socket; no application container mounts them or a Docker socket. RBAC lets the writer patch only the named Deployment in `demo`; reader and writer cannot read Secrets. Capacity checks support the lab's single schedulable node; other placement/controller cases are denied for manual review.
- Bootstrap runs `executor-init` once before starting the executor. The identity pin lives in `executor_identity`, separate from `executor_authority` and PostgreSQL, and records the deployment ID and journal/lock file identities. **Preserve both volumes.** The serving gateway never initializes missing or replaced authority.
- The executor starts in recovery mode with every target disabled, including after a container restart.

Read the UID from `tmp/e01-integration/writer/workloads.json`, then use the deployment-root channel:

```sh
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml exec executor python -m cloudops.features.recovery.maintenance status
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml exec executor python -m cloudops.features.recovery.maintenance enable_target --target <UID> --reason "Initial local readiness" --evidence "local://operator/current-state"
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml exec executor python -m cloudops.features.recovery.maintenance exit_recovery_mode --target <UID> --reason "Explicitly enable the reconciled lab" --evidence "local://operator/current-state"
```

The evidence strings are audit references, not the safety proof. The executor writes a unique nonfunctional annotation through an atomic UID/resourceVersion-tested patch and reads it back with current health. The Unix server identifies the caller with `SO_PEERCRED`; no caller-supplied actor is accepted. The recorded actor is deployment-root UID/PID and deployment ID. Non-root peers receive a durable denial. Every mutation needs a reason, evidence references and exact configured targets; global recovery operations require all configured targets. Application roles have no maintenance endpoint or override.

Open `https://localhost:8443` after accepting this lab's CA through normal local certificate setup. Probes take `--ca` and validate the chain and hostname; they never disable TLS validation. Remove any temporary trust added only for testing after the browser exercise, and preserve pre-existing trust.

Optional overlays: the [workload observer](system-design/intake-and-evidence.md#workload-observation) (reader credentials only, separate from the worker), [Alertmanager intake](system-design/intake-and-evidence.md#alertmanager-local-lab), and the [Prometheus metrics lab](system-design/intake-and-evidence.md#prometheus-local-lab) (`compose.metrics.yaml`; start the HTTPS proxy before writing the read config).

### Consumer behavior

The versioned name-based scope and its UI are in [workload scope](system-design/intake-and-evidence.md#workload-scope). The bootstrap's legacy UID-pinned files remain supported; do not overwrite an approved v2 scope with freshly generated legacy files.

- **Baselines:** candidates come from two matching healthy observations at least five seconds apart, valid for five minutes. Confirmation saves UID/digest/actor/time and never patches Kubernetes. Referenced configuration and Secrets are outside the snapshot.
- **Lifecycle:** queued/executing recovery blocks resolution and reinvestigation. An unknown execution may stay visible in a resolved incident and keeps its lock until trusted proof.
- **Connection checks:** fixed `cluster`, `prometheus`, `database` and `worker` destinations; no request accepts an endpoint or credential.
- **KRR:** the pinned 1.31.1 tool runs against the read-only cluster and Prometheus. The lab has no representative history, so its actual report is `insufficient_data` with tool exit/output digest and null coverage/recommendations.
- **Recovery:** this lab supports Operator-proposed `scale_deployment`, absolute replicas 1–3. The plan contains source/UID/resourceVersion/before fields, rationale, digest, target epoch and a five-minute expiry. UID/controller/capacity checks run at preview, decision and dispatch. One durable target lock and a thirty-second admission cooldown prevent overlapping changes.
- **Review receipts** are tied to the current session and expire within sixty seconds. Approval/rejection needs the exact version/digest and a fresh action. Reauthentication invalidates old receipts.
- An acknowledged Kubernetes patch is **not** verified remediation. Without qualified verification it stays `manual_intervention`/`inconclusive`. There is no automatic rollback.

Viewers read/export these records and log out their own session; Operator mutations reject a valid Viewer request before any committed change.

### Writer and maintenance protocol

- The executor serializes admission with a Linux file lock and journals the exact attempt before sending a conditional patch. Exact retries return the durable outcome instead of writing again; changed content under an old execution ID is rejected. Every functional patch tests the UID and captured resourceVersion. A lost acknowledgement keeps `outcome_unknown` and quarantine.
- The gateway accepts the v1 absolute-replica request and the closed `RecoveryDispatch/v2` forward/inverse union. For v2 it requires the approved plan/digest, policy identity and claimed Execution, rechecks UID, selected fields, controllers, baseline/profile or inverse qualification and capacity, and builds the patch itself.
- V2 capacity keeps current allocations (including terminating Pods) and reserves the full desired template plus rollout surge. Supported placement is one ready schedulable node. This bounds declared requests at observation time; out-of-protocol writers are outside the proof.
- An inverse names the exact acknowledged forward operation and swaps its captured values. Template/memory inverses must also match a qualified state in the policy's `inverse_qualified_states` (`containers` plus `qualification_reference`). One inverse per forward operation. `GET /operations/{operation_id}` returns the durable receipt; a missing receipt or matching desired fields does not establish no write or authorize a resend.
- Writer RBAC: `get`/`patch` on named Deployments (including the fence), cluster read/list of Nodes/Pods for capacity, and namespaced read/list for HPA/VPA discovery. No Secret content, namespace, Node or arbitrary workload write. RBAC cannot restrict JSON Patch fields; the gateway validator does. Only the worker holds the gateway dispatch key; neither it nor any app role reaches the maintenance socket.
- Maintenance closes admission and retires the target epoch first; queued old epochs are rejected. Its acknowledged fence changes the resourceVersion, and read-back plus inequality with captured unresolved versions excludes late patches through the Kubernetes precondition. ResourceVersions are compared for equality only. The five-second health bound is a readiness check, not old-writer proof; elapsed time or an expired worker lease never proves exclusion.
- `release_uncertain_target` removes the application safety lock only after proof, keeps the historical `outcome_unknown` and leaves the target disabled. `enable_target` and global `exit_recovery_mode` are separate proof-backed operations. A `maintenance_released` marker stops late worker publication from relabeling the outcome. An unavailable proof provider denies enable/release/exit.
- Attribution/exclusion/audit history is SQLite in the executor authority volume, outside PostgreSQL, so status shows retained unknowns across application restore. `--request-id <UUID>` retrieves a request's receipt without repeating it; a replay never re-enables a target after restart. Moving storage or topology requires deployment-owner reconciliation, not copying a PostgreSQL lock bit or deleting the journal.

#### Adopting an unpinned v1 journal

For an original **unpinned v1 journal only**, stop the serving executor and run initialization with its recorded original deployment ID and the same mounts:

```sh
docker compose -p cloudops-e01-https -f compose.yaml -f compose.https.yaml -f compose.integration.yaml run --rm --no-deps executor-init python -m cloudops.features.recovery.authority --root /var/lib/cloudops-executor --identity-file /run/cloudops-executor-identity/identity.json --adopt-legacy-id <ORIGINAL-DEPLOYMENT-UUID>
```

Use the unmodified original journal, not an application dump or copied replacement. An already pinned authority with a lost pin cannot be adopted: recover its original identity/journal or keep admission closed. Initialization grants no enablement and is never old-writer exclusion proof.

### Reproduce the local receipts

```sh
uv run --project services/backend python scripts/smoke-https.py --ca tmp/local-https-root.crt
uv run --project services/backend python scripts/smoke-e01-consumers.py --ca tmp/local-https-root.crt
uv run --project services/backend python scripts/probe-maintenance-denials.py
uv run --project services/backend python scripts/probe-lab-credentials.py
uv run --project services/backend python scripts/probe-late-writer-host.py
uv run --project services/backend python scripts/probe-local-restore.py
uv run --project services/backend python scripts/probe-expired-approval.py
```

- The HTTPS, consumer and restore probes prompt for the Operator and Viewer passwords; expiry and late-writer hosting need Operator only. Automation may use `--password-stdin`. All probes create labeled local records.
- The expiry probe temporarily uses four-second sessions, restores normal API configuration in `finally`, observes `401 → 409 → 200 → 409`, and proves exactly one execution after a fresh read and explicit approval.
- Late writer: `scripts/probe-late-writer-host.py` stops the lab worker, copies `scripts/probe-late-writer.py` into the fixed `cloudops-e01-https-executor-1` container and runs it there. At `READY` it uses the root CLI to enable/exit, proposes, reads and approves a fresh scale plan through the HTTPS API, and hands the queued `execution_id` to the probe as `/tmp/e01-late-request.json`. The probe delays only the functional transport; the real fence must cause a Kubernetes precondition denial for the old request. The sanitized proof is copied back to `tmp/e01-late-proof.json` on the host and the worker is started again.
- With that receipt and the consumer smoke identities, `scripts/probe-local-restore.py` runs a real `pg_dump`/`pg_restore` in this project, revokes restored sessions through the CLI, checks quarantine and unknown history, then requires fresh proof and a new proposal/decision. It resumes the worker and removes its temporary backup only after passing.

The [sanitized browser receipt](evidence/e01-browser-https.json) records the trusted-HTTPS browser exercise. Its temporary CA trust was explicitly approved and removed afterwards.

## Retained local testing lab

`manage-local-lab.py` runs the integration stack as one owned, retained project, `cloudops-local-testing-lab`. It keeps K3s 1.37.1 at the pinned digest, uses Prometheus 3.13.5 and PostgreSQL 17.12, and adds a measured sample application and minimal kube-state-metrics. It does not install host tools or touch host kubeconfig, routing, certificate trust or unrelated Docker resources. Host Python 3.13 with the backend's locked development dependencies runs the driver.

### Start and accounts

```sh
LAB_DIR="$PWD/tmp/local-testing-lab"
LAB=(uv run --project services/backend --frozen python scripts/manage-local-lab.py
  --project cloudops-local-testing-lab --directory "$LAB_DIR")
"${LAB[@]}" preflight
"${LAB[@]}" start
"${LAB[@]}" status
```

To run the recovery lab from release images, use a new `cloudops-release-recovery-NAME` project as described in [owned recovery lab with release images](#owned-recovery-lab-with-release-images).

- **Preflight** checks the Linux/amd64 Docker daemon, cgroup v2, bounded-swap support, ports, disk headroom and CIDR overlap.
- **Start** verifies registry references with Buildx against pinned digests before building, imports the source-hashed sample image into the owned node and records actual image identities. Public image access uses an empty private Docker configuration; host authentication and builder routing are untouched. Each successful registry result is saved; an unchanged digest-pinned reference reuses it only with a matching local Linux/amd64 artifact, and mutable build bases are always reverified. Rate limits stop setup rather than triggering a credential, tag or mirror fallback.
- **Refusals, never adoption:** a missing marker with existing project resources, a foreign ownership label, a changed Deployment/namespace UID, a missing/replaced recorded data or authority volume, or unexpected or anonymous K3s mounts. K3s data, kubelet state, CNI state and logs each use a named owned volume. Older generated state is not migrated.
- **Repeated start** keeps accounts, credential scope, PostgreSQL and the executor/dispatch journals. It never repairs a missing identity by replacing a workload.

| Database | Use |
| --- | --- |
| `cloudops_lab` | Retained lab data |
| `cloudops_checks_test` | pytest; create it explicitly |
| `cloudops_restore_test` | Restore drills, in a separate owned disposable project only. The older fixed-project restore probes are not retained-lab restore commands. |

Private state: the directory is mode 0700, and `lab.env`, credential files and receipts are 0600. `reader/`, `writer/`, `monitoring/`, `dispatcher/`, `krr/` and intake subdirectories are mounted separately; fault/reset records in the parent are never mounted. ServiceAccount `expiry.json` files record the issued expiry. No password, private key or token is printed, and generated state is excluded from Git and Docker build contexts. The application reads `reader/scope.json`, a v2 namespace/name policy pinned to the reader's server and CA. KRR uses its exact-UID `reader/workloads.json`; the executor uses only `writer/workloads.json`. Both are checked against recorded identities, and renewal cannot change the cluster pin.

Start does not provision accounts. Create the two accounts once; each command prompts for a password, and repeating `account` resets the password and revokes sessions:

```sh
DC=(docker --host unix:///var/run/docker.sock compose --env-file "$LAB_DIR/lab.env"
  -p cloudops-local-testing-lab --profile observation
  -f compose.yaml -f compose.https.yaml -f compose.integration.yaml
  -f compose.alertmanager.yaml -f compose.lab.yaml)
export DOCKER_CONFIG="$LAB_DIR/docker-config"
# Ensure ambient interpolation cannot replace the generated lab password.
unset POSTGRES_PASSWORD EXECUTOR_PROOF_PROVIDER
"${DC[@]}" exec api python -m cloudops.entrypoints.cli account operator --role operator
"${DC[@]}" exec api python -m cloudops.entrypoints.cli account viewer --role viewer
"${LAB[@]}" denials
"${LAB[@]}" containment
"${LAB[@]}" load --target both --seconds 90 --rate 10
"${LAB[@]}" verify
read -rs -p "Existing Operator password: " OPERATOR_PASSWORD
printf '%s\n' "$OPERATOR_PASSWORD" | "${LAB[@]}" collect --password-stdin
```

Fresh setup initializes the executor journal and a separate `executor_identity` volume before starting application services. Preserve both. To upgrade an original unpinned v1 lab, stop its executor, keep its recorded deployment UUID, build the current backend and adopt explicitly with the same `DC` array, then retry `start`:

```sh
"${DC[@]}" run --rm -T --no-deps executor-init python -m cloudops.features.recovery.authority \
  --root /var/lib/cloudops-executor --identity-file /run/cloudops-executor-identity/identity.json \
  --adopt-legacy-id <ORIGINAL-DEPLOYMENT-UUID>
```

Startup refuses an existing journal without that confirmation. It never replaces the journal, adopts a pinned authority with a missing pin, or enables writes.

`collect` reads the Operator password as one stdin line (read without echo above) and uses the normal HTTPS API, admission and worker. It checks content digests and compares raw logs using the collector's window/options and exact Pod/container identities. The first collection is kept as an immutable persistence baseline; `stored --password-stdin` rechecks it without admitting another Run. Raw log reads happen after collection, so differences are recorded without weakening completeness or inventing timestamps.

The endpoint is `https://localhost:8443`; Kubernetes is `127.0.0.1:6445`. Other ports are unpublished. Use the running Edge only if its existing trust permits this origin; do not bypass warnings or change trust as a setup side effect.

### Load, containment and limits

- Every `load` and `fault` needs fresh effective cgroup proof: the driver finds sample processes under the limited K3s parent and checks memory/swap/CPU limits, Pod controller/UID labels, node pressure, allocatable capacity and concurrency. Kubelet reserves leave control-plane headroom. If allocatable capacity still advertises unavailable host CPU/RAM, stress is blocked; never patch Node capacity.
- The service envelope is at most 8.5 GiB and eight CPUs, including on-demand KRR and load, with a 20-GiB disk budget, rotated logs and bounded Prometheus retention. These are configured ceilings, not measured footprint. Monitor free disk; retention is not a filesystem quota.
- `containment --read-only` keeps the cgroup, UID, node and headroom checks but needs only reader and monitoring credentials. HTTP `load` uses this check too, so an expired writer credential does not block it; expired reader/monitoring credentials do. Fault and recovery preparation keep the writer checks.

### Finite resource-history recipe

`scripts/probe-resource-history.py` reuses the owned sample, load driver and read-only report producer. It never starts the executor, renews a writer or changes workload resources. Before running it, the lab needs healthy zero-restart Pods under the original Deployment UID/template, current reader/monitoring credentials, the pinned KRR producer, effective retention and bounded runtime containers. Readiness requires fresh unambiguous kube-state-metrics metadata for each current Pod UID and container (ownership, creation, start, restart). Missing termination metrics are valid for zero-restart Pods. Source policy/configuration digests stay bound across checkpoints and the final report; both live Deployment reads must match the admitted UID/name/namespace.

Create a private mode-0600 JSON file:

| Field | Required value |
|---|---|
| `lab_root`, `owner` | Exact checkout path and UUID from its private `tmp/local-testing-lab/owner.json`; no resource adoption. |
| `worker_container` | Full 64-character ID of the owned worker with the reader, Prometheus and KRR configuration. |
| `runtime_containers` | Full IDs of the API, worker, observer, KRR and database used for the report, plus any separately owned feature runtime. |
| `api_url`, `web_origin` | Loopback API origin and its configured web origin, without paths or credentials. |
| `operator`, `workload_id` | Existing Operator username and the active saved workload UUID for `demo/checkout`. |
| `ca_file` | Copied local CA path for HTTPS, or `null` for an explicitly owned loopback HTTP runtime. TLS verification is never disabled. |

```sh
uv run --project services/backend python scripts/probe-resource-history.py --config /private/history-lab.json
uv run --project services/backend python scripts/probe-resource-history.py --config /private/history-lab.json --short
```

| Mode | Behavior |
| --- | --- |
| (default) | Readiness only; no load or report admission. |
| `--short` | 3 s warmup, 15 s idle/steady/peak phases, at most 90 s for checkpoints and final peak hold/handoff; 138 s cap after preflight. Always marked `short_harness_only`. |
| `--run` | The fixed real recipe: 3 min warmup, nominal 2 h idle/steady/peak phases, at most 5 min final hold/handoff; 6h08m cap. Run only after the owning scope and runtime budget are settled. |

- The Operator password is prompted without echo, or one stdin line with `--password-stdin`.
- Credential expiry must cover the whole cap. Add `--renew-readers` (or run `manage-local-lab.py renew-readers`) before readiness or a full run. It renews only reader and monitoring identities for eight hours, needs the source services running, restarts nothing and does not touch writer credentials or executor authority.
- An invalid/missing source, changed UID/template/producer, restart, budget failure or late/unavailable report fails the cohort; nothing extends it or retries admission. A queued report can finish later but does not qualify an expired cohort. The recipe records actual phase times and never manufactures timestamps or lowers coverage thresholds.
- Receipts, raw measurements and the terminal export are private under `tmp/local-testing-lab/resource-history/<cohort-id>/`. Each run takes the operation lock and removes only its own labelled load container. The load source is mounted read-only and its hash recorded. Twenty seconds of the cap are reserved for cleanup, and load gets an absolute deadline five seconds before the working deadline.

### Faults and reset

Faults affect only the recorded `demo/checkout` UID and condition every patch on its current UID/resourceVersion. Run one scenario, observe it, optionally collect, then reset before the next:

```sh
"${LAB[@]}" fault crashloop   # alternatives: oom, traffic, pending, imagepull, init-retry
"${LAB[@]}" observe
printf '%s\n' "$OPERATOR_PASSWORD" | "${LAB[@]}" collect --password-stdin
"${LAB[@]}" reset
# For traffic, run bounded load before observe/collect:
"${LAB[@]}" fault traffic
"${LAB[@]}" load --target checkout --seconds 90 --rate 10
"${LAB[@]}" observe
printf '%s\n' "$OPERATOR_PASSWORD" | "${LAB[@]}" collect --password-stdin
"${LAB[@]}" reset
```

`observe` requires an actual OOMKilled status, CrashLoop restart, Unschedulable condition/event, runtime ImagePull error or measured traffic error ratio. Crash/init/OOM Pods keep retrying until reset or stop. Reset restores only captured fault fields, preserves unrelated metadata/environment, and refuses concurrent field changes, active executions and unresolved old writers. It cannot unlock a target and is not product recovery. Previous-log gaps stay explicit and block complete CrashLoop/OOM evidence claims.

### Persistence, recreate and credential renewal

For same-name identity validation, load history, run `replace-history`, then load both targets and verify again. Only the read-only history Deployment is replaced; its old samples keep their old UID, reader scope is renewed and writer scope is unchanged.

```sh
"${LAB[@]}" stop
"${LAB[@]}" start
"${LAB[@]}" load --target both --seconds 90 --rate 10
"${LAB[@]}" verify
printf '%s\n' "$OPERATOR_PASSWORD" | "${LAB[@]}" stored --password-stdin
"${LAB[@]}" recreate
"${LAB[@]}" load --target both --seconds 90 --rate 10
"${LAB[@]}" verify
```

- `stop` closes dispatch and quarantines the executor. `start` resumes collection/report classes when needed, without enabling writer authority.
- `recreate` replaces the K3s container while keeping its data and explicitly recreates Prometheus in the new network namespace. Namespace attachment, DNS, discovery and authenticated TLS kubelet scrapes must pass again. Monitoring shares no K3s files or PID namespace.
- K3s may exit once when its persisted Node IP changes. Startup allows one restart only for exit 1 with a fresh matching IP-change event, unchanged container identity and no OOM, then checks the Docker address, converged Node IP and stable readiness. Other failures, or a second one, are errors.
- Renew credentials with `renew reader`, `renew monitoring` or `renew writer`. Renewal can bring up owned prerequisites after a stop and does not need the expired connection. Writer renewal requires quarantine and no unresolved execution; it restarts the executor but does not enable it.

### Explicit scale test

A positive scale test needs fresh `containment`, then exact-UID maintenance proof/enable/exit and, when dispatch is in recovery, explicit resumption of `recovery_execution`. Use the retained `DC` array:

```sh
TARGET_UID=$(uv run --project services/backend --frozen python -c \
  'import json,sys; print(json.load(open(sys.argv[1]))[0]["uid"])' "$LAB_DIR/writer/workloads.json")
"${DC[@]}" exec -T executor python -m cloudops.features.recovery.maintenance enable_target \
  --target "$TARGET_UID" --reason "Explicit bounded scale acceptance" --evidence local://lab/containment
"${DC[@]}" exec -T executor python -m cloudops.features.recovery.maintenance exit_recovery_mode \
  --target "$TARGET_UID" --reason "Explicit bounded scale acceptance" --evidence local://lab/containment
"${DC[@]}" run --rm -T --no-deps dispatch-admin resume --class recovery_execution \
  --reason "Explicit bounded scale acceptance" --evidence local://lab/containment
```

The audit reference is not proof; maintenance performs its own fence and current-state validation. Review and approve one fresh absolute scale plan through the UI/API. An acknowledged patch still has manual, inconclusive verification. Afterwards run `stop` then `start` to close write admission. The driver never enables writes or replays an approval.

### Cleanup and testing needs

Keep the safe baseline available at handoff. To delete it deliberately, run `stop`, read the non-secret owner UUID from `status`, then `cleanup --confirm-owner <UUID>`. Cleanup validates and removes only this project's containers, network and volumes; it does not prune images. The private directory and receipts stay for explicit disposal. Removing cluster data is destructive and is not part of reset, stop or recreate.

| Testing need | Local entry point | Limit |
| --- | --- | --- |
| Accounts, HTTPS and authority separation | CLI accounts, `denials`, HTTPS probes | Browser trust needs its own authorized setup. |
| Kubernetes incident evidence | `fault`, `observe`, `collect`, `reset` | Check actual coverage; previous-log gaps remain gaps. |
| Measured metrics and identity history | `load`, `verify`, `replace-history` | Historical samples keep their original UID. |
| Persistence and source recovery | `stored`, `stop`/`start`, `recreate` | Restore drills use a separate disposable project and `_test` database. |
| Scale execution | Fresh containment, maintenance proof, explicit plan approval | Acknowledgement has manual, inconclusive verification. |
| Resource recommendation inputs | Real kubelet/KSM metrics and retained load history | Six hours alone does not qualify recommendations. |
| Diagnosis and future actions | Model-free fixtures and feature tests | The lab does not qualify a live provider. |

## Triage demo

One retained K3s node supplies six repeatable incident scenarios with real Kubernetes events, logs and measured metrics. The application collects evidence; AI diagnosis needs its own configured runtime.

Complete the [retained lab setup and account creation](#retained-local-testing-lab) first. For a provisioned checkout:

```sh
lab() {
  services/backend/.venv/bin/python scripts/manage-local-lab.py \
    --project cloudops-local-testing-lab "$@"
}
lab resume
```

`resume` starts the existing application, monitoring and alert delivery with cached images. It keeps accounts and data, checks recorded identities and keeps execution quarantined. It does not build images, run a suite, start KRR or launch background traffic. If an eight-hour credential has expired, run `lab renew reader`, `lab renew monitoring` and `lab renew writer`, then resume.

Open **https://localhost:8443** and sign in as the Operator. For direct cluster access:

```sh
LAB_K3S_ID=$(docker --host unix:///var/run/docker.sock ps -q \
  --filter label=com.docker.compose.project=cloudops-local-testing-lab \
  --filter label=com.docker.compose.service=k3s)
docker --host unix:///var/run/docker.sock exec -it "$LAB_K3S_ID" /bin/kubectl get pods -n demo
```

Each scenario affects only `demo/checkout`; `history` stays available for comparison. Run one at a time and reset before the next.

| Scenario | Command | Signals to inspect |
| --- | --- | --- |
| Startup crash | `lab fault crashloop` | Failed restarts, BackOff events and startup logs. |
| Memory exhaustion | `lab fault oom` | Actual OOMKilled termination and a low memory limit. |
| Image retrieval failure | `lab fault imagepull` | ErrImagePull/ImagePullBackOff and pull events. |
| Unschedulable workload | `lab fault pending` | Pending Pod, FailedScheduling and an excessive CPU request. |
| Slow/erroring requests | `lab fault traffic` | Measured latency, HTTP 503 ratio and a real Alertmanager signal. |
| Retrying initialization | `lab fault init-retry` | Failing init container, restart count and init logs. |

```sh
lab fault pending
lab observe
# Inspect the workload and create an investigation in the application.
lab reset
```

For traffic, generate a short bounded stream explicitly:

```sh
lab fault traffic
lab load --target checkout --seconds 45 --rate 2
lab observe
# Inspect the alert and its investigation evidence.
lab reset
```

Previous logs exist only while the runtime retains the terminated attempt; inspect promptly. Missing logs stay visible as gaps. A resolved alert signal does not resolve its incident or prove remediation. Finish with `lab stop`, which closes dispatch, quarantines execution and stops the stack while keeping data.

## Release package

The pinned HTTPS package contains the reviewed source archive, the FastAPI/worker image, the compiled web/Caddy image and PostgreSQL. A version 2 bundle also carries `lab-images.tar` and `lab-images.env` with the owned lab images from the same revision: the KRR runner, the measured sample and the healthy and bad-image recovery sample variants. The manifest records the revision, selected upstream digests, local image identities and artifact SHA-256 values; keep it with the artifacts. A new build may select new upstream digests and needs a new review. Image aliases include both the source revision and content ID.

### Requirements

| Item | Requirement |
| --- | --- |
| Architecture and OS | Linux/amd64 Docker Engine with cgroup v2 for the builder and the target. The bundle rejects other image platforms. |
| Tools | Docker Compose 2.24.4 or later and Python 3.12 or later on both hosts. The builder also needs Git and Docker Buildx with registry access. The target needs no registry, Git or Node. |
| Network | The core project publishes only `127.0.0.1:8443`. API, PostgreSQL and worker ports stay unpublished. Reach the origin locally or through the authorized management tunnel. |
| Images | Exactly three runtime images from `images.tar`: backend (API, worker, migration, observer, dispatch administration), compiled web with Caddy, and PostgreSQL 17.12, the same minor version as the owned lab. A version 2 bundle adds four lab images in `lab-images.tar` for the owned recovery lab only. |
| Storage | Keep the bundle, install directory, Docker images and project volumes on a disk with at least 20 GiB free after loading. Volumes are `database`, `job_dispatch`, `local_https_data` and `local_https_config`. |

Measured sizes and the qualified environment for a candidate are in the [release package evidence](evidence/e10-s1-release/README.md).

### Build and verify

Build on a trusted Linux/amd64 host. The build resolves registry digests from the Dockerfiles and Compose configuration and uses the Python and Node locks.

```sh
revision=$(git rev-parse HEAD)
python3 scripts/release-bundle.py build --revision "$revision" --output "/path/to/cloudops-$revision"
```

Transfer the bundle and compare its manifest with the trusted builder's copy. Verify all bundle files with the verifier from a trusted checkout **before** extracting or running any bundled code. Keep the bundle outside the runtime project directory and unpack into a new, empty directory. Keep host credentials out of the bundle, images and Docker build arguments.

```sh
bundle=/path/to/cloudops-BUNDLE_REVISION
verifier=/path/to/trusted-checkout/scripts/release-bundle.py
python3 "$verifier" verify "$bundle" &&
  mkdir /path/to/cloudops-install &&
  tar -xf "$bundle/source.tar" -C /path/to/cloudops-install &&
  cd /path/to/cloudops-install &&
  docker image load --input "$bundle/images.tar" &&
  docker image load --input "$bundle/lab-images.tar" &&
  python3 "$verifier" verify "$bundle" --loaded
```

`verify --loaded` checks every image group in the manifest, so load `lab-images.tar` first for a version 2 bundle. A version 1 bundle holds the core images only; omit its `lab-images.tar` load.

### Start and stop

Create a private `host.env` with a URL-safe `POSTGRES_PASSWORD`, outside every install directory so upgrades reuse it. Choose an unused Compose project for a first install, and keep that project and its volumes across starts, upgrades and stops. Unset inherited `RELEASE_BACKEND_IMAGE`, `RELEASE_DB_IMAGE` and `RELEASE_HTTPS_IMAGE` before using the bundle's environment file. The only published listener is loopback `https://localhost:8443`; keep that exact origin, with approved trust for its local CA. For remote access, use the loopback origin through the authorized management connection.

```sh
release_project=cloudops-release-OWNED_NAME
host_env=/path/to/private/host.env
unset RELEASE_BACKEND_IMAGE RELEASE_DB_IMAGE RELEASE_HTTPS_IMAGE
compose() {
  docker compose -p "$release_project" --env-file "$host_env" --env-file "$bundle/images.env" \
    -f compose.yaml -f compose.https.yaml -f compose.release.yaml "$@"
}
python3 "$verifier" verify "$bundle" --loaded &&
  compose up -d --no-build --pull never --wait --wait-timeout 120 api worker https &&
  compose ps
```

On first install, provision accounts (each command resets that account's credentials and revokes its sessions):

```sh
compose exec api python -m cloudops.entrypoints.cli account operator --role operator
compose exec api python -m cloudops.entrypoints.cli account viewer --role viewer
```

When finished, stop the project and keep its database, permit and TLS volumes:

```sh
compose stop
```

- The release overlay selects collection mode `none`: sources show as unknown or unavailable, never synthetic.
- Job dispatch starts denied on a fresh project until a trusted deployment operator installs a permit.
- The core package includes no executor, model credential, K3s scope or live KRR producer. Never enable a writer merely because a compiled release starts.
- Use the [HTTPS smoke](#local-https-exercise) for the release-path session check; it does not change certificate trust.

### Upgrade a populated core project

Use the same `release_project` and `host_env` throughout. Core bootstrap syncs the development scope; use the scoped lab procedure for a database with live scope. A schema rollback requires the supported [restore sequence](#release-backup-and-restore).

1. Stage the new bundle while the current release still serves:

   ```sh
   new=/path/to/cloudops-NEW_REVISION
   python3 "$verifier" verify "$new" &&
     docker image load --input "$new/images.tar" &&
     python3 "$verifier" verify "$new" --loaded &&
     mkdir /path/to/cloudops-install-NEW &&
     tar -xf "$new/source.tar" -C /path/to/cloudops-install-NEW
   ```

2. From the current install directory, record the dispatch state, close dispatch if a permit exists, stop consumers, and back up the still-running database to private storage:

   ```sh
   compose run --rm -T dispatch-admin status > /path/to/private/dispatch-before-upgrade.json
   compose run --rm dispatch-admin enter-recovery --reason "Upgrade to NEW_REVISION" --evidence "local://operator/upgrade"
   compose stop worker api https
   compose exec -T db pg_dump -U cloudops -d cloudops -Fc > /path/to/private/before-upgrade.dump
   ```

3. From the new install directory, select the new bundle in the same `compose` function and start it. Migration runs before API and worker; a repeated start applies nothing further.

   ```sh
   bundle="$new"
   compose up -d --no-build --pull never --wait --wait-timeout 120 api worker https
   compose exec -T api alembic -c services/backend/alembic.ini current
   ```

4. Check readiness, the HTTPS smoke and saved records. Then restore the recorded dispatch state with the same reason/evidence form: `exit-recovery` if it was `normal`; if it was already `recovery`, `resume --class` only for each class it allowed, never opening a closed class.
5. Record the installed bundle, image IDs and migration head. Keep the old bundle and backup until the new release is accepted.

### Restart and stop checks

`compose stop` keeps containers and every project volume. After `compose up` with the same bundle, check:

- Containers run the manifest image IDs.
- The migration head is unchanged.
- The HTTPS root certificate matches the one already trusted.
- The dispatch permit and recovery state are as before the stop.
- Saved incidents and runs are unchanged.

Never use `down --volumes` on a retained release project.

### Scoped lab with release images

Use the disposable [integration lab](#start-the-isolated-lab) from an install directory to qualify reader, monitoring and writer separation with bundle images. Stop the core project first, because both use port 8443. Use a separate project and private `host.env`. `compose.release-lab.yaml` runs the executor and its initialization from the bundle backend image and selects `live_kubernetes` collection. The lab scripts add the release overlays when these variables are set:

```sh
umask 077
export CLOUDOPS_LAB_PROJECT=cloudops-release-lab-OWNED_NAME
export CLOUDOPS_RELEASE_BUNDLE="$bundle" CLOUDOPS_HOST_ENV=/path/to/private/host-lab.env
unset RELEASE_BACKEND_IMAGE RELEASE_DB_IMAGE RELEASE_HTTPS_IMAGE
lab() {
  docker compose -p "$CLOUDOPS_LAB_PROJECT" --env-file "$CLOUDOPS_HOST_ENV" --env-file "$bundle/images.env" \
    -f compose.yaml -f compose.https.yaml -f compose.integration.yaml \
    -f compose.release.yaml -f compose.release-lab.yaml "$@"
}
uv run --project services/backend python scripts/bootstrap-integration.py
lab up -d --no-build --pull never --wait --wait-timeout 240 api worker executor https
uv run --project services/backend python scripts/probe-lab-credentials.py
```

- Credentials stay owner-only under the install directory's ignored `tmp/e01-integration`; the scripts apply `umask 077` in release mode.
- The scripts refuse release mode without an explicit new `CLOUDOPS_LAB_PROJECT`, for the default or retained lab projects, or with an inherited `RELEASE_BACKEND_IMAGE`, `RELEASE_DB_IMAGE` or `RELEASE_HTTPS_IMAGE`.
- This lab omits the Alertmanager overlay, whose container cannot read owner-only files. The executor starts in recovery mode with every target disabled.
- `manage-local-lab.py` exits before any change when `CLOUDOPS_RELEASE_BUNDLE` is set for a retained source-built project. Use the owned recovery lab below for alert intake, Prometheus, KRR and recovery scenarios from the same bundle.

### Owned recovery lab with release images

`manage-local-lab.py` runs a new owned recovery lab from a verified version 2 bundle when `CLOUDOPS_LAB_PROJECT` is `cloudops-release-recovery-NAME` (1-24 lowercase letters or digits) and `CLOUDOPS_RELEASE_BUNDLE` names the bundle. Compose settings, limits, credentials, containment and guards match the source-built recovery lab; only image sources change:

- `compose.lab-release.yaml` is added last. It runs the API, worker, observer, executor, migration, dispatch administration and test services from the bundle backend image, the HTTPS proxy and PostgreSQL from the bundle, and KRR from `lab-images.env`, all with `pull_policy: never` and no build.
- `start` builds nothing. It checks that every loaded bundle image has the manifest ID, `linux/amd64` and, for built images, the manifest revision label. It points the lab's source-hashed sample and recovery tags at the bundle images and imports them into the owned K3s node, refusing when a tag already names a different image.
- The first `start` binds the lab marker to the bundle revision and manifest SHA-256. Later `start` and `resume` refuse a different bundle or a changed `images.env` or `lab-images.env`; install a new bundle into a new project.
- K3s, Prometheus, Alertmanager and kube-state-metrics stay pinned by digest; start verifies and pulls by digest. K3s still pulls its own pinned system images.
- Alertmanager keeps the lab's root user with only `DAC_OVERRIDE`, so it can read the owner-only sender token and CA copy.
- The project directory is `tmp/cloudops-release-recovery-NAME` under the install directory. Retained source-built projects, inherited `RELEASE_*` image variables and `CLOUDOPS_RELEASE_RESTORE` are refused.

From the install directory, after `verify --loaded`:

```sh
umask 077
export CLOUDOPS_LAB_PROJECT=cloudops-release-recovery-NAME CLOUDOPS_RELEASE_BUNDLE="$bundle"
unset RELEASE_BACKEND_IMAGE RELEASE_DB_IMAGE RELEASE_HTTPS_IMAGE RELEASE_KRR_IMAGE \
  RELEASE_SAMPLE_IMAGE RELEASE_RECOVERY_HEALTHY_IMAGE RELEASE_RECOVERY_BAD_IMAGE_IMAGE
lab="uv run --project services/backend --frozen python scripts/manage-local-lab.py --project $CLOUDOPS_LAB_PROJECT"
$lab preflight
$lab start
$lab recovery-config
```

Then follow the [recovery qualification](evidence/e10-s3/README.md#recovery-qualification) and trial flow and the [evaluation campaign](system-design/evaluation.md) with this project selected. `scripts/release_scenarios.py` accepts recovery reset receipts from this project, and the campaign binds the project selected by `CLOUDOPS_LAB_PROJECT`.

### Diagnosis campaign preparation

Before freezing a diagnosis campaign:

- Using the same private lab Compose configuration, run the `migrate` service as a trusted maintenance process with `python -m cloudops.entrypoints.cli knowledge-index --root /workspace --json`. The reviewed corpus is mounted read-only at `/workspace/runbooks`. Check `knowledge-status --json` reports `ready` with catalog search and retrieval available, and keep the secret-free result. The API and worker do not index at startup. See [knowledge](system-design/knowledge.md).
- Collect current and previous logs in a separate scenario calibration. A kubelet response containing `unable to retrieve container logs for ...` can arrive with HTTP 200; it is a runtime source failure, classified as unavailable, not application log evidence. A missing required source still blocks its assessment and scoring. Resolve the runtime limitation before declaring a new cohort ready; do not waive it or rewrite an earlier result.

### Optional local diagnosis gateway

On Docker Desktop, compose `compose.diagnosis.yaml` followed by `compose.diagnosis-gateway.yaml` to reach an owner-run Windows gateway listening only on `127.0.0.1:20128`. On Linux, including the EC2 lab, the overlay maps `host.docker.internal` to the Docker bridge address, so the forwarder reaches port 20128 there only if an authorized reverse tunnel listens on it; the repository does not provide that tunnel. Verify reachability on the actual host before qualification. Keep the profile URL `http://localhost:20128/v1` with explicit `allow_insecure_loopback: true`.

- The digest-pinned, unprivileged forwarder publishes no ports, has no mounts or credentials and listens only on its network namespace's loopback. Workers, including `compose run --rm` one-shot workers, join that namespace. The API stays on the ordinary network with only the secret-free diagnosis configuration. Inspect environment and mounts before live work.
- Keep the ordinary worker stopped during a campaign; start only `diagnosis-gateway` and the finite worker phases, and stop the forwarder afterwards. Load or pull its exact image digest separately and keep its image ID and advisory result with the candidate; it is not in the core or lab archives.
- For a WSL NAT driver, a private WSL-loopback relay can bridge through Docker Desktop to `host.docker.internal:20128` without publishing a host port. Record the relay's source hash, pinned forwarder image and listener inspection. Do not rebind the Windows gateway to a public interface or change firewall/profile trust.
- Endpoint compatibility alone does not qualify diagnosis. A model combo must keep its qualified member set and routing strategy; changing either requires new qualification.

### Dependency advisories

Each candidate records fresh locked npm, Python and image advisory results with applicability and disposition in its release evidence. A remaining development-only advisory must be absent from the runtime images and compiled web output, and must name its owner and release gate. A zero production-package audit is not a container/OS vulnerability scan or a complete security assessment.

## Backup and restore

A restore returns the database to a known cutoff; anything after it is lost. Write paths stay closed until trusted reconciliation. Three authorities live outside PostgreSQL, so a database backup never contains them and a database restore never restores them:

- the host dispatch permit (`job_dispatch` volume);
- the executor journal (`executor_authority` volume);
- the executor pin (`executor_identity` volume).

Run every trusted command on the deployment host as the deployment root. No application role has a maintenance, permit or enablement endpoint. Never back up, copy or replace the executor journal or pin as part of an application restore. The restore invariants are in [recovery and runtime](system-design/recovery-and-runtime.md#restore-invariants).

### Restore and restart

This is the source-built lab procedure. For a release installation use [release backup and restore](#release-backup-and-restore), which applies the same order with the `restore-admin` service.

1. Enter host dispatch recovery with **every class denied** and gateway recovery through the deployment-root CLI for **all configured UIDs**. Stop API, worker and observer before restoring application data. Preserve the executor authority and identity volumes and the Kubernetes identity.
2. Restore the known application backup. Before starting the API, run the current image's `cloudops.entrypoints.cli revoke-all-sessions`; this removes sessions resurrected by an older snapshot without hand-editing rows. Apply required migrations and synchronize scope through the CLI.
3. In a trusted maintenance context that owns the host permit and can reach the gateway Unix socket and restored database, run `python -m cloudops.entrypoints.recovery_restore`. It requires a closed host permit and root-peer `target_status` showing every gateway target quarantined, including targets absent from restored rows. It revokes restored sessions and reviews, invalidates pending approval authority and retires restored recovery jobs. An unmarked restored snapshot cannot prove no write. Other trusted root maintenance must stay idle meanwhile.
4. Restart the executor and API in independent quarantine. Inspect actual target state, retained unknown attribution and root audit receipts. Do not infer readiness from restored rows.
5. Establish current UID/fence/health proof, explicitly enable each target, explicitly exit recovery mode, and only then resume workers and product writes. Users sign in and read current records and plans; a new write needs a fresh explicit approval. Old-epoch work cannot authorize a write.

Migration `0003_e01_consumers` adds eight feature tables and a source column, preserves foundation records and labels old workloads `development_fixture`. Its downgrade removes new feature data and does not undo lifecycle values or Kubernetes effects; use a quarantined backup restore rather than an application rollback.

### Release restore scope and Compose files

The release procedure applies to an installation with the scoped writer topology. Start from the [release package](#start-and-stop) `compose` function and add:

- `-f compose.integration.yaml -f compose.release-lab.yaml` for the executor, its journal and the writer and reader scope;
- `-f compose.restore-admin.yaml` for the trusted `restore-admin` cleanup service, which uses the installation database `cloudops`.

Drills must not touch application data. Run them in a separate disposable project and add `-f compose.release-restore.yaml` last; it points every service, including `restore-admin`, at `cloudops_restore_test`. Below, set `database=cloudops` for an installation or `database=cloudops_restore_test` for a drill. Writer target UIDs are in the lab directory's `writer/workloads.json`.

**Core-only installation (no executor).** It has no writer, journal or recovery executions, because a plan cannot be proposed without an executor. Skip restore steps 2 and 6 and the reconciliation section. After the database restore, run `compose run --rm --no-deps api python -m cloudops.entrypoints.cli revoke-all-sessions`, then `compose run --rm --no-deps api python -m cloudops.entrypoints.diagnosis_recovery`; the API service already mounts the permit read-only. Restore host dispatch to the saved state afterwards. `scripts/probe-release-core-restore.py` qualifies this path in a disposable core project with `compose.release-core-restore.yaml`.

### Release backup and restore

#### Back up

A backup is a consistent `pg_dump` plus a manifest. Take it while the application runs, and store both privately outside every install directory.

```sh
database=cloudops
lab_dir=/path/to/install/tmp/e01-integration   # reader/writer scope of this installation
mkdir -m 700 backup
compose run --rm -T dispatch-admin status > backup/permit.json
compose exec -T executor python -m cloudops.features.recovery.maintenance status > backup/executor.json
compose exec -T executor sha256sum /run/cloudops-executor-identity/identity.json > backup/pin.sha256
compose exec -T executor python -c "import json,sqlite3; db=sqlite3.connect('file:/var/lib/cloudops-executor/authority.sqlite?mode=ro', uri=True); print(json.dumps(db.execute('select id, state from attempts order by rowid').fetchall()))" > backup/journal-attempts.json
compose exec -T api alembic -c services/backend/alembic.ini current > backup/migration.txt
compose exec -T db psql -U cloudops -d "$database" -At -c "select now(), pg_current_xact_id()" > backup/cutoff-before.txt
compose exec -T db pg_dump -U cloudops -d "$database" -Fc > backup/database.dump
compose exec -T db psql -U cloudops -d "$database" -At -c "select now(), pg_current_xact_id()" > backup/cutoff-after.txt
sha256sum backup/database.dump "$lab_dir/writer/workloads.json" "$lab_dir/reader/workloads.json" > backup/sha256.txt
cp "$bundle/manifest.json" backup/bundle-manifest.json
```

`pg_dump` reads one transaction snapshot, so the cutoff lies between the two recorded transactions. The manifest names the cutoff bounds, dump SHA-256, PostgreSQL version and migration head, bundle revision and image IDs, project, writer target UIDs, reader and writer scope digests, executor deployment ID, pin digest and journal attempt list, and the permit authority, generation and mode. For drills, `scripts/probe-release-restore.py cut` writes these as `ReleaseRestoreManifest/v1` with per-table and per-row digests and evidence SHA-256 values, and refuses a cutoff whose non-volatile table digests changed during the dump.

#### Restore

Use a reason and a ticket or receipt reference as evidence for every trusted change.

1. Save the dispatch state, then close dispatch:

   ```sh
   compose run --rm -T dispatch-admin status > restore/permit-before.json
   compose run --rm dispatch-admin enter-recovery --reason "Restore <cutoff>" --evidence "<ticket>"
   ```

2. Quarantine every configured writer target, one `--target` per UID, including every UID:

   ```sh
   compose exec -T executor python -m cloudops.features.recovery.maintenance enter_recovery \
     --target <UID-1> --target <UID-2> --reason "Restore <cutoff>" --evidence "<ticket>"
   ```

   Continue only if the result reports `"status": "applied"`.

3. Stop `worker`, `api`, `https` and `observer`. Keep `db` and `executor` running so the journal, socket and quarantine stay available.

4. Verify the dump against its manifest. Then run `compose exec -T db pg_restore -U cloudops -d "$database" --clean --if-exists --no-owner < backup/database.dump`.

5. Run the migrations with `compose run --rm --no-deps migrate`.

6. Retire restored authority:

   ```sh
   compose run --rm --no-deps restore-admin
   compose run --rm --no-deps restore-admin cloudops.entrypoints.diagnosis_recovery
   ```

   The first command runs `cloudops.entrypoints.recovery_restore`. It refuses unless the permit is in recovery with every class denied and every gateway target is closed. It then:

   - deletes restored sessions and plan review receipts;
   - fails queued, held and running recovery, reconciliation and verification jobs;
   - marks each active execution `outcome_unknown` and keeps its target lock; an active execution whose result was already acknowledged becomes `manual_intervention` without the lock;
   - invalidates proposed plans, and approved plans whose executions it retired.

   Run it only while the application processes are stopped.

7. Start `api` and `https`. The worker may also start; it claims nothing while the permit is in recovery.

#### While quarantined

Workloads, incidents, runs, evidence and history stay readable. To investigate, resume only collection:

```sh
compose run --rm dispatch-admin resume --class collection --reason "Investigate after restore" --evidence "<ticket>"
```

- Proposals and approvals for every configured target return `409 target_quarantined`, including a UID with no restored execution rows. A restored lock returns `409 target_locked`.
- Restarting the executor, repeating a maintenance request with the same `--request-id` (which returns its stored receipt) and rerunning `restore-admin` while the application is stopped write nothing to Kubernetes or the journal.
- The executor refuses a late dispatch. A retired epoch returns `target_quarantined`, even after the target is enabled again. Reusing an execution identity with different content returns `dispatch_conflict`.

#### Reconcile and enable

1. **Record each target's current state:** Deployment UID, generation, replicas and readiness. Compare them with the journal attempts and restored execution history, and explain every difference before continuing.
2. **Enable each target** with the reconciliation record as evidence:

   ```sh
   compose exec -T executor python -m cloudops.features.recovery.maintenance enable_target \
     --target <UID> --reason "Reconciled after restore" --evidence "<reconciliation record>"
   ```

   Each call fences the Deployment with an annotation patch that tests UID and resourceVersion, then checks health. A target that is not fully ready or has no proof stays disabled, reporting `maintenance_state_changed` or `maintenance_proof_required`. Repair it manually first.

3. **Exit recovery mode:** `maintenance exit_recovery_mode` with every configured `--target`, a reason and evidence.
4. **Restore host dispatch to the saved state.** If it was `normal`, run `dispatch-admin exit-recovery`. If it was `recovery`, run `dispatch-admin enter-recovery` (this also closes any class resumed only for investigation), then `dispatch-admin resume --class` once per class in the saved state. Every command needs a reason and evidence.
5. **Users sign in again and read current plans.** A restored approval never executes; a new write needs a fresh proposal, review and explicit approval.

#### Unresolved authority loss

- A missing or replaced journal or pin makes the executor refuse to start with "Pinned executor authority is missing or changed".
- If the pin changes while the executor runs, its admissions return `503 authority_unavailable`.
- With the executor down, the application returns `503 executor_unavailable` and no maintenance channel exists.
- Failed fence proof, or health that cannot be established, keeps the target quarantined.

In every case, do not initialize a new authority over retained history and do not enable a target without proof. Handle affected incidents manually outside the product; records stay readable. Recovery requires the original journal and pin, or a deployment-owner reconciliation of the writer scope.

#### Restore qualification driver

Run from a verified install directory on Linux with `CLOUDOPS_LAB_PROJECT` (a new project), `CLOUDOPS_RELEASE_BUNDLE`, `CLOUDOPS_HOST_ENV` and `CLOUDOPS_RELEASE_RESTORE=1` set. The scripts then add `compose.restore-admin.yaml` and `compose.release-restore.yaml`. Run `scripts/bootstrap-integration.py`, then these phases with the Operator and Viewer passwords on stdin:

```sh
probe=(uv run --project services/backend --frozen python scripts/probe-release-restore.py)
"${probe[@]}" prepare                    # standby target, accounts, CA, baseline receipt
"${probe[@]}" reconcile --label initial  # first explicit enablement
"${probe[@]}" cut d1                     # proposed plan
"${probe[@]}" cut d2                     # approved, not dispatched
"${probe[@]}" cut d3                     # dispatched and acknowledged
"${probe[@]}" activity                   # post-cutoff records and live snapshot
"${probe[@]}" restore d1                 # then d3, then d2 (journal ahead of the database)
"${probe[@]}" reconcile --label after-d2 --dispatch-exit --prove-failure checkout-standby
"${probe[@]}" fresh                      # one new approved execution
"${probe[@]}" late-writer                 # a real admitted patch held past a real fence
"${probe[@]}" manual-exit                # authority loss keeps quarantine
```

- `prepare` applies `config/lab/restore-standby.yaml`, adding a second healthy writer target with no execution history.
- `--prove-failure` scales that target to zero before enabling it, a deliberate out-of-protocol lab action. It records the denied enablement, then restores one replica.
- `late-writer` runs `scripts/probe-late-writer.py` inside the executor. It delays one admitted scale patch, fences with `release_uncertain_target`, then releases the patch, which Kubernetes must reject. The unknown outcome stays in the journal and the application.
- `manual-exit` deletes the project's executor pin. Run it last and only in a disposable project; every destructive phase refuses a project it did not prepare.

Receipts go to the ignored `tmp/release-restore/`; dumps, cookies and other private files go to `tmp/release-restore/private/`. The [restore qualification receipts](evidence/e10-s5-restore/README.md) record one run with release images.

## EC2 release lab

The single-host EC2 lab (OpenTofu, one owned Linux instance) is documented in [deploy/ec2/README.md](../deploy/ec2/README.md). Build the release package outside EC2 and follow the owned-lab procedures above for scoped K3s, monitoring and writer inputs. The local diagnosis gateway reaches a model there only through an authorized reverse tunnel; see [optional local diagnosis gateway](#optional-local-diagnosis-gateway).

## Troubleshooting

| Symptom | Action |
| --- | --- |
| `migrate` fails; API/worker not ready | Inspect `docker compose logs migrate`, fix configuration or the migration, rerun `docker compose run --rm migrate` and `docker compose up -d`. Never mark a revision applied or delete the database to bypass it. |
| Queued Runs stay queued and explain a dispatch pause | Until the permit exists the worker claims nothing; issue the fresh-install permit (README). If dispatch is in recovery, `resume --class ...` or `exit-recovery` through `dispatch-admin`. |
| Login or mutation returns `403 origin_denied` | The browser URL does not match `WEB_ORIGIN` exactly. Use `http://localhost:5173` even if Vite prints `127.0.0.1`. |
| Startup rejects browser configuration | Check the origin spelling and `COOKIE_SECURE` pairing in [browser session configuration](#browser-session-configuration-and-https-handoff). |
| Proposals return `409 target_quarantined` or `target_locked` | Expected after restore or an unknown outcome. Reconcile with root maintenance proof; no application action unlocks a target. |
| Executor refuses to start: "Pinned executor authority is missing or changed" | Do not reinitialize. Recover the original journal and pin; see [unresolved authority loss](#unresolved-authority-loss). |
| Lab `load`/`fault` blocked by containment | Allocatable capacity or cgroup proof failed. Free host resources; never patch Node capacity. |
| Lab credential expired | `renew reader`, `renew monitoring` or `renew writer`, then `resume` or `start`. |
| Previous logs missing | The runtime no longer retains the terminated attempt. The gap stays explicit; inspect sooner after the fault. |
