"""AF Phase 09 — release cost governance and idempotent channel claims.

Reuses the canonical confirmations one-shot/session contract, opstatus and
action_gate evidence. A budget reservation is persisted under the SAME flock as
the approval check, so check + reserve is one operation across processes. No
payment, external publish or real spend is performed here.
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import core.config as config
from core import action_gate, confirmations, opstatus, panelauth

STORE_SCHEMA = "af-release-governance-1.0"
_CONFIG = config.PROJECT_ROOT / "config" / "release_policy.json"
_STORE = config.PROJECT_ROOT / "data" / "release_governance.json"
_LOCK = threading.RLock()
_KNOWN_CHANNELS = ("local", "downloads", "manual")
_RESERVATION_TTL = 15 * 60
_RESERVED = "RESERVED"
_CONSUMED = "CONSUMED"
_CANCELLED = "CANCELLED"
_EXPIRED = "EXPIRED"
_STATES = (_RESERVED, _CONSUMED, _CANCELLED, _EXPIRED)
_CRASH_ENV = "AF_P09_GOV_CRASH_AT"


class GovernanceError(RuntimeError):
    """Fail-closed release governance error."""


def _crash(stage: str) -> None:
    """Deterministic fault-injection boundary for real crash/recovery tests."""
    if os.environ.get(_CRASH_ENV) == stage:
        os._exit(97)


def _defaults() -> dict:
    # Zero-cost local delivery is a CONFIGURED fact, not a fabricated estimate.
    return {"schema": STORE_SCHEMA,
            "spending": {"per_release_usd": 0.0,
                         "daily_usd": 0.0,
                         "cost_source": "operator-configured-zero-local"},
            "channels": {c: {"cost_usd": 0.0,
                             "cost_source": "operator-configured-zero-local",
                             "external": False}
                         for c in _KNOWN_CHANNELS}}


def _policy() -> dict:
    try:
        data = json.loads(_CONFIG.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return _defaults()
    except (OSError, ValueError) as exc:
        raise GovernanceError("policy-unreadable:%s" %
                              type(exc).__name__) from exc
    if not isinstance(data, dict) or data.get("schema") != STORE_SCHEMA:
        raise GovernanceError("policy-invalid-root")
    merged = {**_defaults(), **data}
    spend = merged.get("spending") or {}
    channels = merged.get("channels") or {}
    if not isinstance(spend, dict) or not isinstance(channels, dict):
        raise GovernanceError("policy-invalid-sections")
    try:
        float(spend.get("per_release_usd") or 0)
        float(spend.get("daily_usd") or 0)
    except (TypeError, ValueError) as exc:
        raise GovernanceError("policy-invalid-limits") from exc
    return merged


def limits() -> dict:
    p = _policy()["spending"]
    return {"per_release_usd": float(p.get("per_release_usd") or 0),
            "daily_usd": float(p.get("daily_usd") or 0),
            "cost_source": str(p.get("cost_source") or "")}


@contextmanager
def _governance_lock():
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
    return {"schema": STORE_SCHEMA, "usage": [], "claims": [],
            "reservations": [], "approvals": []}


def _load() -> dict:
    try:
        text = _STORE.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty()
    except OSError as exc:
        raise GovernanceError("store-unreadable:%s" %
                              type(exc).__name__) from exc
    try:
        data = json.loads(text)
    except (ValueError, TypeError) as exc:
        raise GovernanceError("store-corrupt-json") from exc
    if (not isinstance(data, dict) or data.get("schema") != STORE_SCHEMA or
            not isinstance(data.get("usage"), list) or
            not isinstance(data.get("claims"), list)):
        raise GovernanceError("store-invalid-root")
    # Non-destructive additive migration from the pre-reservation store.
    for key in ("reservations", "approvals"):
        if key not in data:
            data[key] = []
        if not isinstance(data[key], list):
            raise GovernanceError("store-invalid-" + key)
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
            tmp.unlink()


def estimate_release_cost(project: str, channels: list) -> dict:
    """Real configured cost only; unknown/empty channel or cost => BLOCKED."""
    cfg = _policy()["channels"]
    total, rows = 0.0, []
    if not channels:
        return {"ok": False, "status": opstatus.BLOCKED, "total_usd": 0.0,
                "rows": [{"channel": "", "cost_usd": None,
                          "status": opstatus.BLOCKED, "reason": "no-channel"}],
                "project": project,
                "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    for channel in channels:
        name = str(channel)
        info = cfg.get(name)
        if not info or info.get("cost_usd") is None:
            rows.append({"channel": name, "cost_usd": None,
                         "status": opstatus.BLOCKED,
                         "reason": "no-cost-data"})
            continue
        try:
            amount = float(info["cost_usd"])
        except (TypeError, ValueError):
            rows.append({"channel": name, "cost_usd": None,
                         "status": opstatus.BLOCKED, "reason": "invalid-cost"})
            continue
        if amount < 0:
            rows.append({"channel": name, "cost_usd": None,
                         "status": opstatus.BLOCKED, "reason": "negative-cost"})
            continue
        total += amount
        rows.append({"channel": name, "cost_usd": amount,
                     "cost_source": str(info.get("cost_source") or "unknown"),
                     "status": opstatus.PASS})
    blocked = any(r["status"] != opstatus.PASS for r in rows)
    return {"ok": not blocked, "status": opstatus.BLOCKED if blocked
            else opstatus.PASS, "total_usd": round(total, 4),
            "rows": rows, "project": project,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S")}


def spent_today() -> float:
    today = time.strftime("%Y-%m-%d")
    return round(sum(float(e.get("cost_usd") or 0)
                     for e in _load()["usage"]
                     if str(e.get("at", "")).startswith(today)), 4)


def active_reserved_today(exclude_token: str = "") -> float:
    """Budget held by live RESERVED approvals (not yet consumed)."""
    now = time.time()
    return round(sum(float(r.get("cost_usd") or 0)
                     for r in _load()["reservations"]
                     if r.get("state") == _RESERVED and
                     float(r.get("expires") or 0) >= now and
                     r.get("token") != exclude_token), 4)


def _settle_expired_locked(data: dict) -> int:
    now = time.time()
    changed = 0
    for row in data.get("reservations", []):
        if (row.get("state") == _RESERVED and
                float(row.get("expires") or 0) < now):
            row["state"] = _EXPIRED
            row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            changed += 1
    if changed:
        _save(data)
    return changed


def _budget_check_locked(data: dict, estimate: dict,
                         exclude_token: str = "") -> dict:
    """Check limits against spent + live reservations inside the caller's lock."""
    if not estimate.get("ok"):
        raise GovernanceError("cost-data-required")
    lim = limits()                       # policy re-read at decision time
    amount = float(estimate.get("total_usd") or 0)
    spent = round(sum(float(e.get("cost_usd") or 0) for e in data["usage"]
                      if str(e.get("at", "")).startswith(
                          time.strftime("%Y-%m-%d"))), 4)
    held = round(sum(float(r.get("cost_usd") or 0)
                     for r in data["reservations"]
                     if r.get("state") == _RESERVED and
                     float(r.get("expires") or 0) >= time.time() and
                     r.get("token") != exclude_token), 4)
    records = [
        action_gate.evidence(
            opstatus.PASS if amount <= lim["per_release_usd"]
            else opstatus.BLOCKED, "per-release-limit",
            "%.4f / %.4f" % (amount, lim["per_release_usd"])),
        action_gate.evidence(
            opstatus.PASS if spent + held + amount <= lim["daily_usd"]
            else opstatus.BLOCKED, "daily-limit",
            "%.4f / %.4f" % (spent + held + amount, lim["daily_usd"]))]
    try:
        action_gate.require(records, "release-budget")
    except action_gate.ActionDenied as exc:
        raise GovernanceError(str(exc)) from exc
    return {"ok": True, "status": opstatus.PASS, "total_usd": amount,
            "spent_usd": spent, "reserved_usd": held}


