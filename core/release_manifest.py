"""AF Phase 09 — governed, versioned release manifest and decision ledger.

Extends the EXISTING canonical contracts (release, quality_gate, opstatus,
action_gate, confirmations, panelauth). No second registry, no new quality
system, no release/publish side effect in this module.

Signing uses an operator-supplied OpenSSL private key whose PATH is read only
from the environment. No key bytes enter the repository, log or report.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import core.config as config
from core import (action_gate, boundary, confirmations, opstatus, panelauth,
                  production_assets, quality_gate as qg, release as rel)

SCHEMA = "af-release-manifest-1.0"
LEDGER_SCHEMA = "af-release-ledger-1.0"
MANIFEST_FILE = "release.manifest.json"
SIG_FILE = "MANIFEST.sig"
PUB_FILE = "MANIFEST.pub"
PUBLIC_KEY_ENV = "AF_RELEASE_PUBLIC_KEY"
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
    return {"schema": LEDGER_SCHEMA, "releases": []}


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
    for row in data["releases"]:
        if (not isinstance(row, dict) or not isinstance(row.get("id"), str) or
                not isinstance(row.get("artifact_path"), str) or
                not isinstance(row.get("artifact_sha256"), str) or
                not isinstance(row.get("history"), list)):
            raise ReleaseError("ledger-invalid-entry")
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


def _decision_fingerprint(data: dict) -> str:
    blob = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def _sha(path: Path) -> str:
    return production_assets.sha256_file(path)


def build_manifest(project: str, artifact_path: str,
                   quality_report: dict, decision: str, channel: str,
                   *, approval_id: str = "", release_id: str = "") -> dict:
    """Build a versioned, schema-validated manifest bound to real evidence."""
    if decision not in (qg.RELEASE, qg.HOLD, qg.BLOCK_RELEASE):
        raise ReleaseError("invalid-release-decision")
    artifact = config.PROJECTS_DIR / project / artifact_path
    if not artifact.is_file():
        raise ReleaseError("artifact-not-found")
    gate = quality_gate_result(quality_report)
    if gate["decision"] != decision:
        raise ReleaseError("decision-quality-mismatch")
    version = rel.project_version(config.PROJECTS_DIR / project)
    manifest = {
        "schema": SCHEMA, "project": project,
        "release_id": release_id or "rel-" + secrets.token_hex(8),
        "version": version, "artifact_path": artifact_path,
        "artifact_sha256": _sha(artifact),
        "artifact_bytes": artifact.stat().st_size,
        "producer": str((quality_report or {}).get("producer") or
                        "canonical-specialist-engine"),
        "provenance": dict((quality_report or {}).get("provenance") or {}),
        "quality_decision": decision, "quality_reasons": gate["reasons"],
        "critical_findings": gate["critical"], "high_findings": gate["high"],
        "evidence": str((quality_report or {}).get("evidence_path") or
                        "quality/release-evidence.json"),
        "approval_id": str(approval_id or ""), "channel": str(channel),
        "signature": {"algorithm": "", "key_id": "", "signature": "",
                      "verified": False},
        "limitations": list((quality_report or {}).get("limitations") or []),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    manifest["manifest_sha256"] = _decision_fingerprint({
        k: v for k, v in manifest.items()
        if k not in ("manifest_sha256", "signature")})
    return manifest


def quality_gate_result(report: dict) -> dict:
    """Use ONLY the canonical severity-first quality gate."""
    return qg.gate(report or {})


def verify_manifest(manifest: dict, project: str,
                    *, require_signature: bool = False,
                    public_key_path: str | None = None,
                    artifact_path: Path | None = None,
                    check_current_artifact: bool = True) -> dict:
    records = []
    records.append(action_gate.evidence(
        opstatus.PASS if manifest.get("schema") == SCHEMA else opstatus.FAIL,
        "manifest-schema", ""))
    if check_current_artifact:
        artifact = artifact_path or (config.PROJECTS_DIR / project /
                                     str(manifest.get("artifact_path") or ""))
        real = _sha(artifact) if artifact.is_file() else ""
        records.append(action_gate.evidence(
            opstatus.PASS if real and real == manifest.get("artifact_sha256")
            else opstatus.FAIL, "artifact-sha256", ""))
    if check_current_artifact:
        records.append(action_gate.evidence(
            opstatus.PASS if manifest.get("version") ==
            rel.project_version(config.PROJECTS_DIR / project)
            else opstatus.FAIL, "version-binding", ""))
    records.append(action_gate.evidence(
        opstatus.PASS if manifest.get("quality_decision") == qg.RELEASE
        else opstatus.BLOCKED, "quality-decision", ""))
    body = {k: v for k, v in manifest.items()
            if k not in ("manifest_sha256", "signature")}
    records.append(action_gate.evidence(
        opstatus.PASS if _decision_fingerprint(body) ==
        manifest.get("manifest_sha256") else opstatus.FAIL,
        "manifest-integrity", ""))
    if require_signature:
        # Never trust the manifest's self-asserted "verified" flag: re-check the
        # real detached signature with the TRUSTED key on every verification.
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


def _crash(stage: str) -> None:
    """Deterministic fault-injection boundary for real process-kill tests."""
    if os.environ.get("AF_P09_CRASH_AT") == stage:
        os._exit(97)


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


def sign_manifest(manifest: dict, *, key_path_env: str,
                  confirm_token: str, session_id: str,
                  public_key_path: str = "") -> dict:
    """Detached RSA-SHA256 signature. Key path comes ONLY from environment."""
    key = os.environ.get(key_path_env, "")
    if not key or not Path(key).is_file():
        raise ReleaseError("signing-key-unavailable")
    principal = panelauth.principal_for_session(session_id)
    if not principal:
        raise ReleaseError("authenticated-session-required")
    if verify_manifest(manifest, manifest["project"])["status"] != opstatus.PASS:
        raise ReleaseError("manifest-not-verified")
    proposal = confirmations.peek(confirm_token, manifest["project"],
                                  session_id)
    payload = proposal.get("payload") or {}
    expected = {"release_id": manifest["release_id"],
                "artifact_sha256": manifest["artifact_sha256"],
                "version": manifest["version"],
                "approval_id": manifest.get("approval_id", ""),
                "decision": manifest["quality_decision"],
                "channel": manifest["channel"], "actor": principal}
    for k, v in expected.items():
        if payload.get(k) != v:
            raise ReleaseError("confirmation-binding-mismatch:" + k)
    # One-shot approval is consumed BEFORE the signing operation.
    confirmations.consume(confirm_token, manifest["project"], session_id)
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


def record_release(manifest: dict, *, decision: str,
                   actor: str, delivery: dict | None = None,
                   public_key_path: str = "") -> dict:
    """Append an immutable release record after a successful verdict.

    The verification key is ALWAYS the trusted operator key; a caller-supplied
    ``public_key_path`` is ignored so nobody can self-certify a release.
    """
    if decision != qg.RELEASE:
        raise ReleaseError("only-release-decision-can-be-recorded")
    verify = verify_manifest(manifest, manifest["project"],
                             require_signature=True,
                             public_key_path=trusted_public_key_path())
    if verify["status"] != opstatus.PASS:
        raise ReleaseError("signed-manifest-required")
    entry = {"id": manifest["release_id"], "kind": "release",
             "project": manifest["project"], "version": manifest["version"],
             "artifact_path": manifest["artifact_path"],
             "artifact_sha256": manifest["artifact_sha256"],
             "channel": manifest["channel"], "decision": decision,
             "actor": actor, "delivery": delivery or {},
             "signature": manifest["signature"], "manifest": manifest,
             "history": [{"at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "action": "released", "actor": actor}]}
    _crash("before-record")
    with _LOCK, _lock():
        data = _load()
        if any(r["id"] == entry["id"] for r in data["releases"]):
            raise ReleaseError("release-replay")
        entry["seq"] = len(data["releases"]) + 1
        data["releases"].append(entry)
        _save(data)
    _crash("after-record")
    return entry


def list_release_records(project: str = "") -> list[dict]:
    return [r for r in _load()["releases"]
            if not project or r.get("project") == project]


def get_release_record(project: str, release_id: str) -> dict:
    found = [r for r in list_release_records(project)
             if r.get("id") == release_id]
    if not found:
        raise ReleaseError("release-not-found")
    return found[-1]


def rollback_target(project: str, channel: str, current_id: str) -> dict:
    """Resolve the previous VERIFIED release; never rewrite history."""
    rows = [r for r in list_release_records(project)
            if r.get("channel") == channel and r.get("id") != current_id]
    if not rows:
        raise ReleaseError("no-verified-rollback-target")
    target = rows[-1]
    verify = verify_manifest(target["manifest"], project,
                             require_signature=True,
                             public_key_path=trusted_public_key_path(),
                             check_current_artifact=False)
    if verify["status"] != opstatus.PASS:
        raise ReleaseError("rollback-target-not-verified")
    return target
