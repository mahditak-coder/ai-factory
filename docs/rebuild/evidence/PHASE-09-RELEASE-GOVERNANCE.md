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
