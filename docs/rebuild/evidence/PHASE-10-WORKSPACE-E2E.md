# Phase 10 — Workspace & End-to-End Evidence

Branch: `rebuild/phase-10-workspace-e2e`. Accepted base: Phase 09
`f9cc88147bf9f5d7ddbc2791e105d74d67033d73` (ancestry from Phase 08
`037c365f56af2e43941b6733e53b8b161b0aee73` verified). Blueprint:
`rebuild/blueprint-v1` = `61240a7f35fb49586e4d739d8f9228ee86bc025a`.
Work performed in an isolated clone; the original `~/AI-Factory` was never
modified (HEAD `3878db2…`, 151 uncommitted items, 0 remotes).

## Phase 09 acceptance (entry gate)
Phase 09 is recorded ACCEPTED at the exact accepted base commit per this
mission's explicit acceptance instruction. All earlier "AWAITING INDEPENDENT
ACCEPTANCE / NOT ACCEPTED" entries in canonical docs are preserved as history
and explicitly superseded by the append-only acceptance block. No Phase 09
source was modified in this phase commit.

## What was implemented
- Single canonical decision surface: `dashboard/decision-center.js` + `#dcActions`
  in the Workspace. It reads only `/api/requests`, acts only via the canonical
  one-shot APIs, renders explicit blockers/next actions, and hides the legacy
  `#interactCard` by default. `?legacy=1` restores the previous surfaces
  (documented feature-flag rollback). No parallel approval store.
- Studio decision UX: the unusable free-text confirmation token field was
  removed from `dashboard/workflow.js`; the UI now calls
  `POST /api/workflow/critique/confirmation`, which mints the exact bound
  one-shot token from canonical critique state via the new
  `critique.propose_decision_confirmation()`.
- Mobile/RTL: logical properties and 44/48px touch targets in
  `dashboard/workflow.css`; sticky mobile action area; Persian labels replace
  hardcoded English strings; Workspace decision card ordered first on mobile.
- E2E glue (additive): `POST /api/requests/execution/proposal`,
  `POST /api/requests/execution/confirm`, `GET /api/requests/execution/can`,
  `POST /api/workflow/critique/confirmation`; `workflow.create()` now binds
  `request_id`/`plan_hash` as metadata (DAG source unchanged). All new routes
  stay behind the existing session+CSRF gate.
- CI: `.github/workflows/phase10.yml` runs only secret-free checks; a separate
  job explicitly prints NOT TESTED items. No secret, live provider or browser
  job is defined.
- Public onboarding: `README.md` stale "rebuild NOT STARTED" text replaced with
  accurate localhost/RTL/feature-flag guidance.

## Verification (exact commands, exit codes, logs)
| Command | Result | Exit | Evidence |
|---|---|---|---|
| `python3 -m unittest core.tests.test_phase10_workspace_api -v` | 5/5 PASS | 0 | `p10-t5.log` |
| `python3 scripts/ai-factory-test-workspace-ui` | 26/26 PASS | 0 | `p10-ui.log` |
| `python3 scripts/ai-factory-test-p10-e2e` | 6/6 PASS | 0 | `p10-e2e2.log`, `docs/test-reports/phase10/phase10-e2e.json` (sha256 `7f4cee44…`) |
| `python3 -m unittest discover -s core/tests -p 'test_*.py'` | **933/933 PASS** | 0 | `p10-full.log` (sha256 `2ad65e9d…`) |
| `node core/tests/test_panel_js.mjs` | PASS (6/6) | 0 | console |
| `node core/tests/test_phase07_workflow_js.mjs` | PASS (5/5) | 0 | console |
| `node core/nodeserver_template/tests/server.test.js` | PASS (6/6) | 0 | console |
| `python3 -m py_compile core/*.py core/tests/*.py` | PASS | 0 | console |
| `git diff --check` | clean | 0 | console |

Environment: Android aarch64, Linux 4.14.180-perf, Python 3.14.10,
OpenSSL 3.6.5, Node v24.22.2; timestamp 2026-11-29T17:41:56Z.
Evaluator: implementing agent. No CI workflow was executed locally; the CI
file is added but its run result is **NOT TESTED**.

## Honest limitations
- The deterministic LOCAL producer in the E2E script is a **MOCK** model
  step; live provider/model generation is **NOT TESTED**.
- Browser/mobile device E2E, first-run onboarding through a real browser,
  external publishing and payment/billing are **NOT TESTED**.
- Advisory destination locks protect cooperating writers only; arbitrary
  non-cooperating processes are not excluded (unchanged Phase 09 threat model).
