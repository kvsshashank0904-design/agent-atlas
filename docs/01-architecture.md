# ATLAS — High-Level Architecture (Task 5)

*Status: design. A lean subset (trace + contracts + diff CLI) shipped as v0.1 on 2026-12-10; see `02-plan.md`. Update this file whenever the design changes.*

## Design principles
1. **Engine first, platform later.** The core is a plain Python library with **no web server, no database and no network**. The CLI, API and UI are thin layers on top of it.
2. **Deterministic by default.** Every check is a pure function: `(trace, expectation) -> result + evidence`. Same inputs always give the same output.
3. **Evidence or silence.** A failure always points to the trace step(s) that prove it. If the data is insufficient, the result is `inconclusive`, never a guess.
4. **Local by default.** Alpha makes **zero** external calls. Any future provider call (LLM judge, hosted sync) is opt-in, configured explicitly and logged.
5. **Tenant-aware from the first table.** Every persisted row carries `org_id`, even while there is only one org.

## Component map

```
                       ┌──────────────────────── atlas (Python package) ────────────────────────┐
 agent / framework     │                                                                         │
 ─────────────────►    │  ingest/            model/            checks/            runner/        │
 JSON trace file  ───► │  native_json  ──►   Trace, Step  ──►  ToolCalled     ──► run cases  ──┐ │
 OTel GenAI spans ───► │  otel_genai         (Pydantic)        ToolArgs            × traces    │ │
 (later)               │  redact()                             Trajectory          (N repeats) │ │
                       │                     spec/             Completed                       │ │
 cases.yaml       ───► │                     EvalCase,         OutputSchema                    ▼ │
                       │                     Expectation       NoErrors, Budget…   analysis/     │
 mock agent v1/v2 ───► │  agents/ (adapter: input -> Trace)    custom plugins      classify      │
                       │                                                           metrics (CI)  │
                       │                                                           compare A↔B   │
                       │                                                               │         │
                       │                                         report/  ◄────────────┘         │
                       │                                         markdown, json                  │
                       └──────────────▲──────────────────────────────▲───────────────────────────┘
                                      │                              │
                              cli/ (`atlas …`)               api/ FastAPI (M6) ──► store/ (SQLite → Postgres)
                                                                                     ▲
                                                                              web/ Next.js (gated)
```

| Package | Responsibility | Depends on |
|---|---|---|
| `atlas.model` | Canonical `Trace` / `Step` data model + validation | pydantic |
| `atlas.spec` | Test cases and expectations (loaded from YAML/JSON) | model |
| `atlas.ingest` | Convert external formats → canonical trace; size limits; redaction hook | model |
| `atlas.checks` | Deterministic check library + plugin interface | model, spec |
| `atlas.runner` | Match cases to traces (or run an agent adapter), execute checks, record a `Run` | checks |
| `atlas.analysis` | Failure classification, metrics with confidence intervals, run comparison | runner |
| `atlas.report` | Markdown and JSON reports | analysis |
| `atlas.agents` | Agent adapter protocol + mock agents for demos/tests | model |
| `atlas.cli` | `atlas init / show / run / diff` | everything above |
| `atlas.store` *(M5)* | Repository layer, tenant-scoped | SQLModel, Alembic |
| `atlas.api` *(M6)* | HTTP API, API-key auth | FastAPI, store |

**Rule:** arrows only point *down* the table. `checks` must never import `api` or `store`. This keeps the engine testable and reusable as a library.

## Core data model (canonical trace)

```
Trace
  id, project, agent_name, agent_version, case_id?, started_at?, ended_at?,
  status: completed | failed | interrupted | unknown
  metadata: dict
  steps: [Step]

Step
  id, parent_id?, index (execution order)
  kind: user_input | llm_call | tool_call | agent | final_output | error
  name            # tool name / model name
  input, output   # JSON-compatible
  arguments       # tool arguments (tool_call only)
  status: ok | error
  error?: {type, message}
  started_at?, ended_at?           # duration computed, never invented
  usage?: {input_tokens, output_tokens, cost_usd?}
  model?: {provider, name}
```

Mapping to OpenTelemetry GenAI (M7): `invoke_agent` → `agent`, `chat` → `llm_call`, `execute_tool` → `tool_call` with `gen_ai.tool.name` → `name`. The spec is still unstable, so the mapping lives in **one adapter file** only.

## Expectations (the wedge)

