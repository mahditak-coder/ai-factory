# CONTINUE HERE — canonical session instructions

> خلاصه فارسی: GitHub منبع حقیقت است. وضعیت را از فایلها بخوان، نه از گفتگو. بازسازی NOT STARTED و فاز ۰۱ منتظر تأیید کاربر است.

## Read order
1. `CURRENT-STATE.md` first.
2. `MASTER-ARCHITECTURE.md`, `REBUILD-ROADMAP.md`, `DECISIONS.md`, `ACCEPTANCE-CRITERIA.md`.
3. Inspect current branch, commit and working tree.
4. Read only the prompt for the current allowed phase (`prompts/PHASE-NN.md`).

## Rules
- Do not infer completion from chat history.
- Do not skip phases; no eleventh implementation phase exists.
- Do not silently change approved architecture; record decisions in `DECISIONS.md`.
- If documents conflict, STOP and resolve before implementation.
- If evidence is missing, mark NOT TESTED.
- No PASS without actual acceptance evidence.
- Preserve original local `~/AI-Factory`; use isolated clone/worktree.
- Never commit/push to the original source; publish only the documentation branch work.
- Do not start the next phase automatically; wait for explicit user authorization.

## Current pointer
Rebuild status: NOT STARTED. Last accepted phase: NONE. Active phase: NONE. Next allowed action: explicit user authorization for Phase 01.

## Current pointer (SUPERSEDES the historical pointer above, preserved not rewritten, 2026-11-28)
GitHub is the source of truth. Rebuild status: IN PROGRESS. Last accepted phase: **06 — Professional Production Engine** — ACCEPTED by independent review at commit `b7182f83771b7af12937acc5e257a5307e34986e` on `rebuild/phase-06-production-engine`. Active phase: **07 — Collaboration, Independent Critique & Bounded Revision** — ACTIVE and explicitly user-authorized on `rebuild/phase-07-collaboration-critique`. Next allowed action: implement and submit Phase 07 for independent review. Phase 08 is NOT authorized. Read `CURRENT-STATE.md` first and verify Git state before any action.

## Current pointer (append-only update, 2026-11-28)
Phase 07 mandatory completion executed on `rebuild/phase-07-collaboration-critique`; real E2E workflow path proven with 10 E2E tests and full core suite 685/685 PASS. Phase 07 awaits independent review; Phase 08 NOT authorized. Last accepted phase remains 06.

## Current pointer (append-only update, 2026-11-28)
Phase 07 comprehensive corrective mission executed; full core suite 708/708 PASS. Phase 07 awaits independent review; Phase 08 NOT authorized. Last accepted phase remains 06.

## Current pointer (append-only update, 2026-11-28)
Phase 07 final remediation executed; full core suite 719/719 PASS including real HTTP auth/CSRF round-trip. Phase 07 awaits independent review; Phase 08 NOT authorized.

## Current pointer (append-only, final closure)
Phase 07 final closure committed; full core suite 731/731 PASS. One residual NOT TESTED item: cross-process simultaneous workflow stage execution. Phase 07 awaits independent review; Phase 08 NOT authorized.

## Current pointer (append-only, final gate)
Phase 07 final gate executed; full core 742/742 PASS including real process-kill/restart and cross-process tests. Phase 07 awaits independent review; Phase 08 NOT authorized.

## Current pointer (append-only, two-finding closure)
Phase 07 two findings closed; full core 745/745 PASS. Phase 07 awaits independent review; Phase 08 NOT authorized.

## Current pointer (append-only, Phase 08)
Phase 08 ACTIVE on `rebuild/phase-08-quality-security`; last accepted phase 07 at `27a3395…`. Full core suite 758/758 PASS. Phase 09 NOT authorized.

## Current pointer (append-only, Phase 09)
Phase 09 implemented on `rebuild/phase-09-release-governance` from accepted Phase 08 commit `037c365f…`; last accepted phase 08. Full core suite 784/784 PASS; Phase 09 focused 17/17 PASS. Evidence: `docs/rebuild/evidence/PHASE-09-RELEASE-GOVERNANCE.md`. Phase 09 awaits independent review; Phase 10 NOT authorized. Do not start Phase 10 without explicit user authorization.

