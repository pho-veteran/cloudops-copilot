# Knowledge

Knowledge supplies reviewed runbook methodology: how to investigate a symptom family and what a recovery template means. It stays separate from two other things:

- **Telemetry citations.** A runbook reference (`KnowledgeRef/v1`, `kind=runbook`) never replaces or is relabelled as an E04 evidence citation. A runbook hit does not establish a fact about the workload.
- **Recovery authority.** A runbook, its applicability or a trusted template context is never a diagnosis, an execution approval or proof of eligibility.

Retrieval is PostgreSQL English full text over an immutable index. No model, embedding endpoint or PostgreSQL extension is required, and semantic retrieval is not configured. The index is opt-in: only the trusted CLI builds it, with no startup indexing, file watcher or background job. Once it exists, the default persisted app serves the catalog to both roles, Operators can request Run guidance, and the diagnosis worker pins its own guidance. The `?simulation=1` demo stays separate from these APIs.

## Runbook corpus

The reviewed release corpus is Markdown under `runbooks/` plus the manifest `runbooks/catalog.json`. The corpus is input only: it is not an index, retrieval service, browser editor or recovery executor.

### Catalog contract

`runbooks/catalog.json` is `RunbookCatalog/v1`:

- The top level has exactly `schema_version` and `documents`. Unknown fields are rejected.
- Each document has a stable lowercase `document_key` (≤ 64 characters), an explicit string `version` (≤ 64), an English `title` (≤ 200), a repository-relative `source_path` under `runbooks/` (≤ 256), `guide_kind` (`diagnosis` or `recovery_template`), unique `tags` (≤ 16, each ≤ 64), `applicability` and `provenance`.
- `applicability.kind` is `Deployment`. `symptom_families` uses the E04 family IDs; an empty list means generally applicable, and null or missing applicability is invalid. Diagnosis guides have an empty `recovery_templates` array. Recovery guides declare at least one of `restore_deployment_template`, `set_memory_profile`, `scale_deployment`.
- `provenance.source_revision` is the reviewed application commit and `reviewed_at` the actual review date. Approval, digest, chunk, index and generation fields are importer-owned and must not be supplied.

### Release guides

The release check requires exactly five diagnosis guides and three recovery-template guides:

| Key | Version | Kind | Family / template | Title |
| --- | --- | --- | --- | --- |
| `crashloop-startup` | 1 | diagnosis | `crashloop_startup` | Investigate CrashLoop and startup failures after a change |
| `oom-restarts` | 2 | diagnosis | `oom_restarts` | Investigate OOM and repeated restarts |
| `traffic-latency-errors` | 2 | diagnosis | `traffic_latency_errors` | Investigate traffic, latency and error increases |
| `pending-unschedulable` | 1 | diagnosis | `pending_unschedulable` (manual-only) | Investigate Pending and unschedulable Pods |
| `image-pull` | 1 | diagnosis | `image_pull` (manual-only) | Investigate image pull failures |
| `restore-deployment-template` | 1 | recovery_template | `restore_deployment_template` | Review a known-good Deployment template restore |
| `set-memory-profile` | 1 | recovery_template | `set_memory_profile` | Review a bounded memory profile change |
| `scale-deployment` | 2 | recovery_template | `scale_deployment` | Review bounded Deployment scaling |

Seven guides record review against source revision `6c8eea37` on 2026-11-11; `scale-deployment` v2 records `d395c541` on 2026-11-12. Provenance records a source review, not independent human approval or runtime recovery. The content review is in [knowledge58/content-review.md](../evidence/knowledge58/content-review.md); where one person reviewed, that limitation is recorded instead of an invented reviewer.

