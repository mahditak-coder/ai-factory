"""AF Phase 09 — release cost governance and idempotent channel claims.

Reuses confirmations (one-shot, session-bound), opstatus/action_gate evidence
and the canonical release manifest. No payment, external publish or real
spend is performed here.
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
from core import action_gate, confirmations, opstatus

STORE_SCHEMA = "af-release-governance-1.0"
_CONFIG = config.PROJECT_ROOT / "config" / "release_policy.json"
_STORE = config.PROJECT_ROOT / "data" / "release_governance.json"
_LOCK = threading.RLock()
_KNOWN_CHANNELS = ("local", "downloads", "manual")


class GovernanceError(RuntimeError):
    """Fail-closed release governance error."""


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
    return {**_defaults(), **data}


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
    return {"schema": STORE_SCHEMA, "usage": [], "claims": []}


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
    """Real configured cost only; unknown channel or cost => BLOCKED."""
    cfg = _policy()["channels"]
    total, rows = 0.0, []
    for channel in channels or []:
        name = str(channel)
        info = cfg.get(name)
        if not info or info.get("cost_usd") is None:
            rows.append({"channel": name, "cost_usd": None,
                         "status": opstatus.BLOCKED,
                         "reason": "no-cost-data"})
            continue
        amount = float(info["cost_usd"])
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


def check_release_budget(project: str, estimate: dict) -> dict:
    """Enforce BOTH per-release and daily limits BEFORE execution."""
    if not estimate.get("ok"):
        raise GovernanceError("cost-data-required")
    lim = limits()
    amount = float(estimate.get("total_usd") or 0)
    records = [
        action_gate.evidence(
            opstatus.PASS if amount <= lim["per_release_usd"]
            else opstatus.BLOCKED, "per-release-limit",
            "%.4f / %.4f" % (amount, lim["per_release_usd"])),
        action_gate.evidence(
            opstatus.PASS if spent_today() + amount <= lim["daily_usd"]
            else opstatus.BLOCKED, "daily-limit",
            "%.4f / %.4f" % (spent_today() + amount, lim["daily_usd"]))]
    try:
        action_gate.require(records, "release-budget")
        return {"ok": True, "status": opstatus.PASS, "total_usd": amount}
    except action_gate.ActionDenied as exc:
        raise GovernanceError(str(exc)) from exc


def release_fingerprint(project: str, release_id: str, artifact_sha256: str,
                        channels: list, cost_usd: float, actor: str,
                        session_id: str) -> str:
    blob = json.dumps({"project": project, "release_id": release_id,
                       "artifact_sha256": artifact_sha256,
                       "channels": channels, "cost_usd": cost_usd,
                       "actor": actor, "session_id": session_id},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


def request_release_approval(project: str, release_id: str,
                             artifact_sha256: str, channels: list,
                             session_id: str, *, version: str = "",
                             decision: str = "", channel: str = "",
                             approval_id: str = "") -> dict:
    estimate = estimate_release_cost(project, channels)
    check_release_budget(project, estimate)
    actor = confirmations.principal_for_session(session_id) if hasattr(
        confirmations, "principal_for_session") else None
    if actor is None:
        import core.panelauth as panelauth
        actor = panelauth.principal_for_session(session_id)
    if not actor:
        raise GovernanceError("authenticated-session-required")
    payload = {"project": project, "release_id": release_id,
               "artifact_sha256": artifact_sha256, "channels": list(channels),
               "version": version, "decision": decision,
               "channel": channel or (channels[0] if channels else ""),
               "approval_id": approval_id,
               "cost_usd": estimate["total_usd"], "actor": actor,
               "release_fingerprint": release_fingerprint(
                   project, release_id, artifact_sha256, channels,
                   estimate["total_usd"], actor, session_id)}
    return confirmations.create(project, "release-decision", payload,
                                "اجازه انتشار؟", session_id)


def consume_release_approval(token: str, project: str, session_id: str,
                             expected_release_id: str,
                             expected_sha256: str) -> dict:
    v = confirmations.consume(token, project, session_id)
    payload = v.get("payload") or {}
    if payload.get("release_id") != expected_release_id or \
            payload.get("artifact_sha256") != expected_sha256:
        raise GovernanceError("approval-binding-mismatch")
    with _LOCK, _governance_lock():
        data = _load()
        data["usage"].append({
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "project": project,
            "release_id": expected_release_id,
            "artifact_sha256": expected_sha256,
            "cost_usd": float(payload.get("cost_usd") or 0),
            "cost_basis": "operator-configured",
            "guarantee": "no external spend performed"})
        _save(data)
    return v


def channel_idempotency_key(project: str, release_id: str,
                            channel: str, destination: str = "") -> str:
    blob = "|".join([project, release_id, channel, destination])
    return hashlib.sha256(blob.encode()).hexdigest()


def claim_delivery(key: str, record: dict) -> dict:
    """One delivery claim per (project, release, channel, destination)."""
    with _LOCK, _governance_lock():
        data = _load()
        if any(c.get("id") == key for c in data["claims"]):
            raise GovernanceError("delivery-already-claimed")
        row = dict(record)
        row["id"] = key
        row["at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        data["claims"].append(row)
        _save(data)
    return row


def delivery_claimed(key: str) -> bool:
    return any(c.get("id") == key for c in _load()["claims"])
