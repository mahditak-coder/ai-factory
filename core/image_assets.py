"""REAL generated-asset storage: project-scoped, versioned, never overwritten."""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path

from core import paths

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def validate_png(data: bytes) -> dict:
    if not data or not data.startswith(PNG_MAGIC):
        raise ValueError("not-a-png")
    from PIL import Image
    import io
    with Image.open(io.BytesIO(data)) as im:
        im.verify()
    with Image.open(io.BytesIO(data)) as im:
        size = im.size
        mode = im.mode
    return {"width": size[0], "height": size[1], "mode": mode,
            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def save(project: str, rel_base: str, data: bytes, meta: dict) -> dict:
    """Save a REAL PNG with a monotonic version; never replace an existing file."""
    info = validate_png(data)
    rel = str(rel_base or "assets/generated/image.png")
    if not rel.lower().endswith(".png"):
        rel += ".png"
    base = paths.project_path(project, rel)              # path restriction
    version = 1
    candidate = base
    from core import release_manifest as rm
    with rm.destination_lock(project, rel):
        candidate.parent.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                fd = os.open(str(candidate), os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600)
                with os.fdopen(fd, "wb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
                break
            except FileExistsError:
                version += 1
                candidate = base.with_name(
                    "%s-v%d%s" % (base.stem, version, base.suffix))
        record = {"schema": "af-image-asset-1.0", "project": project,
                  "path": candidate.relative_to(paths.project_dir(project)).as_posix(),
                  "version": version, "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                  "sha256": info["sha256"], "dimensions": [info["width"], info["height"]],
                  "mode": info["mode"], "bytes": info["bytes"], **meta}
        sidecar = Path(str(candidate) + ".json")
        if not sidecar.exists():
            side_tmp = Path(str(sidecar) + "." + secrets.token_hex(6) + ".tmp")
            try:
                fd = os.open(str(side_tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                             0o600)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(record, fh, ensure_ascii=False, indent=1)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(str(side_tmp), str(sidecar))
            finally:
                if side_tmp.exists():
                    side_tmp.unlink()
    return record