- No new ADR was silently resolved: ADR-014 and ADR-026 remain as previously
  recorded.

Phase 10 awaits independent review and final user acceptance. Phase 11 does
not exist and was not started.

## CI delivery note (append-only)
`.github/workflows/phase10.yml` could not be pushed: the available GitHub token
is refused when creating/updating workflow files without `workflow` scope. The
exact workflow definition is therefore delivered as the tracked template
`docs/rebuild/ci/phase10.yml.example` (identical content, no secrets). CI run
result remains **NOT TESTED / BLOCKED by token scope**; no CI PASS is claimed.

## Consolidated final remediation (append-only, 2026-11-29T19:22:42Z)
- Execution boundary: `/api/workflow/run` and `workflow.run_stage()` now consume the canonical one-shot execution capability BEFORE any claim/executor/model/tool side effect, bound to request_id/project/goal/plan/session. Workflows without an RI binding keep their unchanged legacy gate. Replayed/expired/mismatched/concurrent consumption fails closed and is never restored after failure.
- Quality evidence: the E2E no longer fabricates `decision=RELEASE` / `quality_score=90`. It runs canonical `quality_gate.evaluate()` and re-verifies the written evidence via new `quality_gate.canonical_release_evidence()`; a genuine HOLD/BLOCK stops the path before manifest/signature/ledger. On this supported local environment real evaluation yields `BLOCK RELEASE` (no test coverage, screenshot blocked), so the E2E honestly records HOLD and no release evidence is manufactured. The producer remains explicitly MOCK.
- Workspace: a PROPOSED execution confirms the EXISTING stored one-shot token through the server; no second proposal is created and no token is exposed to the browser.
- API integration: real authenticated handler tests cover intake/plan/approval, execution proposal/confirm, workflow execution with capability consumption, forged-token rejection, and canonical evidence verification. Concurrency test uses four independent processes and passes values as args (forkserver-safe).
- Verification (exit 0): focused Phase 10 final 7/7 (`p10-final-t8.log` sha256 `12e09224…`), full Python 940/940 (`p10-final-full2.log` sha256 `b10d63b2…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E 6 checks with honest HOLD, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation remains BLOCKED (GitHub token lacks workflow scope; template at `docs/rebuild/ci/phase10.yml.example`); live provider/model, browser/device E2E, external publishing and payment/billing NOT TESTED. ADR-014 and ADR-026 unchanged.

## Final acceptance remediation (append-only, 2026-11-30)
- Plan binding: `workflow._verify_plan_binding()` independently loads canonical workflow + request records and requires exact equality of project, request ID, goal, stored plan hash, current canonical plan hash and session before consuming authorization. `_consume_workflow_authorization()` consumes atomically only after that; unbound legacy workflows keep their existing gate. Mutated/stale/mismatched/replayed bindings fail closed.
- Real HTTP boundary: new `core/tests/test_phase10_http_boundary.py` starts the ACTUAL `ThreadingHTTPServer`/`Handler` on a free localhost port with isolated stores and drives real HTTP (urllib). Missing session -> 401, missing/invalid CSRF -> 403, valid session+CSRF succeeds; one-shot approval/execution replay rejected; critique confirmation requires authentication.
- Evidence verification: `quality_gate.canonical_release_evidence()` now re-reads report/evidence from disk, recomputes the verdict from findings, checks project identity, required tool receipts, consistency of report/evidence, source digests and real artifact hashes. New `record_artifact_digest()` binds a generated artifact into evidence; fabricated RELEASE decisions, tampered artifacts, altered reports/evidence, missing receipts and missing files are rejected.
- Verification (exit 0): acceptance/HTTP/final adversarial 17/17 (`p10-acc-t5.log` sha256 `412740ba…`), full Python 950/950 (`p10-final-full3.log` sha256 `ed6eef55…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E 6 checks with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation remains BLOCKED (GitHub token lacks workflow scope; template `docs/rebuild/ci/phase10.yml.example`); live provider/model, browser/device E2E, external publishing and payment/billing NOT TESTED. Real quality evaluation on the supported local environment does not establish RELEASE, so signed release evidence in E2E remains HOLD — never fabricated. ADR-014 and ADR-026 unchanged.

## Comprehensive final audit remediation (append-only, 2026-11-29T21:52:33Z)
- Mandatory canonical release boundary: new `release_manifest.build_release_manifest()` requires `quality_gate.canonical_release_evidence()`, recomputes the verdict from real findings, rejects HOLD/BLOCK, and never accepts caller-supplied decision/score/findings/artifact hash/project. The E2E now uses this authoritative boundary and records separate `test_runner_status`, `product_workflow_status`, `quality_decision`, `release_eligibility` and `release_verification` fields.
- Request/plan integrity: `workflow._verify_plan_binding()` now recomputes `request_hash` and `plan_hash` from ACTUAL canonical content (`request_intelligence.request_hash/plan_hash`) and validates plan steps/dependencies, in addition to exact equality of request ID, project, goal, stored/current plan hash, workflow binding and session. Stored hash strings alone are never trusted.
- Real HTTP lifecycle: `test_phase10_http_boundary.py` now proves a VALID full path through the running server (auth+CSRF, intake, plan, approval, execution proposal/confirm, workflow creation with exact plan hash, real HTTP `/api/workflow/run`, artifact creation, AWAIT_REVIEW, CONSUMED, replay rejection) plus 401/403 negative cases.
- Evidence adversarial suite: `core/tests/test_phase10_release_boundary.py` (6 tests) covers forged RELEASE, promotion of real HOLD, report/evidence/artifact tampering, missing receipts, traversal/empty artifact/wrong project and no manifest from unverified legacy reports.
- Verification (exit 0): release boundary 6/6 (`p10-rb-t2.log` sha256 `83e8f2a7…`), real HTTP 5/5 (`p10-http-final3.log` sha256 `135c0fd4…`), full Python 957/957 (`p10-audit-full2.log` sha256 `eb628a4d…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (token lacks workflow scope; template `docs/rebuild/ci/phase10.yml.example`); live provider/model, browser/device, external publishing, payment/billing NOT TESTED. Genuine RELEASE cannot be established in the supported local environment, so signed release evidence is NOT TESTED / HOLD — never fabricated. ADR-014 and ADR-026 unchanged.

## Final security remediation — manifest bypass and atomic plan revalidation (append-only, 2026-11-29T23:14:48Z)
- Manifest bypass closed: every signable/recordable manifest must be canonical. `build_release_manifest()` is the only producer of `canonical_evidence=True`; `build_manifest()` produces a non-signable historical object. `sign_manifest()` and `record_release()` independently re-read canonical report/evidence from disk, recompute the severity-first verdict, require RELEASE, and verify project/artifact/hash evidence consistency before signing or ledger settlement. HOLD/BLOCK and every legacy path fail closed.
- Plan revalidation: `request_intelligence.consume_execution()` recomputes `request_hash` and `plan_hash` from ACTUAL canonical content inside the same atomic lock and requires the caller-supplied plan to equal the stored canonical plan; stored hash strings alone never authorize. Reason ordering preserves earlier-phase contracts.
- Regression fixtures: accepted-phase tests now install a canonical-shaped test fixture through `core.tests.install_quality_fixture()` so the strict boundary is exercised rather than bypassed. No production authentication or evidence rule was weakened.
- Verification (exit 0): focused Phase 09 suites 161/161 (`p10-final-t8.log` sha256 `88176243…`), release boundary 6/6, real HTTP 5/5, full Python 957/957 (`p10-sec-full2.log` sha256 `b35f358f…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (token lacks workflow scope; template preserved); live provider/model, browser/device, external publishing and payment/billing NOT TESTED. A genuine RELEASE cannot be established in the supported local environment; release evidence remains HOLD and was never fabricated. ADR-014 and ADR-026 unchanged.

## Receipt authenticity + ledger final revalidation (append-only, 2026-11-29T23:34:57Z)
- Receipt authenticity: `quality_gate.canonical_release_evidence()` now validates every required tool call against the REAL durable tool receipt store (`tool_events.load_receipts()`): exact project, tool, recorded terminal status, evaluation time, no forged/duplicate/incomplete receipts. Empty source digests are rejected when canonical source files exist; declared digests must match real bytes/size.
- Fixture isolation: `core.tests.install_quality_fixture()` remains test-only and writes durable test receipts into the isolated receipt store; a test proves that a fixture without real receipts cannot pass production validation.
- Ledger atomicity: `record_release()` re-reads and re-derives canonical quality both before snapshots and at the final ledger seam; a report changed from RELEASE to HOLD/BLOCK or evidence changed in that window fails closed with no release record or snapshot. Pending markers and ledger return to a safe state on failure; lock order (project/destination before ledger) unchanged.
- Verification (exit 0): receipt/ledger adversarial 8/8 (`p10-rl-t5.log` sha256 `60f01c5a…`), full Python 965/965 (`p10-auth-full.log` sha256 `83c35816…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (token lacks workflow scope; template preserved); live provider/model, browser/device, external publishing, payment/billing NOT TESTED. Genuine RELEASE cannot be established in the supported local environment; release evidence remains HOLD and was never fabricated. ADR-014 and ADR-026 unchanged.

## Same-run receipt binding and true commit atomicity (append-only, 2026-11-30T00:35:40Z)
- Each `quality_gate.evaluate()` now creates a unique `evaluation_id`, bound to every tool receipt via `task_id` in the real durable `tool_events` receipt store. `canonical_release_evidence()` requires every inspect/tests/security/screenshot/read receipt to carry that exact evaluation ID, a real request identity, TERMINAL lifecycle and matching project/tool/time. Receipts from a prior evaluation, another run, incomplete or unresolved are rejected; test fixtures stay test-only and cannot pass production validation.
- `record_release()` re-reads canonical report/evidence and recomputes the verdict AFTER snapshots and immediately before the durable ledger commit (`release-final-quality` seam). A report changed to HOLD/BLOCK in that window fails closed: no release record, no surviving snapshot, pending marked FAILED. Lock order unchanged. `test_07` rewritten with a real FIFO barrier and a deterministic positive-path counterpart (`test_09`).
- Verification (exit 0): receipt/ledger adversarial 9/9 (`p10-rl-t10.log` sha256 `708db6fd…`), full Python 966/966 (`p10-run-full.log` sha256 `502280b2…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (GitHub token lacks workflow scope; template preserved); live provider/model, browser/device, external publishing and payment/billing NOT TESTED. Genuine RELEASE cannot be established in the supported local environment, so release evidence remains HOLD and was never fabricated. ADR-014 and ADR-026 unchanged.

## Explicit receipt request-identity binding (append-only, 2026-11-30T00:52:04Z)
- `tool_executor.evaluation_request_identity()` defines a stable per-call identity over project/tool/task_id(evaluation)/call_id/inputs. `tool_executor._record()` persists it as `request_identity` in the real durable receipt; `tool_events` receipts carry it. The legacy `_signature()` is unchanged so Phase 01 idempotency contracts remain intact.
- `quality_gate.evaluate()` persists the expected identity for every inspect/tests/security/screenshot/read call in report and evidence (`receipt_identities`). `canonical_release_evidence()` requires report/evidence identity maps to agree and each referenced receipt to match its exact expected identity, alongside the existing project/tool/task/evaluation/lifecycle/timestamp/source-digest checks. Missing, altered, transplanted, duplicated or mismatched identities fail closed; test-only fixtures cannot bypass production validation.
- Hostile identity tests added: previous-evaluation receipt, different evaluation_id, mismatched request identity, mixed evaluations, missing identity, altered expected identity, genuine evaluation passes. Deterministic ledger seam race and positive counterpart retained unchanged and PASS.
- Verification (exit 0): hostile receipt/ledger 11/11 (`p10-id-t4.log` sha256 `674bba63…`), full Python 968/968 (`p10-id-full.log` sha256 `993fd884…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (token lacks workflow scope; template preserved); live provider/model, browser/device, external publishing and payment/billing NOT TESTED. Genuine RELEASE cannot be established locally; release evidence remains HOLD and was never fabricated. ADR-014 and ADR-026 unchanged.

## Remaining receipt identity test gaps closed (append-only, 2026-11-30T02:28:12Z)
- Added two INDEPENDENT hostile tests to `core/tests/test_phase10_receipt_ledger.py` using the REAL receipt store and canonical validation path (no fixture shortcut): `test_12_mixed_evaluation_receipts_rejected` mixes genuine receipts from two consecutive real evaluations of the same project/tool and asserts `canonical-quality-receipt-run-mismatch`; `test_13_altered_report_evaluation_id_rejected` changes only the report's evaluation_id and asserts `canonical-quality-evaluation-id-missing`. Both restore mutated files via cleanup.
- Existing previous-evaluation, request-identity mismatch, missing identity, altered expected identity, genuine evaluation, deterministic ledger seam race and positive counterpart remain intact and PASS. No production identity or Ledger check was weakened.
- Verification (exit 0): receipt/ledger hostile 13/13 (`p10-gap-t2.log` sha256 `f9d9949c…`), full Python 970/970 (`p10-gap-full.log` sha256 `447f2606…`), UI static 26/26, JS 6/6 + 5/5 + 6/6, E2E exit 0 with honest HOLD/BLOCK RELEASE, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED / BLOCKED: CI activation BLOCKED (token lacks workflow scope; template preserved); live provider/model, browser/device, external publishing and payment/billing NOT TESTED. Genuine RELEASE cannot be established locally; release evidence remains HOLD and was never fabricated. ADR-014 and ADR-026 unchanged.
