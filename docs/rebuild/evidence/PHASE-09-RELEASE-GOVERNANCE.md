# Phase 09 — Release & Governance (evidence)

Source: `rebuild/phase-09-release-governance` created from the accepted Phase 08
commit `037c365f56af2e43941b6733e53b8b161b0aee73` on
`rebuild/phase-08-quality-security`. Blueprint: `rebuild/blueprint-v1` at
`61240a7f35fb49586e4d739d8f9228ee86bc025a`. All work in an isolated clone at
`/data/data/com.termux/files/usr/tmp/opencode/ai-factory-phase09`; the original
`~/AI-Factory` was verified READ-ONLY (HEAD `3878db2…`, 151 uncommitted files,
0 remotes) and was never modified.

## What was built (additive, no parallel system)

Two new modules extend the existing canonical contracts
(`release.py`, `quality_gate.py`, `action_gate.py`, `opstatus.py`,
`confirmations.py`, `panelauth.py`, `production_assets.py`, `boundary.py`):

- `core/release_manifest.py` — versioned, schema-validated release manifest
  (`SCHEMA = af-release-manifest-1.0`) bound to artifact SHA-256, version,
  producer, provenance, evidence, quality verdict, findings, approval id and
  limitations. Independent `verify_manifest()`, real detached RSA-SHA256
  OpenSSL signing/verification, and an append-only, flock-guarded release
  ledger with `record_release()`, immutable history and `rollback_target()`.
- `core/release_governance.py` — pre-execution cost limits, operator-configured
  real cost data, one-shot session-bound release approval, and one-claim-per-key
  channel delivery idempotency.

No existing Phase 01–08 module was reopened or rewritten. No second registry,
no new quality vocabulary, no new status values were introduced. The canonical
`quality_gate.BLOCK_RELEASE` value (`"BLOCK RELEASE"`, with a space) is reused
verbatim.

## Security decisions

- Signing uses `openssl dgst -sha256 -sign` with the private-key PATH read only
  from an environment variable; the subprocess runs with `boundary.clean_env()`.
  No private key, passphrase or secret is written to the repository, manifest,
  ledger, report or log. The test key is a throwaway 2048-bit RSA key generated
  in a temp dir.
- The verification public key is resolved ONLY from the operator environment
  (`AF_RELEASE_PUBLIC_KEY`) or an operator-managed config file — NEVER from the
  release record. A caller-supplied key is ignored, so nobody can self-certify
  a release. Fail-closed when no trusted key is available.
- Verification never trusts the manifest's self-asserted `verified` flag: the
  detached signature is re-checked with OpenSSL on every verified path.
- Manifest integrity hash excludes the signature block, so tampering with the
  signature or its metadata is detected by the signature check, while the
  signed body is covered by both the integrity hash and the signature.

## Verification results

| Check | Result |
|---|---|
| `python3 -m unittest core.tests.test_phase09_release_governance -v` | **17 / 17 PASS**, exit 0 (`p9-t9.log`) |
| `python3 -m unittest discover -s core/tests -p 'test_*.py'` | **784 / 784 PASS**, 0 failures, 0 errors, exit 0 (`p9-full-final.log`) |
| `node core/tests/test_panel_js.mjs` | PASS (6 checks) |
| `node core/tests/test_phase07_workflow_js.mjs` | PASS (5 checks) |
| `node core/nodeserver_template/tests/server.test.js` | PASS (6/6) |
| `python3 -m py_compile core/*.py core/tests/*.py` | exit 0 |
| `git diff --check` | clean |

## Adversarial evidence (17 real tests)

1. Manifest build + independent verify binds the real artifact SHA-256.
2. Artifact byte tamper after manifest → `artifact-sha256` FAIL, status BLOCKED.
3. Manifest tamper after signing → `manifest-integrity` FAIL, status BLOCKED.
4. Valid signature verified; missing key and wrong key both return False.
5. Missing private-key path → `signing-key-unavailable`, fail closed.
6. No private key bytes in manifest/signature blob.
7. Critical finding and HOLD / BLOCK RELEASE never become RELEASE; recording
   a release from them raises `ReleaseError`.
8. Old approval / replay rejected by one-shot consume.
9. Artifact change after approval → manifest BLOCKED.
10. Signed release record + rollback target resolves the previous verified
    release; history is append-only.
