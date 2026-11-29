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