Pending and ImagePull have no recovery template. The restore and memory-profile guides were reviewed at `6c8eea37`, before restore and memory-profile execution existed, so their text still describes baseline context with `restore_not_implemented` and an unimplemented memory API. The implemented templates and their checks are in [recovery-and-runtime.md](recovery-and-runtime.md); a content update needs a new guide version under the [update rules](#update-a-guide). Scaling guidance documents the bounded `scale_deployment` path and its approval and verification limits.

### Bounds and corpus checker

Intake bounds are 100 documents, 256 KiB per file and 8 MiB per corpus. Sections over 4 KiB produce a checker warning (an editorial target; the importer chunks separately). Markdown stays inert-readable: text, headings, lists and static links. No HTML, scripts, external images, executable patches, raw logs, credentials or Secret/ConfigMap contents.

`scripts/check-runbook-corpus.py` uses only the Python standard library. It validates the manifest path before reading, then reads the validated sources with reads bounded at I/O and checked before and after reading. It rejects non-object catalogs, duplicate JSON keys, unknown or importer-owned fields, malformed types, path escapes, symlink/reparse traversal, non-regular files, invalid UTF-8, broken local links, oversize input and release-coverage gaps. `--no-release` checks schema-level fixtures without the eight-guide rule. `--baseline-root <copy>` compares same key/version content and metadata against a snapshot.

### Update a guide

1. Keep the stable key. Re-read the owning family or template documentation. Do not add a recovery template to Pending or ImagePull.
2. Increase `version` for any change to content or versioned metadata (title, source path, tags, applicability, review metadata). Never publish different bytes or metadata under the same key/version.
3. Use a real reviewed commit SHA and a real ISO review date. Do not claim unimplemented support, an independent reviewer or an approval that did not happen.
4. Run the checker and focused tests (commands in [Configuration and operation](#configuration-and-operation)).
5. For a version drill, run the checker with `--baseline-root` against a temporary copy: a same key/version change must report a conflict, and a version increase must pass while the original bytes stay unchanged. Never put a drill fixture in the release catalog.
6. Review the rendered text and local links and record the review under `docs/evidence/`. A green checker does not prove prose quality or recovery eligibility.

The checker computes SHA-256 over exact UTF-8 file bytes and a separate canonical metadata digest; the content digest changes only with content bytes. Paths are provenance, not identity, so moving a file is a versioned metadata change. The checker compares only against a supplied baseline, not Git history; the importer checks conflicts against every stored version.

## Immutable runbook index

The index turns one `RunbookCatalog/v1` snapshot into immutable PostgreSQL document versions, deterministic chunks and generation membership with an active-generation pointer. Only the trusted maintenance CLI captures or activates a corpus. There is no HTTP upload or index endpoint and no browser filesystem authority.

### Read API

Protected `GET` routes for Viewer and Operator (anonymous and expired sessions are denied): `/api/knowledge/documents` (current-generation catalog and search, paginated), `/api/knowledge/documents/{document_version_id}`, `/api/knowledge/chunks/{chunk_id}?document_version_id=<UUID>` and `/api/knowledge/index-status`.

Exact reads use immutable IDs and never fall back to a current version; retired versions and chunks stay readable. Content is stored as exact UTF-8 bytes and returned as inert text. Search ranks by weighted relevance (title, headings, body) with stable key/version/ID tie-breaks before pagination; every chunk projection includes its document title.

### Trusted index command

With the database migrated and `DATABASE_URL` set, from the repository root:

```sh
uv run --project services/backend python -m cloudops.entrypoints.cli knowledge-index --root . --json
uv run --project services/backend python -m cloudops.entrypoints.cli knowledge-status --json
```

`knowledge-index` takes the shared session-level PostgreSQL writer guard **before** reading sources. It captures one bounded snapshot, validates it, computes chunks and hashes, and commits the immutable rows and the active-generation pointer in one short final transaction. A concurrent writer fails fast with `index_busy` and the prior generation stays readable. A crash leaves an orphan attempt that the next successful writer marks interrupted.

Outcomes are `indexed`, `unchanged` (same source and configuration; existing document, version, chunk and generation IDs reused), `reactivated`, `index_busy` and `failed`; the last two exit non-zero. `--json` writes one receipt to stdout; diagnostics go to stderr. No database URL, source body or absolute host path is emitted.

`knowledge-status` is read-only and never scans sources. It reports `not_indexed`, `updating`, `degraded` or `ready`, the active generation, the latest attempt, last success and last check, retained history counts and read/search availability. A missing source tree does not make stored versions unavailable.

### Corpus updates and history

- The importer accepts any conformant corpus within the intake bounds. It does not apply the release eight-guide rule or local-link checks; run the corpus checker for that.
- The same `(document_key, version)` with different bytes or metadata is rejected against all retained history.
- Removing a document changes only current membership. Prior versions, chunks and generations remain, and history grows with each accepted version or generation. There is no retention or purge command; check `knowledge-status` counts and storage before any manual cleanup.

### Index limits and versions

- Chunker version `2`: heading-aware exact slices of at most 4 KiB, at most 200 chunks per document, heading ancestry kept even when levels are skipped. Long-section and UTF-8 boundary splitting are covered by synthetic tests because release sections are small.
- Search/ranking configuration version `2` adds chunk title weighting and relevance ordering. Reindexing builds a compatible generation without changing stored versions or old chunk identities.
- Migration `0010_knowledge_index` introduces `tsvector`/GIN.

## Run guidance

Run guidance selects runbook chunks for one persisted Run and stores the selection immutably (`features/knowledge/guidance.py`).

### Manual guidance API

`POST /api/incidents/{incident_id}/runs/{run_id}/knowledge` (Operator, Origin/CSRF) takes an empty body or `{}`. The server uses the stored Run question, window and incident/workload UID relationship; any browser-supplied query, consumer, applicability or workload field is rejected. `GET` on the same path (both roles) returns `not_selected` (no successful manual request), `saved` (one immutable selection and its retrieval result) or `unavailable` (legacy Run without captured request context, or no first index generation).

The first successful manual result, including `no_matches`, is kept. Repeating the request returns it, even after reindexing; fresh manual guidance needs a new Run. Infrastructure failures return typed errors and store nothing, so the Operator can retry.

### Retrieval result

`KnowledgeRetrieval/v1` has `mode=full_text`, status `matched`, `partial`, `no_matches`, `not_indexed` or `unavailable`, and names the generation, source digest, `query_version=websearch_english/v1`, `retrieval_version=full_text/v1`, chunker, search and ranking versions, scope, provenance, applicability and limitations. Bounds: query 1–2,000 characters (`invalid_guidance_query`), limit 1–10 chunks, default 10 (`invalid_guidance_limit`), at most 32 KiB of UTF-8 content. Count or byte truncation is explicit. Retrieval from the last good generation during a failed or unfinished update is labelled degraded.

Manual requests search diagnosis guides across all families and label applicability unverified; unknown family does not mean unrestricted eligibility, and pack coverage is never read as a diagnosis. Recovery-template guides are returned only with an explicit trusted server template context, which is not execution approval.

### Exact references

`KnowledgeRef/v1` identifies the document key, version and version ID, chunk ID, chunker version and content/metadata hashes. The resolver `GET /api/incidents/{incident_id}/runs/{run_id}/knowledge/selections/{selection_id}/chunks/{chunk_id}?document_version_id=<UUID>` checks the incident/Run relationship, selection membership, exact parent and hashes, and returns the stored document and chunk, never the current version. Reindexing, retirement and evidence expiry do not purge Knowledge history.

### Trusted consumers

Backend code calls the feature service inside its own transaction; identity comes from persisted Run relationships:

```python
from cloudops.features.knowledge.guidance import pin_guidance
from cloudops.shared.database import sessions

with sessions()() as db, db.begin():
    result = pin_guidance(
        db, incident_id, run_id,
        consumer="analysis", request_identity="server-owned-analysis-request-id",
        query="server-derived evidence question",
    )
```

`retrieve` is the bounded read without storing. Trusted selections have their own IDs and idempotency per `(Run, consumer, request identity)`. A manual no-match does not block a later trusted selection, and a manual selection never establishes a diagnosis. Entrypoints register models through `cloudops.entrypoints.metadata`.

### Persistence

Migration `0011_knowledge_selections` (after `0010_knowledge_index`) adds selections and generation-constrained chunk membership without rewriting incidents, Runs, evidence, catalog versions or saved resolutions. Downgrade refuses to drop saved guidance. The service stores guidance only and never changes incident, Run, plan or execution state.

### E06 and E09 handoff

- **Diagnosis (E06)** calls `pin_guidance` with `consumer="analysis"` and a server-owned request identity, resolving the persisted incident/Run UID and window rather than browser scope. A symptom family or recovery template may come only from trusted context. Exact references keep their runbook type when composed into context; they are never relabelled telemetry or replaced with current content. Context relevance, untrusted-content handling, model egress and the RCA lifecycle belong to diagnosis (see below).
- **Operations (E09)** reuses `GET /api/knowledge/index-status` (`get_knowledge_index_status`) under the existing session boundary. `retrieval_mode=catalog_full_text` and `semantic_mode=not_configured` describe the baseline. `last_checked_at` is the last trusted CLI source capture, not a watcher or source-health guarantee. `degraded`/`updating` can keep readable history and a last good generation; `not_indexed` has none. Broader health projections keep these semantics and never give a status client reindex authority. Index availability says nothing about evidence quality.

## Knowledge UI

The **Knowledge** route of the default signed-in app uses the catalog, exact-read and guidance APIs. Screens are recorded in [knowledge61](../evidence/knowledge61/acceptance.json).

### Catalog and reader

- Search the current generation with up to 2,000 characters and 16 comma-separated tags (AND). **Search** writes the filters to a validated hash route that document links keep. Empty results are shown differently from an unindexed or empty catalog; pagination follows the catalog API.
- A runbook view shows source, version, applicability, review provenance and content/metadata digests. Current membership is checked separately (one bounded read, since the catalog holds at most 100 documents), so a status or catalog error does not discard a historical read.
- **Download exact document** exports the stored UTF-8 text with a versioned filename. **Download provenance** exports document ID, version, source, applicability, review metadata, byte count and hashes as JSON.
- Content is inert plain text; Markdown, HTML, links, images and scripts are never activated. An exact chunk link focuses the chunk and shows its heading path, byte range, ID and hash; the full document stays expandable.

### Saved runbook guidance

On a selected persisted Run, both roles read **Saved runbook guidance**. An Operator chooses **Find guidance**; the UI sends an empty request, waits for the server acknowledgement and shows the saved selection. A saved no-match is still a selection. Failures need an explicit retry. Legacy Runs without captured scope, and refreshing a saved manual selection, need a new investigation Run.

Each citation goes through the Run- and selection-scoped resolver; a missing or mismatched reference shows an error and never substitutes current content. **Back to selected Run** keeps the selected Run and safe queue context. Refresh and sign-in keep only validated route fields; the session boundary clears protected caches and never replays **Find guidance**.

### Knowledge index panel

The same **Knowledge index** component appears in Knowledge and Connections. It shows full-text mode, semantic not configured, the active generation, last check and success, retained history and degraded/updating limitations. **Refresh index status** only reads status; corpus changes stay with the trusted CLI.

## Guidance in the diagnosis context

The diagnosis worker pins one trusted selection per Analysis (`consumer="analysis"`, `request_identity=<analysis id>`) before building the context, and a restart reuses it. The query depends on `DIAGNOSIS_CONTEXT_PROFILE`:

- `e06` (default): the stored Run question.
- `engine`: the deterministic detector's top family over the stored evidence, if it scores at least the detector threshold of 3.0, maps to that family's diagnosis-guide title as one quoted phrase (`engine.path.RUNBOOK_QUERIES`). Because every chunk is indexed with its document title, the phrase selects that guide's chunks. Without a qualifying family the Run question is kept. Before #173 analysis always used the Run question, which returned `no_matches` in every context of the R4 campaign (2026-11-28).

The guide never decides the family. Chunks enter the context as `K` aliases, are cited only in `runbook_citation_ids`, cannot support a finding alone, and are re-resolved against the pinned `KnowledgeRef`. Missing or denied guidance adds a limitation and diagnosis continues. Details: [diagnosis-engine.md#knowledge-guidance-in-the-context](diagnosis-engine.md#knowledge-guidance-in-the-context).

## Operation and acceptance

### Configuration and operation

Corpus check and focused tests:

```sh
uv run --project services/backend python scripts/check-runbook-corpus.py --root . --json
uv run --project services/backend pytest -q services/backend/tests_unit/test_runbook_corpus.py
uv run --project services/backend ruff check --config services/backend/pyproject.toml scripts/check-runbook-corpus.py services/backend/tests_unit/test_runbook_corpus.py
uv run --project services/backend ruff format --check --config services/backend/pyproject.toml scripts/check-runbook-corpus.py services/backend/tests_unit/test_runbook_corpus.py
```

Guidance tests need `TEST_DATABASE_URL` pointing to an owned database ending in `_test`:

```sh
pytest -q services/backend/tests/test_run_guidance.py services/backend/tests/test_permissions.py
```

Regenerate OpenAPI/TypeScript with `scripts/contracts.py --write` after contract changes.

The backend image does not copy `runbooks/`, and the API and worker neither mount nor re-read the corpus. Index in containers through the read-only overlay:

```sh
docker compose -f compose.yaml -f compose.knowledge.yaml build migrate
docker compose -f compose.yaml -f compose.knowledge.yaml run --rm -T --no-deps migrate \
  python -m cloudops.entrypoints.cli knowledge-index --root /workspace --json
```

### Local lifecycle acceptance

`scripts/probe-knowledge-index.py` checks authenticated read routes without changing the catalog. `scripts/probe-knowledge-lifecycle.py` checks interruption and restart against a newly migrated, empty, owned loopback database named `cloudops_pr64_*_test`, in a PostgreSQL container labelled `cloudops.task=pr64-review`. Set `DATABASE_URL`, `COOKIE_SECURE=false` and a loopback `WEB_ORIGIN` in the environment, never as arguments. The probe refuses other labels, non-local or non-test URLs and optimized Python. It restarts the named container, so nothing else may share it.

```sh
uv run --project services/backend python scripts/probe-knowledge-lifecycle.py \
  --container <owned-container> --output <sanitized-receipt.json>
```

It cleans up its sources and processes; the lab owner stops the container. It does not test UI, recovery or semantic retrieval. Receipts: [knowledge59](../evidence/knowledge59/README.md).

### Installed E05 acceptance

`scripts/probe-knowledge-acceptance.py` runs against a new disposable Compose project (`compose.knowledge-acceptance.yaml`: separate images, loopback ports 8012/5182, database `cloudops_knowledge62_test`; Compose must support `!override`, tested with 5.6.1) and a corpus copy outside the checkout. It refuses non-loopback origins, unowned containers, non-test databases, live collection and optimized Python, provisions only synthetic accounts and mutates only the disposable corpus. Use a disposable password of at least 12 URL-safe characters:

```sh
export KNOWLEDGE_ACCEPTANCE_CORPUS="$(mktemp -d /tmp/cloudops-knowledge62-corpus.XXXXXX)"
cp runbooks/* "$KNOWLEDGE_ACCEPTANCE_CORPUS/"
read -rs -p 'Disposable lab password: ' KNOWLEDGE_ACCEPTANCE_PASSWORD
KNOWLEDGE_ACCEPTANCE_ENV="$(mktemp)"
printf 'POSTGRES_PASSWORD=%s\nWEB_ORIGIN=http://127.0.0.1:5182\nCOOKIE_SECURE=false\nCOLLECTION_SOURCE_MODE=development_fixture\nCOLLECTOR_DELAY_SECONDS=0\n' \
  "$KNOWLEDGE_ACCEPTANCE_PASSWORD" > "$KNOWLEDGE_ACCEPTANCE_ENV"
docker compose --env-file "$KNOWLEDGE_ACCEPTANCE_ENV" -p cloudops-knowledge62 \
  -f compose.yaml -f compose.knowledge-acceptance.yaml up -d --build --wait api worker web

knowledge_probe() {
  printf '%s\n' "$KNOWLEDGE_ACCEPTANCE_PASSWORD" | \
    uv run --project services/backend python scripts/probe-knowledge-acceptance.py "$1" \
      --compose-file compose.yaml --compose-file compose.knowledge-acceptance.yaml \
      --env-file "$KNOWLEDGE_ACCEPTANCE_ENV" --project cloudops-knowledge62 \
      --corpus "$KNOWLEDGE_ACCEPTANCE_CORPUS" --base-url http://127.0.0.1:8012 \
      --web-origin http://127.0.0.1:5182 --output /tmp/cloudops-knowledge62-receipt.json
}
knowledge_probe prepare   # then check catalog and Run guidance in a separate browser lab tab
knowledge_probe mutate    # then check historical references and degraded Knowledge/Connections status
knowledge_probe finish

docker compose --env-file "$KNOWLEDGE_ACCEPTANCE_ENV" -p cloudops-knowledge62 \
  -f compose.yaml -f compose.knowledge-acceptance.yaml down --volumes
```

| Phase | Checks |
| --- | --- |
| `prepare` | Needs an unused receipt and unindexed database. Runs the frozen [16-positive/4-negative relevance set](../../scripts/fixtures/knowledge-relevance.json) with exact chunk references and ranks, both-role reads, Operator/CSRF/body boundaries, separate manual and trusted selections, and all ten diagnosis questions through normal manual admissions without family or template hints |
| `mutate` | Changes the corpus; runs the removed-current negative |
| `finish` | Retries indexing, restarts PostgreSQL/API/worker/web, rechecks both roles against captured selection/target/resolution hashes, creates a later Run and restores the release catalog |

Expected guide and section labels are frozen before execution. The probe does no ranking tuning and no model or embedding call. A failure keeps its receipt for inspection before any source change. `down --volumes` removes the test database and dispatch volume; delete the corpus copy and env file afterwards and keep credentials out of receipts. Results: [knowledge62](../evidence/knowledge62/README.md) and [../report/results.md](../report/results.md).
