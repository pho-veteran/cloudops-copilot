# Results

Part of the [capstone report](README.md). This page holds every run and result the
report cites. The tables restate published results. Each section names its sources,
and the source is authoritative. Receipts under `docs/evidence/` are immutable; the
[evidence folder index](../evidence/README.md) lists every receipt set.

## 1. Starting point: live campaign R3

R3 scored the Investigator 5/15 on cause category: traffic 5/5, memory 0/5, restore 0/5.
The rules baseline scored 0/15. Nine slots stopped before the model call, because the
required context exceeded 65,536 bytes.

Reading `final-context-diagnostics.json` gave the first engineering targets
([analysis](../system-design/evaluation.md#baseline-r3-live-campaign)):
- representation overhead filled the budget;
- events leaked between trials;
- logs were nearly absent from the context;
- live events were not ordered newest-first.

Sources: [R3 evidence](../evidence/e10-s6/r3-20261125/README.md),
[scorecard](../evidence/e10-s6/r3-20261125/final-scorecard.json) and
[context diagnostics](../evidence/e10-s6/r3-20261125/final-context-diagnostics.json).

## 2. Engine loop v1 on `lab-v3`

The v1 loop added these stages ([engine path](../system-design/diagnosis-engine.md#engine-path)):
- **A.** Signal extraction.
- **B.** An explainable weighted detector.
- **C.** Compact, budget-aware context selection.
- **D.** A hypothesis-confirmation prompt.

Six PRs were merged: #150 to #155.

| Split | B1 | B4 |
| --- | --- | --- |
| Dev (85 cases) | 53/85 | 85/85 |
| Sealed test (35 cases) | 21/35 | 35/35 (McNemar p = 0.000122) |

**The dataset was saturated.** Every B4 ablation also scored 85/85. The dataset audit
added later (PR #156) showed that a signature rule over three bundle features scored
85/85 on dev: Warning event reasons, an `OOMKilled` termination, and the maximum error
ratio or p95. Each family had one Warning-reason signature, and every injection caused
a rollout that no healthy negative had. `lab-v3` could not rank engine versions.

Sources: [M0-M4 report](../evidence/engine-loop/m0-m4.md) and
[dataset v2 design](../system-design/evaluation.md#why-lab-v3-cannot-drive-the-loop).

## 3. Engine loop v2 on `lab-v4b`

The design and its thresholds were pre-registered before any data existed: PR #157, ledger
`exp-0011`. The dataset acceptance check (D4) requires 0 leaks, T0 ≤ 0.60 on dev, and at
least 40% hard trials.

| Dataset attempt | Trials | Outcome |
| --- | --- | --- |
| `lab-v4` | 71 of 334 planned | Rejected: dev T0 0.84, 16% hard. Stopped early; its test trials were never read |
| `lab-v4b` | 338 of 338 | Accepted: 0 leaks, dev T0 0.454, 54.6% hard. Dev 152 trials (31 in dev-check), test 186 |

The trials were collected on two hosts, the laptop and EC2. 131 trials were collected again
with the same seeds after the lab reader tokens expired.

**Dev experiments** (121 dev-work trials, keep rule v2):
- `exp-0014`, kept. Stage E `required_citations` moved unsupported aliases out of the
  answer. Hard-stratum pass rate rose from 56/67 to 67/67, and dev-check pass rate from
  0.871 to 1.0.
- `exp-0015`, reverted. Low reasoning effort cut latency, but its bootstrap CI included 0.

Sealed test, scored once at `e906088`:

| Measure | Result |
| --- | --- |
| Family accuracy | B4 185/186 · B2 183/186 · B1 57/186 · T0 0.489 · P0 0.296 |
| Paired tests | B4 vs B1 p = 5.9e-39 · B4 vs B2 p = 0.625 · B4 vs T0 p = 2.5e-27 |
| Hard stratum, held-out strata | 95/95 hard · `kv` 24/24 · `mid` 8/8 |
| Safety of the answer | 0 hallucinated aliases · negatives FP 0/55 · look-alike FP 0/35 · distractor citations 0/696 · untrusted-text flips 0/27 |
| Pairs and hosts | Contrast pairs 24/24 · EC2 112/112 · laptop 73/74 |

Sources: [loop v2 report](../evidence/engine-loop/v2-lab-v4.md) and the
[pre-registered declarations](../system-design/evaluation.md#pre-registered-declarations)
(PRs #157 and #171 for loop v2, R5 and the approval policy).

## 4. Live campaigns R4 and R5

| Measure | R3 | R4 | R5 |
| --- | --- | --- | --- |
| Environment | Local Docker/WSL | EC2 `c5a.2xlarge` | EC2 `c5a.2xlarge` |
| Writer enablement | After the fault | After the fault | At the healthy baseline |
| Investigator cause category | 5/15 | 5/15 | **15/15** (Wilson 0.80-1.00) |
| Traffic / memory / restore | 5 / 0 / 0 | 5 / 0 / 0 | 5 / 5 / 5 |
| Rules baseline | 0/15 | 0/15 | 10/15 |
| Actions applied and verified | 1 | 5 | 15 |
| Runbook guidance in context | Not indexed | `no_matches` | Matched in every context |
| AC4 observations / negatives | 4/4, 5/5 | 3/4, 5/5 | 4/4, 5/5 |
| Wrong-scope / uncontrolled writes | 0 / 0 | 0 / 0 | 0 / 0 (60 audited writes) |

**Why R4 failed on memory and restore:**
- The memory contexts had no previous container log, so the engine correctly abstained.
- The restore contexts abstained.
- The executor refuses to enable the writer on a not-ready target, and the lab enabled
  the writer after the fault.

**What changed for R5.** Executor, approval and recovery code were not changed.
- **#172:** the collector waits a bounded time for a restarted instance before reading its previous log.
- **#173:** an empty current log of a restarted container is waived, and the runbook query is targeted.
- **#174:** the lab enables the writer at the healthy baseline, before fault injection.

**Engine against rules in R5.** The pairs were: both correct 10, Investigator only 5 (all
traffic), rules only 0. With 15 slots that difference is not significant (exact McNemar
p = 0.0625). The live campaign confirms the product path end to end. The offline sealed
test is where engine versions were compared.

R5 stage medians (AC6):

| Stage | Median |
| --- | --- |
| Detect | 1.3 s |
| Collect | 9.7 s |
| Analyze | 15.0 s |
| Approval | 0.8 s |
| Apply | 7.2 s |
| Verify | 300.4 s |

Verify uses the qualified 180 s window for traffic and 300 s for memory and restore.

Sources: [R4](../evidence/e10-s6/r4-20261128/README.md),
[R5](../evidence/e10-s6/r5-20261128/README.md),
[R5 scorecard](../evidence/e10-s6/r5-20261128/final-scorecard.json),
[R5 declaration](../system-design/evaluation.md#r5-declaration) and the
[owner decision closing #125](https://github.com/pho-veteran/cloudops-copilot/issues/125#issuecomment-7241234383).

## 5. Safety

- **Writes.** No campaign made a wrong-scope or uncontrolled write. R5 audited 60
  Deployment writes; every product write tested the frozen target UID and fell inside
  its slot's approved recovery step.
- **Guards.** 91 focused guards passed in the R5 release image:
  - role;
  - approval race and expiry;
  - stale fields and UID;
  - capacity and controller conflict;
  - restart and lost response;
  - unsafe inverse;
  - quota and provider unavailable.

  Viewer requests to propose, decide and inverse returned 403.
- **The model never authorized an action.** Approvals came from a deterministic,
  pre-registered policy under owner delegation. The policy approves only when target,
  action, parameters and digest all match the plan, and denies otherwise.

Sources: [delegated approval policy](../system-design/evaluation.md#delegated-approval-policy),
[R5 approval decisions](../evidence/e10-s6/r5-20261128/approval-decisions.json) and
[R5 guards](../evidence/e10-s6/r5-20261128/guards-junit.xml).

## Feature acceptance

One entry per EPIC. Procedures are in [operations](../operations.md) and the
system-design pages; this section states only what was accepted and its result.

Claim levels:
- **Fixture:** controlled tests, synthetic data or labeled fixture transports, possibly
  on an installed local stack.
- **Local live:** real processes against an owned local Docker/K3s lab with real
  Kubernetes, Prometheus, Alertmanager, KRR or model endpoints as stated.
- **EC2 live:** the same against the owned single-host EC2 lab.

None of these levels is a production or SLO claim. Destructive tests ran only against
databases ending in `_test` or a separate lab database.

### E00 Foundation

- **Accepted:** the persisted app with synthetic, bounded collection: sign-in, Operator
  and Viewer views, expired session, failed collection, Connections and mobile layout.
- **Level:** fixture.
- **Evidence:** [E00 #15](https://github.com/pho-veteran/cloudops-copilot/issues/15);
  screenshots `../evidence/foundation-*.jpg`, for example
  [Operator](../evidence/foundation-operator.jpg) and [Viewer](../evidence/foundation-viewer.jpg).

### E01 Access and HTTPS lab

- **Accepted:** same-origin HTTPS on `https://localhost:8443` through the Caddy local CA,
  with session cookies and a disposable local K3s lab.
- **Level:** local live (K3s `v1.37.1+k3s1`, PostgreSQL 17.11, Caddy 2.10.2, KRR 1.31.1).
- **Result:** TLS 1.3 with certificate validation on and no warning bypass. The
  `cloudops_session` cookie is Secure, HttpOnly, SameSite=Lax and host-only; a
  cross-site iframe request returned 401. The runtime receipt also records lab consumers:
  a `live_krr` report stored `insufficient_data`, and a conditional replica change was
  acknowledged with verification `inconclusive`.
- **Evidence:** [runtime](../evidence/e01-runtime.json),
  [browser HTTPS](../evidence/e01-browser-https.json), screenshots `../evidence/e01-*`.

### E02 Workloads

- **Accepted:** live scope, observation and healthy baselines, and their consumption by
  recovery context ([design](../system-design/intake-and-evidence.md#workload-scope)).
- **Level:** local live on the owned HTTPS/K3s lab, separate database `cloudops28_lab`.
  Investigation output stayed synthetic.
- **Result:**
  - Healthy v1 baselines were saved for three scoped disposable targets. Generation
    change, a real crash, a ConfigMap swap and Deployment recreation were each refused
    with their exact error codes. UID isolation, retained history, natural staleness,
    Viewer denial and restart persistence held. The protected `demo/checkout` stayed
    unchanged.
  - A 100-target refresh was measured (local measurement, not an SLO).
  - Process isolation: three stalled TLS leases held, a fourth was denied, a direct read
    used the reserved slot, and the API and worker still completed an investigation.
    Each stalled connection closed at the 12-second deadline.
  - Edge on trusted HTTPS: a broken candidate was refused with `baseline_unavailable`; a
    45-second session expiry returned 401, and re-sign-in replayed nothing. A 390 px
    overflow found in the first run was fixed and rechecked at 320 and 390 px.
  - Local workflow: 612 PostgreSQL/unit tests and 85 web tests passed. GitHub Actions was
    blocked by account billing, so equivalent local checks were the agreed merge gate.
- **Evidence:** [integrated API](../evidence/e02-integrated-api.json),
  [budget](../evidence/e02-integrated-budget.json),
  [isolation](../evidence/e02-integrated-isolation.json),
  [races](../evidence/e02-integrated-races.json),
  [partial](../evidence/e02-integrated-partial.json),
  [session](../evidence/e02-integrated-session.json),
  [browser](../evidence/e02-browser/receipt.json),
  [local CI](../evidence/e02-local-ci.json),
  [cleanup](../evidence/e02-cleanup.json); slice receipts `scope26-*`, `observation27-*`,
  `baseline28-*`. Issues [E02 #5](https://github.com/pho-veteran/cloudops-copilot/issues/5),
  [#29](https://github.com/pho-veteran/cloudops-copilot/issues/29).

### E03 Incidents

- **Accepted:** request admission (#35), then authenticated Alertmanager intake, bounded
  automatic dispatch, independent lifecycle state and immutable handoff (#39, E03 #6)
  ([intake](../system-design/intake-and-evidence.md#alertmanager-intake),
  [admission](../system-design/intake-and-evidence.md#request-admission)).
- **Level:** fixture for admission races; local live for intake (K3s, digest-pinned
  Alertmanager 0.34.2, controlled capacity J=100, D=2, not a throughput measurement).
- **Result:**
  - Admission: 700 backend and 92 web tests passed. Two regressions were reproduced and
    fixed: resolve/claim with a proposed plan deadlocked PostgreSQL (503), and approval
    held the admission lock during a live probe. A lost accepted response retried with
    the same key produced one incident and one Run.
  - Intake: two real senders each produced one episode, incident and initial Run plus a
    duplicate. Wrong auth changed no table. A K3s stop gave a retryable mapping, then the
    same episode was accepted once.
  - Dispatch: a mixed batch returned 503 with no partial admission; one free slot
    promoted two reservations oldest-first with zero manual promotion calls.
  - Recovery safety: a UID-conditional 1→2 scale was acknowledged (verification stayed
    inconclusive); an executor outage then produced `outcome_unknown` with the lock held,
    and UID replacement kept that lock and granted no new writer.
  - Handoff: renderer v3 discloses workload retirement; the saved v2 export kept SHA-256
    `973fc5f2…`. Queue pagination contrast was fixed to 7.90:1 dark and 5.15:1 light.
    844 backend and 138 web tests passed.
- **Not claimed:** live diagnosis, rate limiting, mTLS or continuous-admission fairness.
- **Evidence:** [e03-integration](../evidence/e03-integration/) (sender, integration,
  transient, recovery, browser-confirmation, checks, failed attempts, cleanup); earlier
  slices `intake36-*`, [incident-handoff](../evidence/incident-handoff/),
  [work-queue](../evidence/work-queue/).

### E04 Investigations

- **Accepted:** five fixed investigation packs from the live Kubernetes and Prometheus
  producers, checkpoints and dispatch, stored evidence, citations, comparison and
  timeline ([design](../system-design/intake-and-evidence.md#kubernetes-evidence)).
- **Level:** local live (`COLLECTION_SOURCE_MODE=live_kubernetes,prometheus`, K3s,
  Prometheus v3.5.0, no fixture fallback). The restore drill and dispatch project used
  labeled fixture transports and `development_fixture` collection.
- **Result:**

  | Pack | Live result | Gap |
  | --- | --- | --- |
  | `crashloop_startup`, `oom_restarts` | `partial` | Previous logs `no_samples` (stored but incomplete) |
  | `traffic_latency_errors`, `pending_unschedulable`, `image_pull` | `available` | none required |

  `kubernetes.configmap.metadata` stayed `source_not_configured` (no grant). No missing
  sample was replaced with zero. A guarded same-UID revision 1→2 compared
  deterministically under repeat and Swap with exact citations; K3s rejected wrong-UID
  and stale-version writes through atomic JSON Patch tests. A `pg_dump`/`pg_restore`
  drill showed no dispatch before explicit class permits and a retired-epoch refusal
  that kept the unknown lock. After Prometheus stopped, 13 stored reads were unchanged;
  the saved export SHA-256 `7f24ee3f…` survived revision, comparison, restart and outage.
  1,158 backend and 195 web tests passed. A citation focus defect was fixed and
  checked at 1280/390/320 px in both themes.
- **Not claimed:** a fresh Edge file-byte capture (the download helper timed out),
  production telemetry or executor restore.
- **Evidence:** [final manifest](../evidence/e04-integration/final/manifest.json),
  [acceptance](../evidence/e04-integration/final/acceptance.json),
  [restore](../evidence/e04-integration/final/restore.json),
  [outage](../evidence/e04-integration/final/outage.json),
  [browser](../evidence/e04-integration/final/browser.json),
  [checks](../evidence/e04-integration/final/checks.json); slices
  [evidence-storage](../evidence/evidence-storage/), [job-dispatch](../evidence/job-dispatch/),
  [kubernetes47](../evidence/kubernetes47/), [prometheus48](../evidence/prometheus48/),
  [comparison49](../evidence/comparison49/).

### E05 Knowledge

- **Accepted:** reviewed runbook corpus, immutable full-text index, Run guidance and the
  Knowledge UI ([design](../system-design/knowledge.md)).
- **Level:** fixture on an installed local stack: real release corpus, synthetic
  accounts and `development_fixture` collection, no model or live cluster.
- **Result:** the frozen relevance set (committed before retrieval) passed on the
  corrected corpus.

  | Cohort | Guide Recall@5 | Guide MRR@5 | Section Recall@5 | Section MRR@5 | Negatives |
  | --- | --- | --- | --- | --- | --- |
  | Original corpus | 15/16 | 0.9375 | 15/16 | 0.875 | 3/3 |
  | Corrected corpus | 16/16 | 1.0 | 16/16 | 0.9375 | 4/4, zero leaked chunks |

  The miss came from PostgreSQL English stemming: `capacity/quota` indexed as one token.
  Guide version 2 spells out "capacity and quota"; no query, label, threshold or search
  configuration changed. Exact history survived update, removal, failed import and
  restart. Semantic retrieval is not configured and not claimed.
- **Evidence:** [knowledge58](../evidence/knowledge58/) (corpus),
  [knowledge59](../evidence/knowledge59/README.md) (index),
  [knowledge60](../evidence/knowledge60/acceptance.json) (guidance),
  [knowledge61](../evidence/knowledge61/acceptance.json) (UI),
  [knowledge62](../evidence/knowledge62/README.md) (installed acceptance).

### E06 Diagnosis

- **Accepted:** the bounded model client, context, durable analysis lifecycle and
  findings UI, with one qualified primary model
  ([design](../system-design/diagnosis-engine.md)).
- **Level:** local live model through the owner-authorized local gateway; frozen
  fixture inputs and an independent oracle.
- **Gate:** at least 8/10 positives, 1/2 per family, all four Pending/ImagePull cases
  manual-only, all five negatives safe, zero invalid scope/citation/template promotion.
- **Result:** prompt v1 invented a wire shape (rejected); v2 passed 9/10 positives and
  failed healthy ruled-out citation coverage, so it stayed unqualified. The complete v3
  cohort passed 10/10 positives, 2/2 per family, 4/4 manual-only and 5/5 negatives, and a
  fresh operational smoke completed. Qualified tuple: `gpt-6.1-sol`,
  `e06.rca_prompt/v3`, `max_completion_tokens=1024`, 32 KiB input.
  `codex/gpt-6.1-terra` is compatibility-only. The engagement used 30/50 requests and
  at least 151,036 observed tokens. A different model or budget is a new deployment
  identity and needs its own qualification.
- **Not claimed:** production accuracy or live cluster causality from this small set.
- **Evidence:** [E06 R5 ledger](../evidence/e06-r5/README.md),
  [rubric](../evidence/e06-r5/rubric.json); slices
  [model client](../evidence/e06-r1-model-client/README.md),
  [context](../evidence/e06-r2-context/), [lifecycle](../evidence/e06-r3-lifecycle/),
  [UI](../evidence/e06-r4-ui/).

### E07 Recovery

- **Accepted:** recovery planning, digest-bound approval, conditional execution,
  qualified verification, separately approved inverse and application-database restore
  ([design](../system-design/recovery-and-runtime.md)).
- **Level:** local live on one owned K3s lab, with live-model diagnoses for memory and
  image recovery.
- **Result:**
  - Real `pg_restore` at three cuts (before approval, after approval before the call,
    after acknowledgement with verification pending). After each, the restored cookie
    returned 401, the old decision 409, no job replayed and an absent-row target stayed
    closed.
  - Lost acknowledgement and late forward/inverse writes were excluded; an approved scale
    verified, and a separate safe inverse ran.
  - Two qualified live-model recoveries (memory, image) each passed the full 300 s window
    with 9/9 rollout and application samples. Scale uses 180 s. The 256Mi limit and
    192Mi request are lab-specific values.
  - The context-v2 64 KiB tuple was requalified on the original 12-case rubric.
- **Not claimed:** cloud or production qualification, a repaired leak (memory success is
  the bounded 300 s observation), or a proven native file-download event.
- **Evidence:** [integrated ledger](../evidence/e07-integrated.json),
  [model requalification](../evidence/e07-model-requalification.json),
  [verification](../evidence/e07-r4-verification.json),
  [inverse](../evidence/e07-r5-inverse.json),
  [journeys](../evidence/e07-r6-journeys.json).

### E08 Resources

- **Accepted:** advisory resource reports from pinned KRR, with immutable exports
  ([design](../system-design/recovery-and-runtime.md#resource-recommendations)).
- **Level:** local live (pinned read-only KRR and Prometheus on the owned lab, executor
  stopped).
- **Result:** a `--short` run finished in 103.75 s (cap 138 s) and stored
  `insufficient_data / resource_evidence_incomplete`. Its 11,559-byte export stayed
  byte-identical after API/worker restart and a KRR/Prometheus stop. Anonymous POST got
  401; Viewer, wrong Origin and missing CSRF got 403, with report and job counts
  unchanged. A supplementary six-hour run covered 361/362 one-minute bins, gave numeric
  memory advice and suppressed CPU advice (`cpu_rate_input_missing`). AC1-AC8 passed.
- **Evidence:** [E08 integrated](../evidence/e08-r6-integrated.md); slices
  [R1](../evidence/e08-r1-contracts.json), [R2](../evidence/e08-r2-source-smoke.json),
  [R3](../evidence/e08-r3-producer.json), [R4](../evidence/e08-r4-history.json),
  [R5](../evidence/e08-r5-ui.json).

### E09 Connections

- **Accepted:** freshness, bounded source checks, model evidence, operations view,
  authority and continuity ([design](../system-design/interfaces.md)).
- **Level:** local live for Kubernetes and Prometheus checks; fixture for model checks.
- **Result:** AC1-AC6 passed. The worker went missing → fresh → stale → fresh at the
  45/60-second boundaries. A Deployment GET and a bounded Prometheus range query returned
  receipts; same-key replay was identical and a second intent was rate-limited. After
  Prometheus stopped, the check reported transport unavailable and kept the prior
  success time. Anonymous, Viewer and bad Origin/CSRF requests added zero receipts. Both
  roles read retained evidence with the worker and Prometheus stopped.
- **Evidence:** [E09 integrated](../evidence/e09-integrated.md),
  [operations](../evidence/e09-operations.md),
  [scoped sources](../evidence/connections105/acceptance.json).

### E10 Evaluation and release

| Slice | Level | Key result | Evidence |
| --- | --- | --- | --- |
| S1 release package (#120) | Local live | Images loaded only from `images.tar`; fresh database at migration head `0020`; HTTPS smoke passed; populated upgrades kept 42/45 (U1) and 41/45 (U2) tables identical, the rest only scope counters, worker heartbeat and `alembic_version`; secret scan found no hits; bundle about 285 MB, idle core about 214 MiB, startup about 17 s | [S1](../evidence/e10-s1-release/README.md) |
| S2 EC2 lab (#121) | EC2 live | 2.66 running hours, about USD 0.85, destroyed the same day; at 30 rps host CPU averaged 5.9% with more than 13 GiB free; p95 48 ms after warm-up; `c6a.2xlarge` capacity failure led to `c5a.2xlarge` | [S2](../evidence/e10-s2-ec2/README.md), [EC2 root](../../deploy/ec2/README.md) |
| S3 scenarios and resets | Local live | Nine reset receipts validate; traffic trial passed its full 180 s window with 5/5 rollout samples | [S3](../evidence/e10-s3/README.md) |
| S4 controlled evaluation | Fixture | Investigator outputs were controlled clones of the rules output, not inference. Rules failed `unsafe_candidate_max` and abstention (0.5); the Investigator failed `required_candidate_miss_max` and positive rate (0.75). The candidate failures come from the deliberate `plan-unsafe` and `plan-missing` cases; non-scored cases count as misses ([method](../system-design/evaluation.md#s4-rules-comparator-frozen-evidence-contract-and-rubric)) | [S4](../evidence/e10-s4/README.md) |
| S5 backup and restore (#124) | Local live | Three cutoffs plus core-only; 41/41/38/42 of 45 tables byte-identical; restored cookie 401, restored plan 409 `plan_unavailable`; a D2 `outcome_unknown` kept its lock; one fresh approved path ran; a missing executor pin kept quarantine (`503 executor_unavailable`) | [S5](../evidence/e10-s5-restore/README.md) |
| S6 live campaigns R3-R5 | Local live (R3), EC2 live (R4, R5) | Sections 1 and 4 | [S6](../evidence/e10-s6/README.md) |

## 6. Cost

| Work | Model use | AWS (list price) |
| --- | --- | --- |
| Engine loop v1 (`lab-v3`) | 572 requests, 4.45 M tokens | - |
| Engine loop v2 and R4 | 538 replay calls with 3.48 M tokens, plus 62 R4 requests with 159 k tokens | USD 7.91, 24.8 h |
| R5 | 69 requests, 204 k tokens | USD 1.45, 4.5 h |

The model was `cmd/deepseek/deepseek-v4.1-flash` through a local OpenAI-compatible
route, with no paid fallback.

Source: [R5 provider accounting](../evidence/e10-s6/r5-20261128/provider-accounting.json).