## Phase 09 full-scope final remediation — canonical status (append-only, 2026-11-29T07:49:51Z)
- Latest Phase 09 commit: `5942a5c4e327c3992b2493b51c5e8757f77b08df` on `rebuild/phase-09-release-governance`; direct child of `f3a1ee3df8d84910629578824d846b927f5252ab`. Accepted predecessor: Phase 08 `037c365f56af2e43941b6733e53b8b161b0aee73`.
- R4–R12 closed in ONE coherent change set (see `docs/rebuild/evidence/PHASE-09-RELEASE-GOVERNANCE.md`). Phase 09 STATUS: AWAITING INDEPENDENT ACCEPTANCE — NOT ACCEPTED by the implementing agent. Phase 10 NOT AUTHORIZED / NOT STARTED.
- Verification: focused Phase 09 77/77 PASS (exit 0), final gate 13/13 PASS (exit 0), full Python 857/857 PASS (exit 0), JS 6/6 + 5/5 + 6/6 PASS, `py_compile` exit 0, `git diff --check` clean.
- Environment: Android aarch64, Python 3.14.10, OpenSSL 3.6.5, Node v24.22.2; isolated clone; original `~/AI-Factory` untouched. Evaluator: implementing agent + independent review subagent (no CI workflow executed).
- NOT TESTED: CI, external publishing, live provider/model, browser E2E, real billing/payment. Advisory locks do NOT exclude arbitrary non-cooperating processes; this platform lacks conditional replacement.

## Consolidated final remediation R4–R9 + Git reconciliation (append-only, 2026-11-29T12:59:57Z)
- CORRECTION (supersedes the erroneous pointer below): the canonical branch HEAD at the start of this remediation was `cd3d5768e89f2067a8baa0bf3dcfdf3e0fa4fefa`, NOT `5942a5c4e327c3992b2493b51c5e8757f77b08df`. The latter was a dangling sibling created by placeholder substitution, never present on `rebuild/phase-09-release-governance`. Accepted predecessor remains Phase 08 `037c365f56af2e43941b6733e53b8b161b0aee73`.
- Latest Phase 09 commit: `c8e373982b4eb1b38c6745bee50b90c9129670f6`; direct child of `cd3d5768e89f2067a8baa0bf3dcfdf3e0fa4fefa`; branch `rebuild/phase-09-release-governance`. Status: AWAITING INDEPENDENT ACCEPTANCE — NOT ACCEPTED by the implementing agent. Phase 10 NOT AUTHORIZED / NOT STARTED.
- R4–R9 closed: project creation/scaffolding/rename/delete now use the shared advisory project lock before visibility; delivery and all caller-owned nested data frozen; every duplicated security-relevant ledger field bound; chronology tamper-evident; delivery destinations canonicalized before idempotency; per-channel cost/source mapping revalidated at consume.
- Verification: focused 77/77 + 13/13 + 37/37 PASS (127 total, exit 0, log sha256 `d9f707caf937be85f059a53e91320656bbe307f9426807df1a06cf9e07a7d211`), full Python 894/894 PASS (exit 0, log sha256 `db6479ef09b438dc28026b4599b27807975d0d3b6f0bd06db9d4b1225125119c`), JS 6/6 + 5/5 + 6/6 PASS, `py_compile` exit 0, `git diff --check` clean.
- Environment: Android aarch64, Python 3.14.10, OpenSSL 3.6.5, Node v24.22.2; isolated clone; original `~/AI-Factory` untouched. Evaluator: implementing agent; NO independent CI workflow ran.
- NOT TESTED: CI, external publishing, live provider/model, browser E2E, real payment/billing. Advisory locks do NOT protect against arbitrary non-cooperating processes.

## R7 chronology + R4 lock-order correction — canonical Git pointers (append-only, 2026-11-30)
- Code remediation commit (R4–R9 + R12, direct child of baseline `cd3d5768e89f2067a8baa0bf3dcfdf3e0fa4fefa`): `c8e373982b4eb1b38c6745bee50b90c9129670f6`.
- Actual branch HEAD immediately before THIS mission (documentation-only pointer correction): `6726ac8206a82b37d50b6c0a531aae7d80e1acb0`. That pointer is now SUPERSEDED by this commit; it is preserved as history, not deleted.
- Current branch HEAD after this commit: the tip of `rebuild/phase-09-release-governance` on GitHub. A commit cannot contain its own SHA, so the authoritative live pointer is: `git ls-remote https://github.com/mahditak-coder/ai-factory.git refs/heads/rebuild/phase-09-release-governance`. All earlier "latest commit" lines are historical/superseded by this block.
- Phase status: AWAITING INDEPENDENT ACCEPTANCE — NOT ACCEPTED by the implementing agent. Accepted predecessor: Phase 08 `037c365f56af2e43941b6733e53b8b161b0aee73`. Phase 10 NOT AUTHORIZED / NOT STARTED.
- Fixes: seq is now a dense append-order index per (project, channel); multi-project/channel histories no longer produce false chronology failures; multi-project lock acquisition is globally sorted to prevent A→B / B→A rename deadlocks; reentrancy and destination-before-ledger ordering preserved.
- NOT TESTED: CI, external publishing, live provider/model, browser E2E, real payment/billing. Advisory locks do NOT protect against arbitrary non-cooperating processes. No independent CI workflow ran.

