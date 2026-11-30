"""AF Phase 09 — governed, versioned release manifest and decision ledger.

Extends the EXISTING canonical contracts (release, quality_gate, opstatus,
action_gate, confirmations, panelauth, paths, production_assets). No second
registry, no new quality system, no release/publish side effect in this module.

Signing uses an operator-supplied OpenSSL private key whose PATH is read only
from the environment. No key bytes enter the repository, log or report.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path

import core.config as config
from core import (action_gate, boundary, confirmations, opstatus, panelauth,
                  paths, production_assets, quality_gate as qg,
                  release_governance as gov, release as rel)

SCHEMA = "af-release-manifest-1.0"
LEDGER_SCHEMA = "af-release-ledger-1.0"
MANIFEST_FILE = "release.manifest.json"
SIG_FILE = "MANIFEST.sig"
PUB_FILE = "MANIFEST.pub"
PUBLIC_KEY_ENV = "AF_RELEASE_PUBLIC_KEY"
# Local, reversible state used only for crash recovery; no deployment is run.
_PENDING_TTL = 5 * 60
_CRASH_ENV = "AF_P09_CRASH_AT"
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{3,63}$")
_STORE = config.PROJECT_ROOT / "data" / "release_ledger.json"
_LOCK = threading.RLock()


class ReleaseError(RuntimeError):
    """Fail-closed error for invalid release state."""


@contextmanager
def _lock():
    _STORE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(_STORE) + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        os.close(fd)


def _empty() -> dict:
    return {"schema": LEDGER_SCHEMA, "releases": [], "pending": []}


def _load() -> dict:
    try:
        text = _STORE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as exc:
        raise ReleaseError("ledger-unreadable:%s" % type(exc).__name__) from exc
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise ReleaseError("ledger-corrupt-json") from exc
    if (not isinstance(data, dict) or data.get("schema") != LEDGER_SCHEMA or
            not isinstance(data.get("releases"), list)):
        raise ReleaseError("ledger-invalid-root")
    if "pending" not in data:
        data["pending"] = []          # non-destructive additive migration
    if not isinstance(data["pending"], list):
        raise ReleaseError("ledger-invalid-pending")
    for row in data["releases"]:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or
                not isinstance(row.get("history"), list)):
            raise ReleaseError("ledger-invalid-entry")
        if row.get("kind") == "release" and not (
                isinstance(row.get("artifact_path"), str) and
                isinstance(row.get("artifact_sha256"), str)):
            raise ReleaseError("ledger-invalid-release-entry")
    return data


def _save(data: dict) -> None:
    tmp = Path("%s.%d.%d.%s.tmp" % (_STORE, os.getpid(),
                                    threading.get_ident(), secrets.token_hex(6)))
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp), str(_STORE))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / (".%s.%d.%d.%s.tmp" % (
        path.name, os.getpid(), threading.get_ident(), secrets.token_hex(6)))
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp), str(path))
    finally:
        if tmp.exists():
            tmp.unlink()


def _snapshot_dir() -> Path:
    return _STORE.parent / "release_artifacts"


def _backup_dir() -> Path:
    return _STORE.parent / "rollback_backups"


def _decision_fingerprint(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def _sha(path: Path) -> str:
    return production_assets.sha256_file(path)


def _bytes_sha(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _file_identity(path: Path) -> tuple:
    """Stable identity of an unchanged file between two observations."""
    st = path.stat()
    return (st.st_ino, st.st_mtime_ns, st.st_size)


def _destination_lock_path(dest: Path) -> Path:
    """Stable per-destination lock path derived from the resolved file."""
    key = hashlib.sha256(str(Path(dest).resolve()).encode()).hexdigest()
    return _STORE.parent / "destination_locks" / (key + ".lock")


def _project_lock_path(project: str) -> Path:
    """Stable project-wide lock covering every destination in that project."""
    if not paths.project_name_valid(project):
        raise ReleaseError("invalid-project-name")
    key = hashlib.sha256(str(project).encode()).hexdigest()
    return _STORE.parent / "destination_locks" / ("project-" + key + ".lock")


def _unlock_fd(fd: int) -> None:
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


_DEST_LOCK_LOCAL = threading.local()


def _dest_lock_state() -> dict:
    state = getattr(_DEST_LOCK_LOCAL, "held", None)
    if state is None:
        state = {}
        _DEST_LOCK_LOCAL.held = state
    return state


@contextmanager
def _acquire_lock_paths(lock_paths):
    """Acquire lock files in globally sorted order with exact reentrancy.

    Every increment (including nested/reentrant entries) is decremented exactly
    once on exit. Exceptions during a multi-lock acquisition leave NO state or
    descriptor behind: ExitStack unwinds already-held flocks/fds and the
    finally block restores the per-thread counters.
    """
    state = _dest_lock_state()
    touched = []
    with ExitStack() as stack:
        try:
            for path in sorted(set(lock_paths)):
                key = str(path)
                if key in state:                 # reentrant: count only
                    state[key] += 1
                    touched.append(key)
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
                stack.callback(os.close, fd)
                fcntl.flock(fd, fcntl.LOCK_EX)
                stack.callback(_unlock_fd, fd)
                state[key] = 1
                touched.append(key)
            yield sorted(set(lock_paths))
        finally:
            for key in reversed(touched):
                if key in state:
                    state[key] -= 1
                    if state[key] <= 0:
                        del state[key]


@contextmanager
def destination_locks(project: str, rel_paths: list[str]):
    """Advisory OS flock on the project AND every touched destination.

    A stable project-level lock is ALWAYS held, so the lock set does not depend
    on which destinations the ledger happens to name. COOPERATING writers MUST
    use this context manager. Lock order is always destination/project locks
    (sorted by lock path) BEFORE the ledger lock; no code path acquires them in
    the reverse order, so deadlock is excluded. The OS releases the flock
    automatically if the holder process dies.

    This is an ADVISORY lock: it serializes cooperating writers only. A
    non-cooperating process can still write the file. On this platform there
    is no safe conditional replacement primitive (no os.renameat2), so such a
    write is detected by byte/identity revalidation and fails closed rather
    than being silently overwritten. It is NOT claimed that arbitrary external
    writers are excluded by the advisory lock alone.
    """
    lock_paths = {_project_lock_path(project)}
    for rel in rel_paths or []:
        if not rel:
            continue
        lock_paths.add(_destination_lock_path(_contained_path(
            project, str(rel))))
    with _acquire_lock_paths(lock_paths) as held:
        yield held


@contextmanager
def project_locks(projects):
    """Acquire several project locks in ONE globally sorted order.

    Prevents A->B / B->A rename deadlocks. Reentrant and advisory, like all
    destination locks; always acquired before any ledger/store lock.
    """
    paths_ = [_project_lock_path(str(p)) for p in (projects or [])]
    with _acquire_lock_paths(paths_) as held:
        yield held


@contextmanager
def destination_lock(project: str, rel_path: str):
    """Convenience single-destination form of :func:`destination_locks`."""
    with destination_locks(project, [rel_path]) as locks:
        yield locks


def _contained_path(project: str, rel: str) -> Path:
    """Validate project name and resolve rel INSIDE that project (F2)."""
    if not paths.project_name_valid(project):
        raise ReleaseError("invalid-project-name")
    try:
        return paths.project_path(project, rel)
    except (PermissionError, FileNotFoundError, ValueError, OSError) as exc:
        raise ReleaseError("path-containment-failed:%s" %
                           type(exc).__name__) from exc


def _valid_id(value: str) -> bool:
    return bool(_ID_RE.fullmatch(str(value or "")))


def _data_path(rel: str) -> Path:
    """Resolve a store-owned path and guarantee it stays inside data/ (F2)."""
    if not isinstance(rel, str) or not rel or rel.startswith("/") or \
            rel.startswith("\\"):
        raise ReleaseError("invalid-data-path")
    base = _STORE.parent.resolve()
    candidate = (base / rel).resolve()
    if candidate != base and base not in candidate.parents:
        raise ReleaseError("data-path-escape")
    return candidate


def _severity_decision(findings: list) -> str:
    """Re-derive severity using ONLY canonical severity-first semantics."""
    rows = [f for f in (findings or []) if isinstance(f, dict)]
    crit = [f for f in rows if f.get("severity") == qg.CRITICAL and
            f.get("status", qg.FAIL) != qg.SKIPPED]
    if crit:
        return qg.BLOCK_RELEASE
    high = [f for f in rows if f.get("severity") == qg.HIGH and
            f.get("status", qg.FAIL) != qg.SKIPPED]
    if high:
        return qg.HOLD
    return qg.RELEASE


def _decision_allowed(decision: str, findings: list,
                      critical_codes: list | None = None,
                      high_codes: list | None = None) -> bool:
    """No downgrade: a Critical/High finding can never become RELEASE.

    Both the full findings and the stored derived code lists are checked, so
    tampering with either cannot produce a signed RELEASE with a Critical.
    """
    effective = _severity_decision(findings)
    if critical_codes:
        effective = qg.BLOCK_RELEASE
    elif high_codes and effective == qg.RELEASE:
        effective = qg.HOLD
    if effective == qg.BLOCK_RELEASE:
        return decision == qg.BLOCK_RELEASE
    if effective == qg.HOLD:
        return decision in (qg.HOLD, qg.BLOCK_RELEASE)
    return decision in (qg.RELEASE, qg.HOLD, qg.BLOCK_RELEASE)


def _finding_codes_ok(manifest: dict) -> bool:
    findings = [f for f in (manifest.get("findings") or [])
                if isinstance(f, dict)]
    crit = [f.get("code") for f in findings if
            f.get("severity") == qg.CRITICAL and
            f.get("status", qg.FAIL) != qg.SKIPPED]
    high = [f.get("code") for f in findings if
            f.get("severity") == qg.HIGH and
            f.get("status", qg.FAIL) != qg.SKIPPED]
    return (crit == list(manifest.get("critical_findings") or []) and
            high == list(manifest.get("high_findings") or []))


_HOOKS: dict[str, object] = {}
"""Test-only blocking barriers keyed by stage; always empty in production."""


def _hook(stage: str) -> None:
    """Blocking seam so independent processes can mutate state at a boundary."""
    callback = _HOOKS.get(stage)
    if callback is not None:
        callback()


def _crash(stage: str) -> None:
    """Deterministic fault-injection boundary for real process-kill tests."""
    if os.environ.get(_CRASH_ENV) == stage:
        os._exit(97)


def build_manifest(project: str, artifact_path: str,
                   quality_report: dict, decision: str, channel: str,
                   *, approval_id: str = "", release_id: str = "") -> dict:
    """Build a versioned, schema-validated manifest bound to real evidence."""
    if decision not in (qg.RELEASE, qg.HOLD, qg.BLOCK_RELEASE):
        raise ReleaseError("invalid-release-decision")
    rid = str(release_id or "") or "rel-" + secrets.token_hex(8)
    if not _valid_id(rid):
        raise ReleaseError("invalid-release-id")
    artifact = _contained_path(project, artifact_path)
    if not artifact.is_file():
        raise ReleaseError("artifact-not-found")
    gate = quality_gate_result(quality_report)
    if gate["decision"] != decision:
        raise ReleaseError("decision-quality-mismatch")
    findings = list((quality_report or {}).get("findings") or [])
    if not _decision_allowed(decision, findings):
        raise ReleaseError("critical-or-high-downgraded-to-release")
    # Evidence is a real, content-bound file — never just a text path (F3).
    ev_rel = str((quality_report or {}).get("evidence_path") or
                 "quality/release-evidence.json")
    ev = _contained_path(project, ev_rel)
    if not ev.is_file():
        raise ReleaseError("evidence-not-found")
    ev_sha = _sha(ev)
    ev_bytes = ev.stat().st_size
    evidence = {"path": ev_rel, "sha256": ev_sha, "bytes": ev_bytes,
                "id": hashlib.sha256(
                    (ev_rel + "|" + ev_sha + "|" + str(ev_bytes)).encode()
                ).hexdigest()[:24], "revision": ev_sha[:16]}
    project_dir = paths.project_dir(project)
    manifest = {
        "schema": SCHEMA, "project": project,
        "release_id": rid,
        "version": rel.project_version(project_dir),
        "artifact_path": artifact_path,
        "artifact_sha256": _sha(artifact),
        "artifact_bytes": artifact.stat().st_size,
        "producer": str((quality_report or {}).get("producer") or
                        "canonical-specialist-engine"),
        "provenance": dict((quality_report or {}).get("provenance") or {}),
        "quality_decision": decision, "quality_reasons": gate["reasons"],
        "findings": findings,
        "critical_findings": [f.get("code") for f in findings
                              if isinstance(f, dict) and
                              f.get("severity") == qg.CRITICAL and
                              f.get("status", qg.FAIL) != qg.SKIPPED],
        "high_findings": [f.get("code") for f in findings
                          if isinstance(f, dict) and
                          f.get("severity") == qg.HIGH and
                          f.get("status", qg.FAIL) != qg.SKIPPED],
        "evidence": evidence, "canonical_evidence": False,
        "approval_id": str(approval_id or ""),
        "channel": str(channel),
        "signature": {"algorithm": "", "key_id": "", "signature": "",
                      "verified": False},
        "limitations": list((quality_report or {}).get("limitations") or []),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    manifest["manifest_sha256"] = _decision_fingerprint(_body(manifest))
    return manifest


def _body(manifest: dict) -> dict:
    return {k: v for k, v in manifest.items()
            if k not in ("manifest_sha256", "signature")}


def quality_gate_result(report: dict) -> dict:
    """Use ONLY the canonical severity-first quality gate."""
    return qg.gate(report or {})

def build_release_manifest(project: str, artifact_path: str, channel: str,
                           *, approval_id: str = "",
                           release_id: str = "") -> dict:
    """AUTHORITATIVE release boundary — canonical evidence is mandatory.

    Never accepts a caller-supplied report/score/decision. Loads and re-verifies
    the governed on-disk evidence, recomputes the verdict, and requires a real
    RELEASE from the canonical severity-first gate. HOLD/BLOCK never become a
    signed manifest.
    """
    try:
        canonical = qg.canonical_release_evidence(project, artifact_path)
    except (ValueError, PermissionError, OSError) as exc:
        raise ReleaseError("canonical-quality-evidence-invalid:" +
                           str(exc)[:120]) from exc
    if canonical["decision"]["decision"] != qg.RELEASE:
        raise ReleaseError("canonical-quality-not-release:" +
                           canonical["decision"]["decision"])
    evidence = canonical["evidence"]
    manifest = build_manifest(project, artifact_path, evidence, qg.RELEASE,
                              channel, approval_id=approval_id,
                              release_id=release_id)
    manifest["canonical_evidence"] = True
    manifest["manifest_sha256"] = _decision_fingerprint(_body(manifest))
    return manifest


def _evidence_ok(project: str, manifest: dict) -> bool:
    ev = manifest.get("evidence")
    if not isinstance(ev, dict):
        return False
    try:
        path = _contained_path(project, str(ev.get("path") or ""))
    except ReleaseError:
        return False
    if not path.is_file():
        return False
    payload = path.read_bytes()      # ONE read: hash and size from same bytes
    sha, size = _bytes_sha(payload), len(payload)
    expected_id = hashlib.sha256(
        ("%s|%s|%s" % (ev.get("path"), sha, size)).encode()).hexdigest()[:24]
    return (sha == ev.get("sha256") and size == ev.get("bytes") and
            ev.get("id") == expected_id and
            ev.get("revision") == sha[:16])


def verify_manifest(manifest: dict, project: str,
                    *, require_signature: bool = False,
                    public_key_path: str | None = None,
                    artifact_path: Path | None = None,
                    check_current_artifact: bool = True,
                    check_current_evidence: bool = True) -> dict:
    records = []
    records.append(action_gate.evidence(
        opstatus.PASS if project and manifest.get("project") == project
        else opstatus.FAIL, "manifest-project", ""))
    records.append(action_gate.evidence(
        opstatus.PASS if manifest.get("schema") == SCHEMA else opstatus.FAIL,
        "manifest-schema", ""))
    if check_current_artifact:
        try:
            if artifact_path is not None:
                # An explicit override is still confined to this project.
                artifact = _contained_path(project, str(artifact_path))
            else:
                artifact = _contained_path(
                    project, str(manifest.get("artifact_path") or ""))
            real = _sha(artifact) if artifact.is_file() else ""
        except (ReleaseError, OSError, ValueError):
            real = ""
        records.append(action_gate.evidence(
            opstatus.PASS if real and real == manifest.get("artifact_sha256")
            else opstatus.FAIL, "artifact-sha256", ""))
        try:
            version_ok = (manifest.get("version") ==
                          rel.project_version(paths.project_dir(project)))
        except (PermissionError, FileNotFoundError, ValueError, OSError):
            version_ok = False
        records.append(action_gate.evidence(
            opstatus.PASS if version_ok else opstatus.FAIL,
            "version-binding", ""))
    records.append(action_gate.evidence(
        opstatus.PASS if manifest.get("quality_decision") == qg.RELEASE
        else opstatus.BLOCKED, "quality-decision", ""))
    records.append(action_gate.evidence(
        opstatus.PASS if _decision_allowed(
            str(manifest.get("quality_decision") or ""),
            manifest.get("findings"),
            manifest.get("critical_findings"),
            manifest.get("high_findings")) and
        _finding_codes_ok(manifest) else opstatus.BLOCKED,
        "severity-gate", ""))
    records.append(action_gate.evidence(
        opstatus.PASS if _decision_fingerprint(_body(manifest)) ==
        manifest.get("manifest_sha256") else opstatus.FAIL,
        "manifest-integrity", ""))
    if check_current_evidence:
        records.append(action_gate.evidence(
            opstatus.PASS if _evidence_ok(project, manifest) else opstatus.FAIL,
            "evidence-content", ""))
    if require_signature:
        # Never trust the manifest's self-asserted "verified" flag: re-check
        # the real detached signature with the TRUSTED key every time.
        sig = manifest.get("signature") or {}
        has_fields = (sig.get("algorithm") == "SHA256-RSA-PKCS1v15" and
                      bool(sig.get("key_id")) and bool(sig.get("signature")))
        ok_sig = (has_fields and bool(public_key_path) and
                  verify_signature(manifest, public_key_path,
                                   sig["signature"]))
        records.append(action_gate.evidence(
            opstatus.PASS if ok_sig else opstatus.BLOCKED, "signature", ""))
    try:
        action_gate.require(records, "manifest-verify")
        status = opstatus.PASS
    except action_gate.ActionDenied:
        status = opstatus.BLOCKED
    return {"status": status, "checks": records,
            "summary": opstatus.summary(records)}


def bind_approval(manifest: dict, token: str) -> dict:
    """Bind the durable one-shot approval into an UNSIGNED manifest (F4)."""
    sig = manifest.get("signature") or {}
    if sig.get("signature"):
        raise ReleaseError("cannot-bind-approval-after-signing")
    manifest["approval_id"] = str(token or "")
    manifest["manifest_sha256"] = _decision_fingerprint(_body(manifest))
    return manifest


def _signing_bytes(manifest: dict) -> bytes:
    """Exact bytes signed: manifest with its pre-signature placeholder."""
    copy = dict(manifest)
    copy["signature"] = {"algorithm": "", "key_id": "",
                         "signature": "", "verified": False}
    return json.dumps(copy, ensure_ascii=False, sort_keys=True).encode()


def _openssl() -> str:
    exe = shutil.which("openssl")
    if not exe:
        raise ReleaseError("openssl-not-available")
    return exe


def trusted_public_key_path() -> str:
    """Resolve the verification key from a TRUSTED, non-ledger source.

    Order: operator environment, then an operator-managed config file. The
    release ledger is deliberately NOT consulted: a caller must never be able
    to supply its own key and thereby self-certify a release. Fail closed.
    """
    candidate = os.environ.get(PUBLIC_KEY_ENV, "")
    if candidate and Path(candidate).is_file():
        return candidate
    cfg = config.PROJECT_ROOT / "config" / "release_policy.json"
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if isinstance(data, dict):
        candidate = str(data.get("public_key_path") or "")
        if candidate and Path(candidate).is_file():
            return candidate
    raise ReleaseError("verification-key-unavailable")


def _trusted_actor(session_id: str) -> str:
    principal = panelauth.principal_for_session(session_id)
    if not principal:
        raise ReleaseError("authenticated-session-required")
    return principal


def _approval_for(manifest: dict, session_id: str, actor: str) -> dict:
    token = str(manifest.get("approval_id") or "")
    if not token:
        raise ReleaseError("approval-required")
    try:
        approval = gov.get_release_approval(token, manifest["project"])
    except gov.GovernanceError as exc:
        raise ReleaseError("approval-required:%s" % exc) from exc
    expected = {
        "actor": actor, "session_id": session_id,
        "release_id": manifest["release_id"],
        "artifact_sha256": manifest["artifact_sha256"],
        "evidence_sha256": manifest["evidence"]["sha256"],
        "version": manifest["version"],
        "decision": manifest["quality_decision"],
        "channel": manifest["channel"]}
    for key, value in expected.items():
        if approval.get(key) != value:
            raise ReleaseError("approval-binding-mismatch:" + key)
    return approval


def _require_canonical_release(manifest: dict) -> None:
    """Re-read canonical evidence from disk at the authoritative boundary."""
    if manifest.get("canonical_evidence") is not True:
        raise ReleaseError("manifest-not-canonical")
    project = str(manifest.get("project") or "")
    art = str(manifest.get("artifact_path") or "")
    if not art:
        raise ReleaseError("manifest-artifact-path-required")
    try:
        canonical = qg.canonical_release_evidence(project, art)
    except (ValueError, PermissionError, OSError) as exc:
        raise ReleaseError("canonical-evidence-invalid:" + str(exc)[:120]) \
            from exc
    if canonical["decision"]["decision"] != qg.RELEASE:
        raise ReleaseError("canonical-quality-not-release")
    if canonical["artifact_sha256"] != manifest.get("artifact_sha256"):
        raise ReleaseError("manifest-artifact-hash-mismatch")
    ev = canonical["evidence"]
    if ev.get("decision") != qg.RELEASE or \
            ev.get("project") != project:
        raise ReleaseError("manifest-evidence-mismatch")


def sign_manifest(manifest: dict, *, key_path_env: str,
                  session_id: str, public_key_path: str = "") -> dict:
    """Detached RSA-SHA256 signature; actor + approval come from trusted state."""
    key = os.environ.get(key_path_env, "")
    if not key or not Path(key).is_file():
        raise ReleaseError("signing-key-unavailable")
    actor = _trusted_actor(session_id)
    _approval_for(manifest, session_id, actor)
    if verify_manifest(manifest, manifest["project"])["status"] != opstatus.PASS:
        raise ReleaseError("manifest-not-verified")
    _require_canonical_release(manifest)
    data = _signing_bytes(manifest)
    out_dir = config.PROJECTS_DIR / manifest["project"] / "quality"
    out_dir.mkdir(parents=True, exist_ok=True)
    sig_path = out_dir / SIG_FILE
    tmp = out_dir / (".sig." + secrets.token_hex(8))
    try:
        proc = subprocess.run(
            [_openssl(), "dgst", "-sha256", "-sign", key, "-out", str(tmp)],
            input=data, capture_output=True, shell=False, timeout=60,
            env=boundary.clean_env())
        if proc.returncode != 0 or not tmp.is_file():
            raise ReleaseError("signing-failed")
        os.chmod(tmp, 0o600)
        os.replace(str(tmp), str(sig_path))
    except (OSError, subprocess.SubprocessError) as exc:
        raise ReleaseError("signing-failed:%s" % type(exc).__name__) from exc
    finally:
        if tmp.exists():
            tmp.unlink()
    _crash("after-sign")
    sig = sig_path.read_bytes()
    verified = bool(public_key_path) and verify_signature(
        manifest, public_key_path, sig.hex())
    manifest["signature"] = {
        "algorithm": "SHA256-RSA-PKCS1v15",
        "key_id": hashlib.sha256(sig[:32]).hexdigest()[:16],
        "signature": sig.hex(), "verified": verified}
    return manifest


def verify_signature(manifest: dict, public_key_path: str,
                     signature_hex: str) -> bool:
    pub = Path(public_key_path)
    if not pub.is_file() or not signature_hex:
        return False
    exe = shutil.which("openssl")
    if not exe:
        return False
    try:
        signature = bytes.fromhex(signature_hex)
    except ValueError:
        return False
    data = _signing_bytes(manifest)
    tmp = Path(tempfile.gettempdir()) / ("sig." + secrets.token_hex(6))
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(signature)
        proc = subprocess.run([exe, "dgst", "-sha256", "-verify", str(pub),
                               "-signature", str(tmp)], input=data,
                              capture_output=True, shell=False, timeout=60)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        if tmp.exists():
            tmp.unlink()


# ---------------------------------------------------------- pending markers
def _settle_pending_locked(data: dict) -> None:
    now = time.time()
    for row in data["pending"]:
        if (row.get("state") == "PENDING" and
                float(row.get("expires") or 0) < now):
            row["state"] = "EXPIRED"
            row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _save(data)


def _live_pending(data: dict, kind: str) -> list[dict]:
    now = time.time()
    return [p for p in data["pending"] if p.get("kind") == kind and
            p.get("state") == "PENDING" and float(p.get("expires") or 0) >= now]


def _begin_pending_locked(data: dict, kind: str, op_id: str,
                          project: str, **extra) -> dict:
    for row in data["pending"]:
        if row.get("id") == op_id and row.get("kind") == kind and \
                row.get("state") == "PENDING":
            row["state"] = "EXPIRED"    # stale retry of the same operation
    row = {"id": op_id, "kind": kind, "project": project, "state": "PENDING",
           "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "created_ns": time.time_ns(),
           "expires": time.time() + _PENDING_TTL}
    row.update(extra)
    data["pending"].append(row)
    _save(data)
    return row


def _end_pending_locked(data: dict, op_id: str, state: str) -> None:
    for row in data["pending"]:
        if row.get("id") == op_id and row.get("state") == "PENDING":
            row["state"] = state
            row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    _save(data)


# ------------------------------------------------------------ release ledger
def record_release(manifest: dict, *, decision: str, session_id: str,
                   delivery: dict | None = None,
                   public_key_path: str = "") -> dict:
    """Append an immutable release record; actor is SERVER-DERIVED (F4)."""
    actor = _trusted_actor(session_id)
    if decision != qg.RELEASE:
        raise ReleaseError("only-release-decision-can-be-recorded")
    if not _valid_id(manifest.get("release_id")):
        raise ReleaseError("invalid-release-id")
    if delivery is not None and not isinstance(delivery, dict):
        raise ReleaseError("delivery-must-be-mapping")
    initial_digest = _decision_fingerprint(manifest)
    snap_manifest = copy.deepcopy(manifest)
    frozen_delivery = copy.deepcopy(delivery) if delivery is not None else {}
    initial_delivery_digest = _decision_fingerprint(frozen_delivery)
    project = snap_manifest["project"]
    verify = verify_manifest(snap_manifest, project,
                             require_signature=True,
                             public_key_path=trusted_public_key_path())
    if verify["status"] != opstatus.PASS:
        raise ReleaseError("signed-manifest-required")
    _require_canonical_release(snap_manifest)
    approval = _approval_for(snap_manifest, session_id, actor)
    entry = {"id": snap_manifest["release_id"], "kind": "release",
             "project": snap_manifest["project"], "version": snap_manifest["version"],
             "artifact_path": snap_manifest["artifact_path"],
             "artifact_sha256": snap_manifest["artifact_sha256"],
             "channel": snap_manifest["channel"], "decision": decision,
             "actor": actor, "actor_trusted": True,
             "declared_actor": approval.get("actor", ""),
             "session_id": session_id, "approval_id": approval["token"],
             "evidence": snap_manifest["evidence"],
              "delivery": frozen_delivery,
             "signature": snap_manifest["signature"], "manifest": snap_manifest,
             "history": [{"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "action": "released", "actor": actor}]}
    _hook("release-verified")
    _crash("before-record")
    snap = _data_path("release_artifacts/" + entry["id"] + ".bin")
    ev_snap = _data_path("release_artifacts/" + entry["id"] + ".evidence")
    with _LOCK, _lock():
        data = _load()
        _settle_pending_locked(data)
        if any(r["id"] == entry["id"] for r in data["releases"]):
            raise ReleaseError("release-replay")
        if _live_pending(data, "rollback"):
            raise ReleaseError("rollback-in-progress")
        _begin_pending_locked(data, "release", entry["id"], entry["project"])
        try:
            # R1: RE-RESOLVE and REVALIDATE inside the lock. Read each source
            # exactly once, hash those very bytes, and require equality with
            # the signed manifest BEFORE any snapshot is written.
            artifact = _contained_path(entry["project"],
                                       str(snap_manifest["artifact_path"]))
            ev_file = _contained_path(entry["project"],
                                      str(snap_manifest["evidence"]["path"]))
            _hook("release-lock-acquired")
            # R5: reject any caller-owned mutation since initial verify.
            if (manifest != snap_manifest or
                    _decision_fingerprint(manifest) != initial_digest):
                raise ReleaseError("manifest-mutated-by-caller")
            if ((delivery or {}) != frozen_delivery or
                    _decision_fingerprint(delivery or {}) !=
                    initial_delivery_digest):
                raise ReleaseError("delivery-mutated-by-caller")
            recheck = verify_manifest(
                snap_manifest, project, require_signature=True,
                public_key_path=trusted_public_key_path())
            if recheck["status"] != opstatus.PASS:
                raise ReleaseError("manifest-revalidation-failed")
            if _approval_for(snap_manifest, session_id, actor)["token"] != \
                    approval["token"]:
                raise ReleaseError("approval-rebinding-failed")
            art_bytes = artifact.read_bytes()
            art_hash = _bytes_sha(art_bytes)
            if art_hash != snap_manifest["artifact_sha256"]:
                raise ReleaseError("artifact-changed-in-window")
            ev_bytes = ev_file.read_bytes()
            ev_hash = _bytes_sha(ev_bytes)
            ev_meta = snap_manifest["evidence"]
            if (ev_hash != ev_meta["sha256"] or
                    len(ev_bytes) != ev_meta["bytes"]):
                raise ReleaseError("evidence-changed-in-window")
            _hook("release-rechecked")
            _crash("before-snapshot")
            # LAST canonical revalidation before any durable snapshot write.
            _require_canonical_release(snap_manifest)
            _atomic_write(snap, art_bytes)
            snap_hash = _sha(snap)
            if snap_hash != art_hash or snap_hash != snap_manifest["artifact_sha256"]:
                raise ReleaseError("snapshot-hash-mismatch")
            # Evidence snapshot gets the same byte-for-byte consistency check.
            _atomic_write(ev_snap, ev_bytes)
            ev_snap_hash = _sha(ev_snap)
            if (ev_snap_hash != ev_hash or
                    ev_snap_hash != ev_meta["sha256"]):
                raise ReleaseError("evidence-snapshot-hash-mismatch")
            entry["snapshot_path"] = str(snap.relative_to(_STORE.parent))
            entry["snapshot_sha256"] = snap_hash
            entry["evidence_snapshot_path"] = str(ev_snap.relative_to(
                _STORE.parent))
            entry["evidence_snapshot_sha256"] = ev_snap_hash
            _crash("after-snapshot")
            _hook("snapshot-recheck")
            # Final recheck immediately before the append: no successful
            # record may ever point at bytes that differ from the manifest.
            if (_sha(snap) != snap_manifest["artifact_sha256"] or
                    _sha(ev_snap) != ev_meta["sha256"]):
                raise ReleaseError("snapshot-hash-mismatch")
            # FINAL boundary: canonical report/evidence are re-read AFTER the
            # snapshots exist and IMMEDIATELY before the durable ledger commit.
            _hook("release-final-quality")
            _require_canonical_release(snap_manifest)
            entry["seq"] = 1 + len([r for r in data["releases"]
                                    if r.get("kind") == "release" and
                                    r.get("project") == entry["project"] and
                                    r.get("channel") == entry["channel"]])
            for pending in data["pending"]:
                if (pending.get("id") == entry["id"] and
                        pending.get("state") == "PENDING"):
                    pending["state"] = "COMPLETED"
                    pending["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            data["releases"].append(entry)
            _hook("release-commit")
            _save(data)                     # single durable commit
            _hook("release-post-commit")
            # Post-commit byte proof is the LAST operation before return: an
            # external writer that mutated either snapshot inside either
            # commit seam retracts the record.
            if (_sha(snap) != snap_manifest["artifact_sha256"] or
                    _sha(ev_snap) != ev_meta["sha256"]):
                data["releases"] = [r for r in data["releases"]
                                    if r.get("id") != entry["id"]]
                for pending in data["pending"]:
                    if pending.get("id") == entry["id"]:
                        pending["state"] = "FAILED"
                        pending["settled_at"] = time.strftime(
                            "%Y-%m-%dT%H:%M:%S")
                _save(data)
                raise ReleaseError("snapshot-hash-mismatch-after-commit")
        except Exception:
            # NEVER report failure while leaving a successful record behind.
            data["releases"] = [r for r in data["releases"]
                                if r.get("id") != entry["id"]]
            for pending in data["pending"]:
                if pending.get("id") == entry["id"]:
                    pending["state"] = "FAILED"
                    pending["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            try:
                _save(data)
            except OSError as exc:
                raise ReleaseError(
                    "ledger-retraction-failed-record-unreliable") from exc
            for path in (snap, ev_snap):
                if path.exists():
                    try:
                        path.unlink()
                    except OSError:
                        pass
            raise
    _crash("after-record")
    return entry


def _validate_chronology(data: dict, project: str = "") -> None:
    """ONE model: seq is a dense, positive, append-order index per
    (project, channel). Multi-project/channel histories never share seqs.

    The ledger's physical order MUST equal [1..N] inside every group, so
    reordered, duplicated, missing, negative, altered or non-integer values
    are all rejected without weakening manifest/signature validation.
    """
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in data["releases"]:
        if row.get("kind") != "release":
            continue
        key = (str(row.get("project") or ""), str(row.get("channel") or ""))
        groups.setdefault(key, []).append(row)
    for (group_project, _channel), rows in groups.items():
        if project and group_project != project:
            continue
        seqs = []
        for row in rows:
            value = row.get("seq")
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ReleaseError("chronology-invalid-seq")
            seqs.append(value)
        if len(set(seqs)) != len(seqs):
            raise ReleaseError("chronology-duplicate-seq")
        if seqs != list(range(1, len(seqs) + 1)):
            raise ReleaseError("chronology-nonmonotonic-seq")


def verify_ledger_binding(entry: dict, project: str = "") -> None:
    """Reject duplicated/transplanted ledger metadata (R6)."""
    m = entry.get("manifest")
    if not isinstance(m, dict) or m.get("schema") != SCHEMA:
        raise ReleaseError("ledger-binding-manifest-invalid")
    if entry.get("kind") not in ("release", "rollback", "rollback-recovery"):
        raise ReleaseError("ledger-binding-kind-invalid")
    if project and (entry.get("project") != project or m.get("project") !=
                    project):
        raise ReleaseError("ledger-binding-project-mismatch")
    if m.get("project") != entry.get("project"):
        raise ReleaseError("ledger-binding-project-mismatch")
    if entry.get("kind") != "release":
        return
    pairs = {"id": "release_id", "channel": "channel", "version": "version",
             "artifact_path": "artifact_path",
             "artifact_sha256": "artifact_sha256",
             "approval_id": "approval_id", "decision": "quality_decision"}
    for ledger_key, manifest_key in pairs.items():
        if entry.get(ledger_key) != m.get(manifest_key):
            raise ReleaseError("ledger-binding-" + ledger_key)
    ev, mev = entry.get("evidence") or {}, m.get("evidence") or {}
    for key in ("path", "sha256", "bytes", "id", "revision"):
        if ev.get(key) != mev.get(key):
            raise ReleaseError("ledger-binding-evidence-" + key)
    sig, msig = entry.get("signature") or {}, m.get("signature") or {}
    for key in ("algorithm", "key_id", "signature", "verified"):
        if sig.get(key) != msig.get(key):
            raise ReleaseError("ledger-binding-signature-" + key)
    result = verify_manifest(
        m, m["project"], require_signature=True,
        public_key_path=trusted_public_key_path(),
        check_current_artifact=False, check_current_evidence=False)
    if result["status"] != opstatus.PASS:
        raise ReleaseError("ledger-binding-unverified")


def list_all_records(project: str = "") -> list[dict]:
    return [r for r in _load()["releases"]
            if not project or r.get("project") == project]


def list_release_records(project: str = "") -> list[dict]:
    data = _load()
    _validate_chronology(data, project)
    rows = [r for r in data["releases"]
            if r.get("kind") == "release" and
            (not project or r.get("project") == project)]
    for row in rows:
        verify_ledger_binding(row, project)
    return rows


def list_rollback_records(project: str = "") -> list[dict]:
    return [r for r in list_all_records(project)
            if str(r.get("kind") or "").startswith("rollback")]


def get_release_record(project: str, release_id: str) -> dict:
    found = [r for r in list_release_records(project)
             if r.get("id") == release_id]
    if not found:
        raise ReleaseError("release-not-found")
    return found[-1]


def _evidence_snapshot_ok(target: dict) -> bool:
    ev = (target.get("manifest") or {}).get("evidence") or {}
    try:
        snap = _data_path(str(target.get("evidence_snapshot_path") or ""))
    except ReleaseError:
        return False
    if not snap.is_file():
        return False
    payload = snap.read_bytes()      # ONE read: hash and size from same bytes
    sha, size = _bytes_sha(payload), len(payload)
    expected_id = hashlib.sha256(
        ("%s|%s|%s" % (ev.get("path"), sha, size)).encode()).hexdigest()[:24]
    return (sha == ev.get("sha256") == target.get(
        "evidence_snapshot_sha256") and size == ev.get("bytes") and
        ev.get("id") == expected_id and ev.get("revision") == sha[:16])


def _validate_target(target: dict, project: str) -> dict:
    """Revalidate signature, manifest and both content-bound snapshots."""
    verify = verify_manifest(target["manifest"], project,
                             require_signature=True,
                             public_key_path=trusted_public_key_path(),
                             check_current_artifact=False,
                             check_current_evidence=False)
    if verify["status"] != opstatus.PASS:
        raise ReleaseError("rollback-target-not-verified")
    snap = _data_path(str(target.get("snapshot_path") or ""))
    if not snap.is_file():
        raise ReleaseError("rollback-target-tampered")
    snap_sha = _sha(snap)
    if (snap_sha != target.get("snapshot_sha256") or
            snap_sha != (target.get("manifest") or {}).get(
                "artifact_sha256")):
        raise ReleaseError("rollback-target-tampered")
    if not _evidence_snapshot_ok(target):
        raise ReleaseError("rollback-target-evidence-tampered")
    return target


def _resolve_target(rows: list[dict], channel: str, current_id: str) -> dict:
    """R7: current must be the LATEST release; target its predecessor only."""
    eligible = [r for r in rows if r.get("kind") == "release" and
                r.get("channel") == channel]
    if not eligible:
        raise ReleaseError("no-verified-rollback-target")
    current = [r for r in eligible if r.get("id") == current_id]
    if not current:
        raise ReleaseError("rollback-current-not-found")
    current_seq = int(current[0].get("seq") or 0)
    latest_seq = max(int(r.get("seq") or 0) for r in eligible)
    if current_seq != latest_seq:
        raise ReleaseError("rollback-current-not-latest")
    predecessors = [r for r in eligible
                    if int(r.get("seq") or 0) < current_seq]
    if not predecessors:
        raise ReleaseError("no-verified-rollback-target")
    return max(predecessors, key=lambda r: int(r.get("seq") or 0))


def _target_from_data_locked(data: dict, project: str, channel: str,
                             current_id: str) -> dict:
    """Resolve the target FROM the canonical ledger held under our lock."""
    _validate_chronology(data, project)
    rows = [r for r in data["releases"]
            if not project or r.get("project") == project]
    for row in rows:
        if row.get("kind") == "release":
            verify_ledger_binding(row, project)
    return _validate_target(_resolve_target(rows, channel, current_id),
                            project)


def rollback_target(project: str, channel: str, current_id: str) -> dict:
    """READ-ONLY: resolve the previous VERIFIED, signed release."""
    data = _load()
    _validate_chronology(data, project)
    rows = [r for r in data["releases"]
            if not project or r.get("project") == project]
    for row in rows:
        if row.get("kind") == "release":
            verify_ledger_binding(row, project)
    return _validate_target(_resolve_target(rows, channel, current_id),
                            project)


def _rollback_done(data: dict, project: str = "", rollback_id: str = "") -> bool:
    """A PASS rollback or recovery finalizes this project's one-shot op."""
    for row in data["releases"]:
        # A REVERSED recovery proves a rollback WAS applied before the crash;
        # it still consumes the one-shot. NOT_APPLIED never does (R10).
        if row.get("result") not in ("PASS", "REVERSED"):
            continue
        if project and row.get("project") != project:
            continue
        if row.get("kind") == "rollback":
            return True
        if row.get("kind") == "rollback-recovery" and (
                not rollback_id or row.get("rollback_id") == rollback_id):
            return True
    return False