```yaml
# cases.yaml (illustrative; the final syntax is designed in M2)
- id: invoice-latest-1042
  input: "Find the invoice for customer 1042."
  expect:
    - tool_called: search_invoice
      args: { customer_id: { equals: 1042 } }
    - trajectory:                     # partial order, not exact sequence
        in_order: [search_customer?, search_invoice]   # '?' = optional
        max_repeats: { search_invoice: 2 }
    - tool_not_called: delete_invoice
    - completed: true
    - output_schema: InvoiceSummary
```

Every check returns:
```
CheckResult
  check_id, case_id, trace_id
  outcome: pass | fail | inconclusive | error
  category?: wrong_tool | invalid_args | incomplete_workflow | schema_violation |
             tool_error | forbidden_action | budget_exceeded | unexpected
  certainty: confirmed | suspected        # suspected only from heuristic checks
  severity: low | medium | high | critical
  expected, actual
  evidence: [step_id]                     # must be non-empty for 'fail'
  message                                 # plain-English explanation
```

## Metrics (no fake scores)
- **Pass rate per check type and per case**, with a **Wilson 95% confidence interval** and the sample size *n* always shown.
- **Latency** p50/p95 per trace and per tool, only where timestamps exist.
- **Cost per successful task** only if token usage *and* a user-supplied price table exist; otherwise "not available".
- A composite "reliability score" is **out of scope** until its formula is documented and validated against human judgement.

## Comparison (regression)
For runs A (baseline) and B (candidate) over the same dataset (verified by dataset hash):
`newly_failing`, `fixed`, `still_failing`, `still_passing`, `flaky` (mixed outcomes across repeats), plus metric deltas. A change is flagged significant only if the confidence intervals don't overlap. Otherwise it says "not enough evidence".

## Data flow (Alpha, all local)
1. `atlas init` → creates `atlas.toml` and the `traces/`, `cases/` and `runs/` folders.
2. Traces arrive as JSON files (or a mock agent generates them).
3. `ingest` validates them (schema, size ≤ configurable limit), runs `redact()`, then normalises.
4. `atlas run` → runner joins cases × traces by `case_id` → checks → `Run` saved as `runs/<run_id>.json` with engine version, dataset hash and config hash for reproducibility.
5. `atlas report <run>` → Markdown/JSON.
6. `atlas diff <runA> <runB>` → regression report.

## Database entities (M5+, SQLite first, then Postgres)
`Organization` · `User` · `Project(org_id)` · `ApiKey(org_id, prefix, key_hash, scopes, revoked_at)` · `Trace(org_id, project_id, …)` · `Step(trace_id, …)` · `Dataset(org_id, project_id, version, content_hash)` · `EvalCase(dataset_id, …)` · `Run(org_id, project_id, dataset_id, agent_version, engine_version, config_hash, status)` · `CheckResult(run_id, case_id, trace_id, …)`.

Indexes: `(org_id, project_id, created_at)` on Trace and Run. Comparisons are computed on demand and not stored.

## API sketch (M6)
```
POST /v1/projects
POST /v1/projects/{pid}/traces          (batch, size-limited)
GET  /v1/projects/{pid}/traces/{tid}
POST /v1/projects/{pid}/datasets
POST /v1/projects/{pid}/runs            → run_id
GET  /v1/runs/{rid}                     (+ ?format=md|json)
GET  /v1/runs/{rid}/compare/{baseline_rid}
```

## Security boundaries
| Boundary | Control |
|---|---|
| Untrusted trace input | Pydantic validation, max payload/step/field sizes, no `eval`/`pickle`, YAML via `safe_load` only |
| Custom check plugins | Run user code *locally only*; never execute plugins uploaded via the API |
| Secrets in traces | `redact()` hook before storage (regexes for keys/tokens, plus user rules); logs never include payload bodies |
| API auth (M6) | Random 32-byte keys shown once; store only `prefix` + SHA-256 hash; constant-time compare; scopes; revocation |
| Tenant isolation (M5+) | Every query goes through a repository that *requires* `org_id`; integration tests try cross-tenant reads and must fail; Postgres row-level security considered when moving off SQLite |
| External providers | None in Alpha. Future LLM-judge calls are opt-in per project, with consent recorded, and listed in the report as "external" |

## Infrastructure decisions (and why)
- **No Redis/queue in Alpha.** Runs over a few thousand traces finish in seconds in-process. Revisit when runs exceed ~30 s or the API needs async jobs.
- **SQLite before Postgres.** No server needed and the same SQLModel code works for both. Move to Postgres (in Docker, already installed) at M6 when concurrent writers appear.
- **Python ≥3.13 managed by `uv`.** `uv` is already installed. It is fast, lockfile-based and reproducible.
- **Next.js UI is gated** on discovery results. A static HTML report covers demos until then.