## Final reentrancy & adversarial-test correction — canonical pointers (append-only, 2026-11-29T15:54:18Z)
- HEAD immediately before this mission and previous code remediation commit: `bd8fe673ed511d5395efa472a7297327465da9c0`. Accepted predecessor: Phase 08 `037c365f56af2e43941b6733e53b8b161b0aee73`. All earlier "latest commit" lines are historical/superseded by this block.
- Actual branch HEAD after this commit: the tip of `rebuild/phase-09-release-governance` on GitHub; authoritative live pointer: `git ls-remote https://github.com/mahditak-coder/ai-factory.git refs/heads/rebuild/phase-09-release-governance`. A commit cannot contain its own SHA; no stale literal pointer is asserted.
- Fixes: `_acquire_lock_paths` now decrements EVERY reentrant increment exactly once, clears per-thread state on the final exit and on acquisition exceptions, while keeping globally sorted acquisition and destination-before-ledger ordering. `rename_project` parks both directions on a REAL pre-lock hook for deterministic FIFO tests. Chronology tamper tests rebuild an independent valid ledger per scenario and mutate only `data["releases"]` for reorder.
- Verification (exit 0): four Phase 09 modules 161/161 PASS (log `p9k-v1.log`, sha256 `38d86a577acfb24118c09f33403cafa75206679923b36cf4214bcd527483a2a4`); full Python 928/928 PASS (log `p9k-v2.log`, sha256 `d4dbf8aef1d072b7ef0e609d19b38b2f4bd44fa41c5bef8c5092aab0d62296d9`); JS 6/6 + 5/5 + 6/6 PASS; `py_compile` exit 0; `git diff --check` clean.
- Environment: Android aarch64, Python 3.14.10, OpenSSL 3.6.5, Node v24.22.2; isolated clone; original `~/AI-Factory` untouched. Evaluator: implementing agent; NO CI workflow executed.
- Status: AWAITING INDEPENDENT ACCEPTANCE — NOT ACCEPTED by the implementing agent. Phase 10 NOT STARTED. Advisory flock protects only cooperating writers; arbitrary non-cooperating processes are NOT excluded. NOT TESTED: CI, external publishing, live provider/model, browser E2E, real payment/billing.

## Phase 09 acceptance + Phase 10 implementation — canonical status (append-only, 2026-11-29T17:41:56Z)
- Phase 09 ACCEPTED at the exact accepted base `f9cc88147bf9f5d7ddbc2791e105d74d67033d73` on `rebuild/phase-09-release-governance` (per explicit mission acceptance; ancestry from Phase 08 `037c365f56af2e43941b6733e53b8b161b0aee73` verified). Every earlier "Phase 09 NOT ACCEPTED / awaiting independent review / Phase 10 NOT AUTHORIZED" entry is preserved as history and SUPERSEDED by this block. Phase 09 source was not modified in this phase.
- Phase 10 ACTIVE on `rebuild/phase-10-workspace-e2e`, created directly from the accepted Phase 09 base. Status: AWAITING INDEPENDENT REVIEW AND FINAL USER ACCEPTANCE — NOT ACCEPTED by the implementing agent. Rebuild status: IN PROGRESS (not COMPLETED until final acceptance). Phase 11 does not exist and was not started.
- Current branch HEAD after this commit: tip of `rebuild/phase-10-workspace-e2e` on GitHub; authoritative live pointer: `git ls-remote https://github.com/mahditak-coder/ai-factory.git refs/heads/rebuild/phase-10-workspace-e2e`. A commit cannot contain its own SHA; no stale literal pointer is asserted.
- Delivered: single canonical decision centre with `?legacy=1` rollback flag; exact bound critique confirmation API instead of a free-text token; mobile/RTL fixes; request-bound workflow; secret-free CI; real request→approval→execution→workflow→critique→quality→signed-release E2E with a labelled MOCK local producer.
- Verification (all exit 0): Phase 10 API 5/5 (`p10-t5.log` sha256 `a1c00336…`), UI static 26/26 (`p10-ui.log` sha256 `597201d8…`), E2E 6/6 (`p10-e2e2.log` sha256 `7f4cee44…`), full Python 933/933 (`p10-full.log` sha256 `2ad65e9d…`), JS 6/6 + 5/5 + 6/6, `py_compile` exit 0, `git diff --check` clean.
- NOT TESTED: CI workflow execution (file added, not run locally), live provider/model, browser/device E2E, external publishing, payment/billing. Advisory flock protects cooperating writers only. ADR-014 and ADR-026 remain unchanged.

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