def check_release_budget(project: str, estimate: dict) -> dict:
    """Standalone (non-reserving) check; kept for callers and regression tests."""
    return _budget_check_locked(_load(), estimate)


def release_fingerprint(project: str, release_id: str, artifact_sha256: str,
                        channels: list, cost_usd: float, actor: str,
                        session_id: str, evidence_sha256: str = "") -> str:
    blob = json.dumps({"project": project, "release_id": release_id,
                       "artifact_sha256": artifact_sha256, "channels": channels,
                       "cost_usd": cost_usd, "actor": actor,
                       "session_id": session_id,
                       "evidence_sha256": evidence_sha256},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def approval_subject(project: str, release_id: str, artifact_sha256: str,
                     evidence_sha256: str = "") -> str:
    """Stable one-approval-per-release identity.

    Deliberately independent of session, channel order and evidence revision:
    those are bound separately in the approval payload, while this identity
    prevents buying the same release twice and double-counting its budget.
    """
    blob = json.dumps({"project": project, "release_id": release_id,
                       "artifact_sha256": artifact_sha256},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def _find_reservation(data: dict, token: str) -> dict | None:
    for row in data["reservations"]:
        if row.get("token") == token:
            return row
    return None


def reservations(project: str = "") -> list[dict]:
    return [r for r in _load()["reservations"]
            if not project or r.get("project") == project]


def expire_release_reservations(project: str = "") -> int:
    """Persist expiry of stale RESERVED rows; frees their held budget."""
    with _LOCK, _governance_lock():
        return _settle_expired_locked(_load())


def _confirmation_alive(token: str, project: str, session_id: str) -> bool:
    try:
        confirmations.peek(token, project, session_id)
        return True
    except confirmations.ConfirmError:
        return False


def request_release_approval(project: str, release_id: str,
                             artifact_sha256: str, channels: list,
                             session_id: str, *, version: str = "",
                             decision: str = "", channel: str = "",
                             evidence_sha256: str = "") -> dict:
    """Atomically check budget, reserve it and create the one-shot approval."""
    actor = panelauth.principal_for_session(session_id)
    if not actor:
        raise GovernanceError("authenticated-session-required")
    estimate = estimate_release_cost(project, channels)
    if not estimate.get("ok"):
        raise GovernanceError("cost-data-required")
    fingerprint = release_fingerprint(
        project, release_id, artifact_sha256, list(channels),
        estimate["total_usd"], actor, session_id, evidence_sha256)
    subject = approval_subject(project, release_id, artifact_sha256,
                               evidence_sha256)
    token = secrets.token_urlsafe(18)
    cost_map = {str(row["channel"]): {
        "cost_usd": float(row["cost_usd"]),
        "cost_source": str(row.get("cost_source") or "")}
        for row in (estimate.get("rows") or [])}
    payload = {"project": project, "release_id": release_id,
               "artifact_sha256": artifact_sha256, "channels": list(channels),
               "version": version, "decision": decision,
               "channel": channel or (channels[0] if channels else ""),
               "cost_usd": estimate["total_usd"], "actor": actor,
               "cost_source": str((estimate.get("rows") or [{}])[0].get(
                   "cost_source") or ""),
               "cost_map": cost_map,
               "evidence_sha256": evidence_sha256,
               "release_fingerprint": fingerprint}
    with _LOCK, _governance_lock():
        data = _load()
        _settle_expired_locked(data)
        # Idempotent retry of the exact same request returns the SAME handle.
        changed = False
        for row in data["reservations"]:
            row_subject = row.get("subject") or approval_subject(
                str(row.get("project") or ""), str(row.get("release_id") or ""),
                str(row.get("artifact_sha256") or ""))
            if row_subject != subject:
                continue
            state = row.get("state")
            if state == _CONSUMED:
                raise GovernanceError("release-already-approved")
            if state == _RESERVED and \
                    float(row.get("expires") or 0) >= time.time():
                if _confirmation_alive(row["token"], project, session_id):
                    # Already reserved for this release: reuse that handle
                    # instead of creating a second spendable approval.
                    return {"confirm_token": row["token"],
                            "project": project, "action": "release-decision",
                            "reservation": "existing"}
                # Reservation survived a crash before its approval was written.
                row["state"] = _CANCELLED
                row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                changed = True
        if changed:
            _save(data)
        _budget_check_locked(data, estimate)
        row = {"token": token, "project": project, "release_id": release_id,
               "artifact_sha256": artifact_sha256, "channels": list(channels),
               "evidence_sha256": evidence_sha256, "cost_usd":
               estimate["total_usd"], "actor": actor, "session_id": session_id,
               "fingerprint": fingerprint, "subject": subject,
               "cost_map": cost_map, "state": _RESERVED,
               "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "expires": time.time() + _RESERVATION_TTL}
        data["reservations"].append(row)
        _save(data)                      # durable reservation BEFORE approval
        _crash("after-reserve")
        try:
            result = confirmations.create(
                project, "release-decision", payload, "اجازه انتشار؟",
                session_id, token=token)
        except Exception:
            found = _find_reservation(data, token)
            if found:
                found["state"] = _CANCELLED
                _save(data)
            raise
        result["reservation"] = "created"
        return result


def consume_release_approval(token: str, project: str, session_id: str,
                             expected_release_id: str,
                             expected_sha256: str, *,
                             expected_evidence_sha256: str = "") -> dict:
    """Consume the one-shot approval and settle its reservation atomically."""
    actor = panelauth.principal_for_session(session_id)
    if not actor:
        raise GovernanceError("authenticated-session-required")
    v = confirmations.consume(token, project, session_id)
    payload = v.get("payload") or {}
    if payload.get("release_id") != expected_release_id or \
            payload.get("artifact_sha256") != expected_sha256 or \
            payload.get("actor") != actor:
        raise GovernanceError("approval-binding-mismatch")
    if expected_evidence_sha256 and \
            payload.get("evidence_sha256") != expected_evidence_sha256:
        raise GovernanceError("evidence-revision-mismatch")
    with _LOCK, _governance_lock():
        data = _load()
        _settle_expired_locked(data)
        row = _find_reservation(data, token)
        if not row or row.get("state") != _RESERVED:
            raise GovernanceError("reservation-not-active")
        if row.get("fingerprint") != payload.get("release_fingerprint"):
            raise GovernanceError("reservation-fingerprint-mismatch")
        # R9: re-read and enforce ALL current limits INSIDE this same critical
        # section: per-release cap, daily cap, spent today, every other active
        # reservation, and the current channel cost AND cost source.
        try:
            current = estimate_release_cost(project,
                                            payload.get("channels") or [])
            current_map = {str(r["channel"]): {
                "cost_usd": float(r["cost_usd"]),
                "cost_source": str(r.get("cost_source") or "")}
                for r in (current.get("rows") or [])}
            approved_map = payload.get("cost_map")
            if (not current.get("ok") or
                    current["total_usd"] != float(payload.get("cost_usd") or 0) or
                    not all(v["cost_source"] for v in current_map.values()) or
                    not isinstance(approved_map, dict) or
                    current_map != approved_map or
                    row.get("cost_map") != approved_map):
                raise GovernanceError("policy-changed-at-consume")
            _budget_check_locked(data, current, exclude_token=token)
        except GovernanceError:
            # Burned confirmation must not leave a stale RESERVED hold.
            row["state"] = _CANCELLED
            row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
            _save(data)
            raise
        row["state"] = _CONSUMED
        row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        data["usage"].append({
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "project": project,
            "release_id": expected_release_id,
            "artifact_sha256": expected_sha256,
            "cost_usd": float(payload.get("cost_usd") or 0),
            "cost_basis": "operator-configured",
            "guarantee": "no external spend performed"})
        data["approvals"].append({
            "token": token, "project": project,
            "release_id": expected_release_id,
            "artifact_sha256": expected_sha256,
            "evidence_sha256": payload.get("evidence_sha256", ""),
            "version": payload.get("version", ""),
            "decision": payload.get("decision", ""),
            "channel": payload.get("channel", ""),
            "cost_usd": float(payload.get("cost_usd") or 0),
            "cost_map": dict(payload.get("cost_map") or {}),
            "actor": actor, "session_id": session_id,
            "fingerprint": payload.get("release_fingerprint", ""),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        _save(data)
    return v


def get_release_approval(token: str, project: str = "") -> dict:
    for row in _load()["approvals"]:
        if row.get("token") == token and (not project or
                                          row.get("project") == project):
            return dict(row)
    raise GovernanceError("release-approval-not-found")


def cancel_release_reservation(token: str, project: str,
                               session_id: str) -> dict:
    """Cancel approval and release its held budget (recoverable state)."""
    actor = panelauth.principal_for_session(session_id)
    if not actor:
        raise GovernanceError("authenticated-session-required")
    try:
        confirmations.cancel(token, project, session_id)
    except confirmations.ConfirmError:
        pass                      # already consumed/expired: still settle below
    with _LOCK, _governance_lock():
        data = _load()
        row = _find_reservation(data, token)
        if not row:
            raise GovernanceError("reservation-not-found")
        if row.get("actor") != actor or row.get("session_id") != session_id:
            raise GovernanceError("reservation-session-mismatch")
        if row.get("state") != _RESERVED:
            raise GovernanceError("reservation-not-active")
        row["state"] = _CANCELLED
        row["settled_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        _save(data)
        return dict(row)


def channel_idempotency_key(project: str, release_id: str,
                            channel: str, destination: str = "") -> str:
    blob = "|".join([project, release_id, channel, destination])
    return hashlib.sha256(blob.encode()).hexdigest()


def claim_delivery(key: str, record: dict, *, session_id: str = "") -> dict:
    """One claim per canonical, verified delivery tuple (R8).

    The caller-supplied ``key`` is NEVER trusted: the canonical key is recomputed
    from the record and bound to an existing verified release on its authorized
    channel. Two different supplied keys for one tuple cannot create two claims.
    """
    project = str((record or {}).get("project") or "")
    release_id = str((record or {}).get("release_id") or "")
    channel = str((record or {}).get("channel") or "")
    raw_destination = str((record or {}).get("destination") or "")
    if not all((project, release_id, channel)):
        raise GovernanceError("delivery-fields-required")
    from core import release_manifest as rm
    try:
        release = rm.get_release_record(project, release_id)
    except rm.ReleaseError as exc:
        raise GovernanceError("delivery-release-not-verified") from exc
    if release.get("channel") != channel or \
            release.get("decision") != "RELEASE":
        raise GovernanceError("delivery-channel-not-authorized")
    try:
        effective_rel = raw_destination or str(release["artifact_path"])
        resolved = rm._contained_path(project, effective_rel)
        base = rm.paths.project_dir(project).resolve()
        destination = resolved.relative_to(base).as_posix()
    except (rm.ReleaseError, ValueError, OSError) as exc:
        raise GovernanceError("delivery-destination-invalid") from exc
    canonical = channel_idempotency_key(project, release_id, channel,
                                        destination)
    actor = panelauth.principal_for_session(session_id) if session_id else ""
    if session_id and not actor:
        raise GovernanceError("authenticated-session-required")
    with _LOCK, _governance_lock():
        data = _load()
        if any(c.get("id") == canonical for c in data["claims"]):
            raise GovernanceError("delivery-already-claimed")
        row = dict(record)
        row.update({"id": canonical, "project": project,
                    "release_id": release_id, "channel": channel,
                    "destination": destination, "actor": actor,
                    "supplied_key_ignored": str(key or ""),
                    "at": time.strftime("%Y-%m-%dT%H:%M:%S")})
        data["claims"].append(row)
        _save(data)
    return row


def delivery_claimed(key: str) -> bool:
    return any(c.get("id") == key for c in _load()["claims"])
