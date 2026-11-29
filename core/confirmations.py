"""AF-25 — one-shot, scoped confirmations for sensitive Smart Release steps.

A proposal (create a repo, choose its name/visibility, resolve a conflict…)
is stored as a short-lived, single-use token. The user confirms **in the same
conversation** by sending the token back with an explicit decision; the token
is bound to the project (and optionally the chat session) so it cannot be
reused for another project.

The token is a random handle, NOT a credential: no GitHub token or password
is ever stored here. Store is 0600, atomic, append-evicted.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import core.config as config

_STORE = config.PROJECT_ROOT / "data" / "smart_release_confirmations.json"
_TTL = 15 * 60          # 15 minutes
_MAX = 50


class ConfirmError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


def _load() -> dict:
    try:
        d = json.loads(_STORE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("items"), dict) else {"items": {}}
    except (OSError, ValueError):
        return {"items": {}}


@contextmanager
def _confirm_lock():
    """Thread + cross-process lock for the whole confirmation store."""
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


_LOCK = threading.RLock()


def _save(d: dict) -> None:
    """Caller MUST hold _confirm_lock(); unique temp + atomic replace."""
    _STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = _STORE.parent / ("%s.%d.%d.%s.tmp" % (
        _STORE.name, os.getpid(), threading.get_ident(), secrets.token_hex(6)))
    try:
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(d, fh, ensure_ascii=False, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp), str(_STORE))
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _validate(v: dict, project: str, session_id: str,
              require_session: bool = False) -> None:
    if not v:
        raise ConfirmError("پیام تأیید یافت نشد یا منقضی شد", 404)
    if (v.get("expires") or 0) < time.time():
        raise ConfirmError("زمان تأیید منقضی شد — دوباره درخواست را بدهید", 410)
    if project and v.get("project") != project:
        raise ConfirmError("این تأیید به پروژهٔ دیگری تعلق دارد", 403)
    bound = v.get("session_id") or ""
    if bound and session_id and bound != session_id:
        raise ConfirmError("این تأیید به نشست دیگری تعلق دارد", 403)
    if bound and require_session and not session_id:
        raise ConfirmError("این تأیید به نشست دیگری تعلق دارد", 403)


def create(project: str, action: str, payload: dict,
           question_fa: str, session_id: str = "", token: str = "") -> dict:
    """Register a pending decision (atomic under thread + process lock).

    An explicit ``token`` lets a caller persist a durable reservation FIRST and
    bind the canonical one-shot approval to that exact handle atomically. With
    no token the original server-generated behaviour is unchanged.
    """
    token = str(token or "") or secrets.token_urlsafe(18)
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", token):
        raise ConfirmError("invalid confirmation token", 400)
    with _LOCK, _confirm_lock():
        d = _load()
        items = d["items"]
        now = time.time()
        for k in [k for k, v in items.items() if (v.get("expires") or 0) < now]:
            items.pop(k, None)
        items[token] = {
            "project": str(project), "action": str(action),
            "payload": payload, "question_fa": str(question_fa),
            "session_id": str(session_id or ""),
            "created": now, "expires": now + _TTL}
        while len(items) > _MAX:
            items.pop(min(items, key=lambda k: items[k].get("created") or 0))
        _save(d)
    return {"confirm_token": token, "question": question_fa,
            "expires_in_s": _TTL, "project": project, "action": action}


def peek(token: str, project: str = "", session_id: str = "") -> dict:
    """Read a still-valid proposal without consuming it."""
    with _LOCK, _confirm_lock():
        v = _load()["items"].get(str(token or ""))
        _validate(v, project, session_id)
        return dict(v)


def _consume_unlocked(token: str, project: str, session_id: str) -> dict:
    d = _load()
    v = d["items"].get(str(token or ""))
    _validate(v, project, session_id, require_session=True)
    d["items"].pop(str(token), None)   # atomic one-shot removal
    _save(d)
    return dict(v)


def consume(token: str, project: str = "", session_id: str = "") -> dict:
    """Validate AND remove a proposal in ONE locked critical section."""
    with _LOCK, _confirm_lock():
        return _consume_unlocked(token, project, session_id)


def cancel(token: str, project: str = "", session_id: str = "") -> dict:
    with _LOCK, _confirm_lock():
        return _consume_unlocked(token, project, session_id)