11. Invalid rollback target (no previous release) rejected.
12. Real 4-process concurrent release recording → exactly one winner.
13. Real child-process crash at `before-record` (exit 97), no record written;
    fresh process completes the same operation with one valid record.
14. Per-release/daily budget limit and missing cost data → fail closed.
15. Real 4-process concurrent channel claim → exactly one winner.
16. Unsigned manifest cannot be recorded as a release.
17. Forged signature with self-asserted `verified: true` → BLOCKED and rejected.

## Honest limitations

- CI, real external publish, live provider/model calls, real browser E2E and
  real payment/billing: **NOT TESTED** and **NOT PERFORMED** (explicitly out of
  scope). No external side effects were produced.
- Rollback resolves and verifies a previous release target and performs only a
  LOCAL, backed-up file restore. No deployment, publish or external operation
  is executed and history is never rewritten.
- Cost figures are operator-configured facts for local/zero-cost channels;
  no fabricated estimate is presented as measured spend.

Phase 09 is submitted for independent review. The implementing agent does NOT
mark it ACCEPTED. Phase 10 was not started.

## Independent audit remediation (append-only, same branch)

An independent review found real defects in the first Phase 09 commit. All were
fixed and re-reviewed through four rounds until the reviewer reported no
remaining exploitable defect.

| Finding | Status | Fix (code) |
|---|---|---|
| F1 atomic budget reservation | **PASS** | `request_release_approval` checks limits, settles expiry and persists a durable `RESERVED` row under one thread+flock section before creating the one-shot approval (`release_governance.py`); consume re-reads the cost policy; `approval_subject()` gives one spendable approval per project/release/artifact, independent of session/channel/evidence; cancel/expiry/crash settle recoverably. Real 4-process nonzero-cost test: two 6 USD requests with a 10 USD daily limit → exactly one approval; crash at `after-reserve` + fresh-process recovery. |
| F2 project path containment | **PASS** | `_contained_path()` (validated project name + `paths.resolve_safe`) and `_data_path()` (contained under `data/`) applied in build, verify (including explicit `artifact_path` override), sign, record, rollback and recovery. `release_id` validated; `../`, absolute and escaping symlinks rejected in tests. |
| F3 evidence contents bound | **PASS** | Manifest records evidence `sha256`, `bytes`, `id`, `path`, `revision`; `verify_manifest` re-hashes the real file; an immutable evidence snapshot is taken at release so old signed releases remain verifiable; approval binds the evidence revision. |
| F4 authenticated actor binding | **PASS** | `record_release` no longer accepts a caller actor; it derives the actor from a trusted server session and cross-checks the durable approval (actor/session/release/artifact/evidence/version/decision/channel). |
| F5 rollback contract | **PASS** | Read-only `rollback_target()` separated from `execute_rollback()`; only the previous verified signed release is eligible; local backed-up restore with `external_operation: False`; one-shot per project across success/recovery/expiry; duplicate, tampered target/destination/snapshot, concurrent release/rollback, crash and recovery tests. |

Additional closed defects found by the reviewer: release-id path escape in
snapshot writes; replay via session rotation, channel reorder or two live
reservations; two rollback PASS entries across crash/recovery; Critical/High
code-list forgery and severity downgrade; explicit `artifact_path` override
escape; skipped-Critical false denial; and cross-project rollback blocking.
Lock-ordering, secret leakage, forged `verified` flag, caller-supplied public
key and history rewrite were re-checked and remain PASS.

### Post-remediation verification
- `python3 -m unittest core.tests.test_phase09_release_governance -v` —
  **49 / 49 PASS**, exit 0 (`p9r-final.log`).
- `python3 -m unittest discover -s core/tests -p 'test_*.py'` —
  **816 / 816 PASS**, 0 failures, 0 errors, exit 0 (`p9r-full-final.log`).
- `node core/tests/test_panel_js.mjs` PASS; `node core/tests/test_phase07_workflow_js.mjs`
  PASS; `node core/nodeserver_template/tests/server.test.js` 6/6 PASS.
- `python3 -m py_compile core/*.py core/tests/*.py` exit 0; `git diff --check` clean.
- Real multiprocessing (forkserver) used for budget, release, rollback and
  channel races; real child-process `os._exit(97)` used for crash/recovery.

