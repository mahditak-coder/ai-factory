# Rebuild Roadmap

> خلاصه فارسی: دقیقاً ده فاز وابسته بههم تعریف شده است. بازسازی NOT STARTED است و فاز ۰۱ منتظر تأیید صریح کاربر میماند.

Exactly ten phases; no eleventh implementation phase.

```mermaid
flowchart TD
  P1["01 Core Foundation"] --> P2["02 Request Intelligence"]
  P2 --> P3["03 Research and Strategy"]
  P1 --> P4["04 Specialist Engine"]
  P3 --> P4
  P4 --> P5["05 Domain Teams"]
  P4 --> P6["06 Production Engine"]
  P5 --> P6
  P4 --> P7["07 Critique and Revision"]
  P6 --> P7
  P6 --> P8["08 Unified Quality"]
  P7 --> P8
  P8 --> P9["09 Release and Governance"]
  P9 --> P10["10 Workspace and E2E"]
```

| Phase | Dependencies | Exit criteria (summary) | Major risk |
|---|---|---|---|
| 01 Core Foundation | none | recursion fixed, idempotency/recovery proven, tests green | state migration |
| 02 Request Intelligence | 01 | structured request + clarification + approval policy | over-asking |
| 03 Research and Strategy | 02 | evidence-backed brief and measurable criteria | unverifiable sources |
| 04 Specialist Engine | 01,03 | one catalog, verified handoffs, no stale PASS | registry drift |
| 05 Domain Teams | 04 | activation matrix, no unnecessary roles | role duplication |
| 06 Production Engine | 04,05 | real assets/builds, no placeholders | provider capability |
| 07 Critique and Revision | 04,06 | independent critic, decision ledger | infinite revision |
| 08 Unified Quality | 06,07 | one fail-closed quality framework | report-gate mismatch |
| 09 Release and Governance | 08 | signed manifest, honest release decision | billing/signing |
| 10 Workspace and E2E | 09 | mobile UX + full product proof | incomplete onboarding |

Detailed execution missions are in `prompts/PHASE-01.md` through `prompts/PHASE-10.md`.

## Status note (append-only, Phase 09)
Phase 09 — Release & Governance — implemented on `rebuild/phase-09-release-governance` from the accepted Phase 08 commit `037c365f…`; signed manifest, honest release decision, trusted-key verification, immutable ledger and pre-execution cost limits delivered with 17 focused adversarial tests and 784/784 full-suite PASS. Phase 09 awaits independent review; Phase 10 — Workspace & E2E — is NOT authorized and was not started. Evidence: `docs/rebuild/evidence/PHASE-09-RELEASE-GOVERNANCE.md`.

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
