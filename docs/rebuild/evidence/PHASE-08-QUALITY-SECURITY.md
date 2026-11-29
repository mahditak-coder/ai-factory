# Phase 08 — Quality, Testing & Security (evidence)

Source: `rebuild/phase-08-quality-security` from accepted Phase 07 commit
`27a3395cd7ef3c84ab3ffc3ed238b5a08811c584`. All work in an isolated clone;
`~/AI-Factory` untouched.

## Audit findings fixed (all provable, no parallel architecture)
| ID | Severity | Defect | Fix |
|---|---|---|---|
| F1 | CRITICAL | headless shell allowlist permitted `find -delete`, `sed -i`, `npm run`, `python -c` / `node -e` escapes | explicit per-flag deny list; npm only `test`; extended code-exec denylist |
| F2 | HIGH | HTTP error bodies leaked raw provider exception/secret text | body built from redacted message; diagnosis uses redacted text |
| F3 | HIGH | confirmation consume was TOCTOU with fixed tmp and no cross-process lock | thread + flock lock, unique 0600 tmp, atomic one-shot consume inside lock |
| F4 | HIGH | deploy destination values injected into ssh shell strings | strict host/user/path regex validation |
| F5 | MED | negative Content-Length blocked worker | reject `length < 0` |
| F6 | MED | project regex `$` accepted trailing newline | `\Z` + `fullmatch` |
| F7 | MED | backend token file briefly world-readable | create with O_EXCL 0600 before write, fsync |
| F8 | LOW | unbounded token/capability maps | purge expired entries on issuance |
| F9 | LOW | image save version race and non-atomic sidecar | O_EXCL version loop, fsync, atomic 0600 sidecar |
| F10 | LOW | export download followed symlink | resolve + containment check |
| F11 | LOW | workflow.create read-modify-write outside lock | load+create+save inside store lock |
| F12 | LOW | stale lease resolution not persisted; flag write unlocked/unmasked | persist in reject_stale/lease_fence; lock flag write, chmod 0600 |
| F13 | LOW | confirmation session binding bypassable by empty session | consume requires exact non-empty session |

## Verification
- `python3 -m unittest core.tests.test_phase08_quality_security -v` — 13 PASS, exit 0 (`…/p8-t2.log`)
- `python3 -m unittest discover -s core/tests -p 'test_*.py'` — **758 PASS / 0 FAIL / 0 ERROR** (78.720s), exit 0 (`…/p8-full3.log`)
- `node core/tests/test_panel_js.mjs` — PASS; `node core/tests/test_phase07_workflow_js.mjs` — PASS
- `py_compile` (all changed modules + new tests) — exit 0
- `git diff --check` — clean
- Real multiprocessing: 6-process confirmation consume (exactly 1 winner), 4-process workflow.create (1 record), 4-process image save (4 distinct versions)
- Real HTTP socket: negative Content-Length handled promptly
- No live provider/model, paid operation, external service, or real release executed.

NOT TESTED: CI, real browser E2E, live provider/model, Android/Termux native security tooling.

## Final sed write-command closure
- Finding: `sed` was allowed and its script operand was not checked; `sed 'w out.txt'` (and `1w`, `W`, `s/.../.../w`, `s|...|...|w`, `;w` forms) wrote files in headless mode.
- Fix: `_sed_script_safe()` rejects every sed write command after stripping addresses; dangerous flags extended with `--expression`, `--file`, `-fprint*`, `-fls`, `--output` for find/git/sed.
- Proof: every listed write form returns `reject` via `headless_permission`; a sandbox run proves each command really creates the file; the protected project file is unchanged; read-only sed/find/grep/cat commands still return `once`.
- Tests: Phase 08 17/17; full core 762/762 PASS (85.287s); JS suites PASS; py_compile and diff-check clean.

## Mixed sed address bypass closure
- Defect: numeric/regex mixed addresses (`0,/re/`, `1,/re/`) were not stripped,
  allowing a trailing `w` command to bypass the previous heuristic parser.
- Fix: `_sed_script_safe()` is now a strict, fail-closed parser with explicit
  address grammar (N, $, /regex/, mixed ranges) and an allowlist of read-only
  commands plus validated `s`/`y` flags. Any unparseable script is rejected.
  Validated sed scripts are exempted from the generic path check so
  `/regex/` addresses remain usable. find/git output flags remain blocked.
- Tests: 5 new adversarial tests (22 Phase 08 total), including sandbox proof
  that each vulnerable command really writes a file; full core 767/767 PASS
  (83.218s); JS suites PASS; py_compile and diff-check clean.