Phase 09 remains awaiting independent acceptance. Phase 10 was not started.

## Final integrity remediation R1 / R2 (append-only, same branch)

An independent review of the release/rollback commit paths found byte-integrity
TOCTOU gaps. All were closed and re-reviewed.

| Finding | Status | Evidence |
|---|---|---|
| R1 artifact snapshot integrity | **PASS** | `record_release` re-resolves the artifact/evidence paths and re-hashes them from ONE read under the ledger lock before writing snapshots; the source hash must equal the signed manifest hash; snapshots are written atomically; both snapshot hashes are rechecked before AND after the single durable commit, with retraction if either changed. `rollback_target` now requires the snapshot hash to equal BOTH `snapshot_sha256` and the signed `artifact_sha256`. |
| R2 rollback TOCTOU | **PASS** | `execute_rollback` re-resolves the target from canonical ledger state under the lock, revalidates signature/manifest/artifact snapshot/evidence snapshot, re-reads and backs up the destination immediately before restore, restores from the verified in-memory snapshot bytes, and proves the restored hash equals the target manifest hash before AND after commit, retracting PASS on any mismatch. Release/rollback pending guards and crash recovery are preserved. |
| Evidence TOCTOU | **PASS** | Evidence hash and size are always derived from ONE `read_bytes()` payload; same-length tampering is rejected. |
| Failure paths | **PASS** | Any exception after an append removes that entry and marks pending `FAILED`; a failed retraction save raises `ledger-retraction-failed-record-unreliable` instead of silently leaving a PASS record. |

### Adversarial proof
Independent processes synchronize on real blocking FIFOs (`os.mkfifo`); no
timing sleeps are used. Mutation seams cover artifact/evidence before snapshot
creation, snapshot at commit and post-commit, snapshot between rollback target
resolution and restore, destination after restore, and destination at commit
and post-commit. Each mismatch produces a specific rejection with zero PASS
records; crash at `after-restore-before-verify` and recovery never reports PASS
for mismatched bytes. `test_50`–`test_65` are the regression cases.

### Post-remediation verification
- Focused Phase 09 suite: **64 / 64 PASS** (`p9i-t7.log`).
- Full Python suite: **831 / 831 PASS**, 0 failures/errors (`p9i-full.log`).
- JS: panel 6/6 PASS, workflow 5/5 PASS, node server 6/6 PASS.
- `py_compile` exit 0; `git diff --check` clean; three independent review
  rounds reported no remaining exploitable defect (one inherent, non-exposed
  post-final-read window is documented as a residual concern).

Phase 09 still awaits independent acceptance. Phase 10 was not started.

## Final rollback destination race R3 (append-only, same branch)

An independent GitHub audit found that the destination could be mutated after
the backup was persisted but before the restore. All three named seams were
closed and re-reviewed.

| Seam | Guard |
|---|---|
| `rollback-before-restore` | Destination re-read and hashed immediately before restore; hash must equal the durable `backup_sha256`. Mismatch persists explicit `CONFLICT` with evidence and never writes. |
| `rollback-destination-verified` | File identity (inode, mtime_ns, size) captured around the read and re-checked after the seam; a change persists `CONFLICT` without overwriting. |
| `rollback-final-content-check` | CONTENT re-read and re-hashed at the last moment before restore; identity and hash must still match the durable backup. Defeats same-inode/same-size/mtime-restored in-place writes. |

Recovery now classifies the destination into three explicit states —
`POST_RESTORE`, `ORIGINAL_BACKUP` and `CONFLICT` — records the classification
and hashes in an append-only recovery entry, and NEVER overwrites an
independently modified/unknown destination. A durable `CONFLICT` is terminal
(`CONFLICT_CLOSED`) and can never be upgraded to PASS by a later recovery call.
Only the NEWEST pending rollback marker is recovered; older markers are
superseded so stale backups cannot revert newer bytes. Path containment,
ledger locking, one-shot semantics, crash recovery and uncontended byte-exact
success are preserved.

### R3 adversarial proof
`test_67`–`test_75` use independent processes and blocking FIFO barriers (no
sleeps): mutation before restore, after verification, and at the final content
check (including same-size in-place write with restored mtime), crash at
`before-restore`, crash followed by external modification, conflict terminality,
newest-marker selection, and uncontended success. Every mismatch yields zero
rollback PASS records and leaves the concurrent bytes untouched.

