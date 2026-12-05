"""Deterministic file IO helpers."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_bytes_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_text_atomic(path: Path, text: str) -> None:
    write_bytes_atomic(path, text.encode("utf-8"))


def write_json_atomic(path: Path, obj: Any) -> None:
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False)
    write_text_atomic(path, text + "\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def latest_raw_xml(raw_dir: Path) -> Path | None:
    """Return the newest response.xml under a law's raw directory."""
    if not raw_dir.exists():
        return None
    candidates = sorted(
        (p for p in raw_dir.glob("*/response.xml") if p.is_file()),
        key=lambda p: p.parent.name,
    )
    return candidates[-1] if candidates else None


def latest_raw_json(raw_dir: Path) -> Path | None:
    """Return the newest response.json under a raw snapshot directory."""
    if not raw_dir.exists():
        return None
    candidates = sorted(
        (p for p in raw_dir.glob("*/response.json") if p.is_file()),
        key=lambda p: p.parent.name,
    )
    return candidates[-1] if candidates else None


def latest_raw_dir(raw_dir: Path) -> Path | None:
    xml = latest_raw_xml(raw_dir)
    if xml is not None:
        return xml.parent
    js = latest_raw_json(raw_dir)
    return js.parent if js else None
