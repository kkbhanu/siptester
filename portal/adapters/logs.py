"""Tail and filter local log files for FreeSWITCH/Kamailio debugging."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def tail(path: str, lines: int = 200, grep: str = "", max_bytes: int = 4 * 1024 * 1024,
         allowed_paths: list[str] | None = None) -> dict[str, Any]:
    target = Path(os.path.expanduser(path or "")).resolve()
    if not target.exists() or not target.is_file():
        return {"ok": False, "error": f"file not found: {target}"}
    if allowed_paths:
        allowed = [Path(os.path.expanduser(p)).resolve() for p in allowed_paths if p]
        if allowed and not any(str(target).lower().startswith(str(base).lower())
                               for base in allowed):
            return {"ok": False, "error": "path is outside the configured log allow-list"}
    lines = max(1, min(int(lines or 200), 2000))
    size = target.stat().st_size
    start = max(0, size - max_bytes)
    try:
        with open(target, "rb") as fh:
            fh.seek(start)
            data = fh.read()
    except OSError as exc:
        return {"ok": False, "error": str(exc)}
    text = data.decode("utf-8", "replace")
    rows = text.splitlines()
    if start > 0 and rows:
        rows = rows[1:]  # drop the partial first line
    total_lines = len(rows)
    if grep:
        needle = grep.lower()
        rows = [row for row in rows if needle in row.lower()]
    selected = rows[-lines:]
    return {
        "ok": True,
        "path": str(target),
        "size": size,
        "matched_lines": len(rows),
        "returned_lines": len(selected),
        "truncated": start > 0 or len(rows) > lines,
        "lines": selected,
    }