### Post-R3 verification
- Focused Phase 09 suite: **73 / 73 PASS** (`p9r3-t7.log`).
- Full Python suite: **840 / 840 PASS**, 0 failures/errors (`p9r3-full.log`).
- JS: panel 6/6 PASS, workflow 5/5 PASS, node server 6/6 PASS.
- `py_compile` exit 0; `git diff --check` clean.
- Independent review: all reported R3 defects closed; the only residual is an
  inherent non-exposed check-then-write micro-window inside the atomic write
  itself, which cannot be closed by another userspace check.

Phase 09 still awaits independent acceptance. Phase 10 was not started.

## R4 destination write integrity (append-only, same branch)

### Threat model
`destination_locks()` provides a **stable per-project AND per-destination OS
flock** for cooperating writers. It is ADVISORY: it serializes writers that opt
in, but cannot exclude arbitrary non-cooperating processes. This platform has
no `os.renameat2`/`RENAME_NOREPLACE`, so `os.replace()` cannot be made
conditional. Where an uncooperative change is detectable, the implementation
fails closed (CONFLICT evidence, no PASS, no overwrite); it does NOT claim
complete protection against arbitrary external writers.

### Implementation
- All project destination writes (`execute_rollback` restore, `recover_rollback`
  restore) hold the destination lock from before the first destination read
  through backup, restore, verification and durable ledger settlement.
- A stable project-level lock is ALWAYS included, so the held lock set is
  independent of which destinations the ledger names (closes the lock-set /
  write-target mismatch). Locks are acquired in sorted order BEFORE the ledger
  lock; `record_release` takes only the ledger lock, so no inversion exists.
- The OS releases the flock on process death; a fresh process reacquires it.
- Recovery revalidates destination hash/identity while holding the same lock
  immediately before any restore, after the `recovery-classified` seam, and
  refuses to overwrite a state other than the exact expected post-restore one.
- All prior containment, signed snapshot verification, one-shot, append-only
  history and crash-recovery behavior is preserved.

### R4 adversarial proof
`test_76`–`test_79`: a cooperating writer holding the public destination lock
serializes rollback (real processes, blocking FIFOs); an uncooperative writer
at the recovery classification seam yields CONFLICT with bytes untouched; a
crash during recovery proves OS lock release and safe reacquisition; the lock
path is stable and reentrant. `test_50`–`test_75` (R1/R2/R3) remain intact.

### Post-R4 verification
- Focused Phase 09 suite: **77 / 77 PASS** (`p9r4-t4.log`).
- Full Python suite: **844 / 844 PASS**, 0 failures/errors (`p9r4-full3.log`).
  (An earlier polluted working tree caused unrelated `agents/*.json` agent
  failures; after restoring those test-mutated files, the suite is green. Those
  files were restored and are NOT part of this change.)
- JS: panel 6/6 PASS, workflow 5/5 PASS, node server 6/6 PASS.
- `py_compile` exit 0; `git diff --check` clean.
- Independent review: no FAIL; the residual check-then-write window inside
  `os.replace()` is documented, not claimed as protected.

Phase 09 still awaits independent acceptance. Phase 10 was not started.

## Full-scope final remediation R4–R12 (append-only, 2026-11-29T07:49:51Z)

Latest commit: `5942a5c4e327c3992b2493b51c5e8757f77b08df` on `rebuild/phase-09-release-governance`; direct
parent `f3a1ee3df8d84910629578824d846b927f5252ab`. Accepted predecessor: Phase
08 `037c365f56af2e43941b6733e53b8b161b0aee73`. Status: AWAITING INDEPENDENT
ACCEPTANCE — NOT ACCEPTED by the implementing agent.