def execute_rollback(project: str, channel: str, current_id: str,
                     session_id: str, *, destination: str = "",
                     public_key_path: str = "") -> dict:
    """Controlled LOCAL restore of a verified previous release.

    No deployment, publish or external/destructive operation is performed.
    The pre-rollback destination is backed up so the change is recoverable.
    """
    actor = _trusted_actor(session_id)
    early_target = rollback_target(project, channel, current_id)
    dest_rel = destination or str(
        early_target["manifest"]["artifact_path"])
    if _rollback_done(_load(), project=project):
        raise ReleaseError("rollback-already-executed")
    _hook("rollback-target-resolved")
    rollback_id = "rb-" + secrets.token_hex(8)
    backup = _data_path("rollback_backups/" + rollback_id + ".bin")
    entry = None
    with destination_lock(project, dest_rel):
        with _LOCK, _lock():
            data = _load()
            _settle_pending_locked(data)
            if _live_pending(data, "release"):
                raise ReleaseError("release-in-progress")
            if _live_pending(data, "rollback"):
                raise ReleaseError("rollback-in-progress")
            if _rollback_done(data, project=project):
                raise ReleaseError("rollback-already-executed")
            # R2: re-resolve from canonical ledger state INSIDE the lock and
            # revalidate signature, manifest and BOTH content-bound snapshots.
            target = _target_from_data_locked(data, project, channel,
                                              current_id)
            locked_dest_rel = destination or str(
                target["manifest"]["artifact_path"])
            if locked_dest_rel != dest_rel:
                raise ReleaseError("rollback-destination-moved")
            dest = _contained_path(project, dest_rel)
            snap = _data_path(str(target["snapshot_path"]))
            if not snap.is_file():
                raise ReleaseError("rollback-target-tampered")
            snap_bytes = snap.read_bytes()
            snap_hash = _bytes_sha(snap_bytes)
            expected_sha = target["manifest"]["artifact_sha256"]
            if snap_hash != expected_sha or snap_hash != target["snapshot_sha256"]:
                raise ReleaseError("rollback-target-tampered")
            if not _evidence_snapshot_ok(target):
                raise ReleaseError("rollback-target-evidence-tampered")
            if not dest.is_file():
                raise ReleaseError("rollback-destination-not-found")
            _hook("rollback-revalidated")
            _begin_pending_locked(
                data, "rollback", rollback_id, project,
                target_id=target["id"], destination=dest_rel,
                target_sha256=expected_sha,
                snapshot_path=str(snap.relative_to(_STORE.parent)),
                backup_path="", backup_sha256="", actor=actor,
                session_id=session_id)
            try:
                # Re-check the destination immediately before the restore: read
                # its bytes ONCE, back them up, and restore from the verified
                # snapshot bytes (not a second read that could be mutated).
                if not dest.is_file():
                    raise ReleaseError("rollback-destination-not-found")
                dest_bytes = dest.read_bytes()
                _atomic_write(backup, dest_bytes)
                backup_sha = _sha(backup)
                if backup_sha != _bytes_sha(dest_bytes):
                    raise ReleaseError("rollback-backup-mismatch")
                for pending in data["pending"]:
                    if pending.get("id") == rollback_id:
                        pending["backup_path"] = str(backup.relative_to(
                            _STORE.parent))
                        pending["backup_sha256"] = backup_sha
                _save(data)   # durable backup reference before any restore/crash
                _hook("rollback-before-restore")
                _crash("before-restore")
                # R3: an external writer may have changed the destination after
                # the backup was persisted. Re-read it NOW and require it to still
                # match the durable backup; never silently overwrite newer bytes.
                if not dest.is_file():
                    raise ReleaseError("rollback-destination-changed-before-restore")

                def mark_conflict(observed_sha, observed_bytes, reason):
                    for pending in data["pending"]:
                        if pending.get("id") == rollback_id:
                            pending["state"] = "CONFLICT"
                            pending["settled_at"] = time.strftime(
                                "%Y-%m-%dT%H:%M:%S")
                            pending["conflict"] = {
                                "reason": reason,
                                "expected_sha256": backup_sha,
                                "observed_sha256": observed_sha,
                                "observed_bytes": observed_bytes,
                                "target_sha256": expected_sha,
                                "backup_path": str(backup.relative_to(
                                    _STORE.parent)),
                                "destination": dest_rel,
                                "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                    _save(data)   # durable CONFLICT + evidence, no overwrite
                    raise ReleaseError(
                        "rollback-destination-conflict-before-restore")

                ident_before = _file_identity(dest)
                current_bytes = dest.read_bytes()
                current_sha = _bytes_sha(current_bytes)
                if ident_before != _file_identity(dest):
                    mark_conflict(current_sha, len(current_bytes),
                                  "identity-changed-during-read")
                if current_sha != backup_sha:
                    mark_conflict(current_sha, len(current_bytes),
                                  "bytes-changed-after-backup")
                _hook("rollback-destination-verified")
                if _file_identity(dest) != ident_before:
                    mark_conflict(_sha(dest), dest.stat().st_size,
                                  "identity-changed-before-restore")
                _hook("rollback-final-content-check")
                # Metadata can be preserved by a deliberate writer, so re-read the
                # CONTENT at the last possible moment. No operation except the
                # restore follows this check.
                final_ident = _file_identity(dest)
                final_bytes = dest.read_bytes()
                final_sha = _bytes_sha(final_bytes)
                if final_ident != _file_identity(dest):
                    mark_conflict(final_sha, len(final_bytes),
                                  "identity-changed-during-final-read")
                if final_sha != backup_sha:
                    mark_conflict(final_sha, len(final_bytes),
                                  "content-changed-before-restore")
                # Exact boundary: AFTER final validation, BEFORE replacement.
                # A non-cooperating writer mutating here must lose nothing.
                _hook("rollback-before-replace")
                if (_file_identity(dest) != final_ident or
                        _bytes_sha(dest.read_bytes()) != backup_sha):
                    mark_conflict(_sha(dest), dest.stat().st_size,
                                  "content-changed-at-replace-boundary")
                _atomic_write(dest, snap_bytes)
                _hook("rollback-restored-before-verify")
                _crash("after-restore-before-verify")
                # Byte-for-byte proof AFTER the last mutation boundary and BEFORE
                # any success can be recorded.
                restored_sha = _sha(dest)
                if restored_sha != expected_sha:
                    raise ReleaseError("rollback-restore-hash-mismatch")
                entry = {"id": rollback_id, "kind": "rollback", "project": project,
                         "channel": channel, "target_id": target["id"],
                         "target_version": target["version"],
                         "destination": dest_rel,
                         "snapshot_sha256": snap_hash,
                         "restored_sha256": restored_sha,
                         "backup_sha256": backup_sha, "actor": actor,
                         "actor_trusted": True, "session_id": session_id,
                         "result": "PASS", "status": opstatus.PASS,
                         "external_operation": False,
                         "seq": len(data["releases"]) + 1,
                         "history": [{"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                      "action": "rollback-restored",
                                      "actor": actor}]}
                _crash("before-rollback-record")
                _hook("rollback-commit")
                for pending in data["pending"]:
                    if (pending.get("id") == rollback_id and
                            pending.get("state") == "PENDING"):
                        pending["state"] = "COMPLETED"
                        pending["settled_at"] = time.strftime(
                            "%Y-%m-%dT%H:%M:%S")
                    # Supersede any other rollback marker so a later recovery
                    # cannot restore an old backup over this local restore.
                    if (pending.get("kind") == "rollback" and
                            pending.get("id") != rollback_id and
                            pending.get("state") in ("PENDING", "EXPIRED")):
                        pending["state"] = "SUPERSEDED"
                        pending["settled_at"] = time.strftime(
                            "%Y-%m-%dT%H:%M:%S")
                data["releases"].append(entry)
                _save(data)                     # single durable commit
                _hook("rollback-post-commit")
                # Post-commit byte proof is the LAST operation before return.
                if _sha(dest) != expected_sha:
                    data["releases"] = [r for r in data["releases"]
                                        if r.get("id") != rollback_id]
                    for pending in data["pending"]:
                        if pending.get("id") == rollback_id:
                            pending["state"] = "FAILED"
                            pending["settled_at"] = time.strftime(
                                "%Y-%m-%dT%H:%M:%S")
                    _save(data)
                    raise ReleaseError(
                        "rollback-restore-hash-mismatch-after-commit")
            except Exception:
                # No PASS may survive a failed operation; keep a recoverable
                # FAILED marker and the backup for explicit recovery.
                data["releases"] = [r for r in data["releases"]
                                    if r.get("id") != rollback_id]
                for pending in data["pending"]:
                    if (pending.get("id") == rollback_id and
                            pending.get("state") == "PENDING"):
                        pending["state"] = "FAILED"
                        pending["settled_at"] = time.strftime(
                            "%Y-%m-%dT%H:%M:%S")
                try:
                    _save(data)
                except OSError as exc:
                    raise ReleaseError(
                        "ledger-retraction-failed-record-unreliable") from exc
                raise
        _crash("after-rollback-record")
        return entry


def recover_rollback(project: str, session_id: str) -> list[dict]:
    """Recover crash-interrupted rollbacks from their durable backups.

    Only the NEWEST pending rollback for a project is eligible; older markers
    are superseded. A durable CONFLICT is terminal: recovery never overwrites
    bytes that an independent writer changed.
    """
    actor = _trusted_actor(session_id)
    recovered = []
    rels = [str(r.get("destination") or "") for r in _load()["pending"]
            if r.get("kind") == "rollback" and r.get("project") == project
            and r.get("state") in ("PENDING", "EXPIRED", "FAILED",
                                   "CONFLICT")]
    with destination_locks(project, rels):
        with _LOCK, _lock():
            data = _load()
            finalized = _rollback_done(data, project=project)

            def close(row, result, status, dest_state="", **extra):
                entry = {"id": "rbr-" + secrets.token_hex(8),
                         "kind": "rollback-recovery", "project": project,
                         "rollback_id": row["id"],
                         "target_id": row.get("target_id", ""),
                         "result": result, "status": status,
                         "destination_state": dest_state,
                         "actor": actor, "actor_trusted": True,
                         "session_id": session_id, "external_operation": False,
                         "seq": len(data["releases"]) + 1}
                entry.update(extra)
                entry["history"] = [{"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                                     "action": "rollback-recovered-" +
                                     dest_state.lower() if dest_state else
                                     "rollback-recovery-closed", "actor": actor}]
                data["releases"].append(entry)
                recovered.append(entry)
                return entry

            eligible = [r for r in data["pending"]
                        if r.get("kind") == "rollback" and
                        r.get("project") == project and
                        r.get("state") in ("PENDING", "EXPIRED", "FAILED",
                                           "CONFLICT")]
            eligible.sort(key=lambda r: int(r.get("created_ns") or 0),
                          reverse=True)
            newest_id = eligible[0]["id"] if eligible else ""
            for row in list(data["pending"]):
                if row.get("kind") != "rollback" or row.get("project") != project:
                    continue
                if row.get("state") not in ("PENDING", "EXPIRED", "FAILED",
                                            "CONFLICT"):
                    continue
                if (row["id"] != newest_id or finalized or
                        _rollback_done(data, project, row["id"])):
                    close(row, "SUPERSEDED", opstatus.BLOCKED, "superseded")
                    row["state"] = "SUPERSEDED"
                    row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                    continue
                dest = _contained_path(project,
                                       str(row.get("destination") or ""))
                backup_rel = str(row.get("backup_path") or "")
                try:
                    backup = _data_path(backup_rel) if backup_rel else None
                except ReleaseError:
                    backup = None
                dest_sha = _sha(dest) if dest.is_file() else ""
                backup_sha = str(row.get("backup_sha256") or "")
                target_sha = str(row.get("target_sha256") or "")
                backup_ok = bool(backup and backup.is_file() and
                                 _sha(backup) == backup_sha)
                if dest_sha and target_sha and dest_sha == target_sha:
                    dest_state = "POST_RESTORE"
                elif backup_ok and dest_sha == backup_sha:
                    dest_state = "ORIGINAL_BACKUP"
                else:
                    dest_state = "CONFLICT"
                evidence = {"observed_sha256": dest_sha,
                            "expected_backup_sha256": backup_sha,
                            "expected_target_sha256": target_sha,
                            "prior_conflict": dict(row.get("conflict") or {})}
                if row.get("state") == "CONFLICT":
                    # TERMINAL: never write, never upgrade to PASS even if the
                    # bytes later happen to match a known state.
                    close(row, "CONFLICT", opstatus.BLOCKED, dest_state,
                          **evidence)
                    row["state"] = "CONFLICT_CLOSED"
                    row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                    continue
                result, status = "CONFLICT", opstatus.BLOCKED
                if dest_state == "POST_RESTORE":
                    if backup_ok:
                        # Revalidate under the SAME destination lock immediately
                        # before any write. An independently modified/unknown
                        # destination is never overwritten with a stale backup.
                        # The hook/crash boundaries sit BEFORE this final read so
                        # a mutation at either seam is always observed.
                        _hook("recovery-classified")
                        _crash("during-recovery")
                        final_sha = _sha(dest) if dest.is_file() else ""
                        if final_sha == target_sha:
                            final_state = "POST_RESTORE"
                        elif final_sha == backup_sha:
                            final_state = "ORIGINAL_BACKUP"
                        else:
                            final_state = "CONFLICT"
                        if final_state != "POST_RESTORE":
                            close(row, "CONFLICT", opstatus.BLOCKED,
                                  final_state, observed_sha256=final_sha,
                                  expected_backup_sha256=backup_sha,
                                  expected_target_sha256=target_sha)
                            row["state"] = "CONFLICT"
                            row["settled_at"] = time.strftime(
                                "%Y-%m-%dT%H:%M:%S")
                            continue
                        # Exact recovery boundary, after final validation.
                        if _sha(dest) != target_sha:
                            close(row, "CONFLICT", opstatus.BLOCKED,
                                  "CONFLICT", observed_sha256=_sha(dest),
                                  expected_backup_sha256=backup_sha,
                                  expected_target_sha256=target_sha)
                            row["state"] = "CONFLICT"
                            row["settled_at"] = time.strftime(
                                "%Y-%m-%dT%H:%M:%S")
                            continue
                        _hook("recovery-before-replace")
                        if _sha(dest) != target_sha:
                            close(row, "CONFLICT", opstatus.BLOCKED,
                                  "CONFLICT", observed_sha256=_sha(dest),
                                  expected_backup_sha256=backup_sha,
                                  expected_target_sha256=target_sha)
                            row["state"] = "CONFLICT"
                            row["settled_at"] = time.strftime(
                                "%Y-%m-%dT%H:%M:%S")
                            continue
                        _atomic_write(dest, backup.read_bytes())
                        ok = _sha(dest) == backup_sha
                        # A reversal is NOT a successful rollback record.
                        result = "REVERSED" if ok else "RESTORE_FAILED"
                        status = opstatus.PASS if ok else opstatus.BLOCKED
                    else:
                        result, status = "NO_BACKUP", opstatus.BLOCKED
                elif dest_state == "ORIGINAL_BACKUP":
                    # Destination was never changed: safe abort, NOT success.
                    result, status = "NOT_APPLIED", opstatus.PASS
                close(row, result, status, dest_state, **evidence)
                if result == "REVERSED":
                    finalized = True
                row["state"] = ("RECOVERED" if result in
                                ("REVERSED", "NOT_APPLIED") else "CONFLICT")
                row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            if recovered:
                _save(data)
        return recovered