| Finding | Status | Implementation / evidence |
|---|---|---|
| R4 | PASS | Audited all application writers under `projects/`; added the shared advisory destination/project lock to `tool_registry.write_file`/`generate_wav`, `image_assets`, `image_providers`, `visual_review`, `research_product`, `release.set_version`, `factory.write_meta`/`append_history`, `autofix._rollback`, `server` file APIs, `production_assets.migrate`/`rollback`, `critique` writers. Reentrant per thread; all destination locks are acquired BEFORE store/ledger locks. Deterministic barriers added exactly at `rollback-before-replace` and `recovery-before-replace`; uncooperative mutation there yields CONFLICT with bytes preserved. |
| R5 | PASS | `record_release` deep-copies the caller manifest immediately, detects any caller mutation at `release-lock-acquired`, and re-verifies schema/integrity/signature/approval/paths/hashes under the final ledger critical section. Ledger entry and embedded manifest use only that immutable copy. |
| R6 | PASS | `verify_ledger_binding()` compares release id, project, channel, version, artifact path/hash and evidence identity/hash on every record read and rollback resolution, re-verifies the detached signature, and rejects cross-project/transplanted/duplicated metadata. |
| R7 | PASS | `current_id` must be an existing verified release on the requested project+channel AND the latest eligible one; the target is exactly its immediate predecessor. Unknown, stale, cross-project and cross-channel ids are rejected. |
| R8 | PASS | `claim_delivery` recomputes the canonical key from the record, binds to a verified release and authorized channel, validates containment, ignores arbitrary supplied keys, and rejects forged/nonexistent fields. |
| R9 | PASS | Consumption re-reads per-release/daily limits, actual spend, all other active reservations and current channel cost+source inside the governance lock; failures cancel the reservation, burn the one-shot approval consistently, and record no usage. |
| R10 | PASS | Recovery now records `NOT_APPLIED` (safe abort), `REVERSED` (rollback reversal) or `CONFLICT` explicitly; only `REVERSED` consumes one-shot semantics. Crash boundaries before restore, after restore, during recovery and after recovery write are tested. |
| R11 | PASS | Tracked public template `config/store_requirements.public.json` with `schema: af-store-requirements-1.0`, version, sanitized stores; `release_center.store_requirements()` falls back to it; no secrets/tokens/keys/user data/machine paths. `data/` stays gitignored; documented replacement of the literal `data/store_requirements.json` path is explicit. |
| R12 | PASS | `CURRENT-STATE.md`, `CONTINUE-HERE.md`, `REBUILD-ROADMAP.md`, `CHANGELOG.md` and this evidence file carry the same latest commit/status block, append-only. |

### Exact verification evidence
| Command | Result | Exit | Log (sha256) |
|---|---|---|---|
| `AI_FACTORY_TEST_ROOT=… python3 -m unittest core.tests.test_phase09_release_governance -v` | 77/77 PASS | 0 | `p9g-t8.log` `cf4697d215a6b27ddea0700547a54b97b0319b7a7310731a5b0b06651c57990a` |
| `AI_FACTORY_TEST_ROOT=… python3 -m unittest core.tests.test_phase09_final_gate -v` | 13/13 PASS | 0 | `p9g-t6.log` `d66345eef0588521cb10a936468d8f958ffce2efadba0fc43c32df45b4f3f8ea` |
| `AI_FACTORY_TEST_ROOT=… python3 -m unittest discover -s core/tests -p 'test_*.py'` | 857/857 PASS | 0 | `p9g-full2.log` `87657d9569ea72ff619a94b6fe5346716679e1cba44b71f8016250080edfaed6` |
| `node core/tests/test_panel_js.mjs` | PASS (6/6) | 0 | console |
| `node core/tests/test_phase07_workflow_js.mjs` | PASS (5/5) | 0 | console |
| `node core/nodeserver_template/tests/server.test.js` | PASS (6/6) | 0 | console |
| `python3 -m py_compile core/*.py core/tests/*.py` | PASS | 0 | console |
| `git diff --check` | clean | 0 | console |

Environment: Android aarch64, Linux 4.14.180-perf, Python 3.14.10, OpenSSL
3.6.5, Node v24.22.2; isolated clone at
`/data/data/com.termux/files/usr/tmp/opencode/ai-factory-phase09`; original
`~/AI-Factory` untouched. Evaluator: implementing agent plus independent
review subagent. Timestamp: 2026-11-29T07:49:51Z.

NOT TESTED / BLOCKED: no CI workflow ran; no external publishing, live
provider/model, browser E2E or billing/payment was performed. Advisory flock
serializes only cooperating writers; arbitrary external processes are NOT
excluded, and this platform has no safe conditional replacement, so those
boundaries fail closed on detectable changes rather than claiming full
protection.

Phase 09 remains AWAITING INDEPENDENT ACCEPTANCE. Phase 10 was not started.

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
