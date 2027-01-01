"""Kamailio `kamcmd` adapter: argument-array execution and command allow-list."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import time
from typing import Any

ALLOWED_ROOTS = {
    "core", "sl", "tm", "dispatcher", "ul", "usrloc", "registrar", "htable",
    "sipstats", "pkg", "cfg", "stats", "system", "version", "uptime", "ps",
    "dialog", "nathelper", "rtpengine", "tcp", "sctp", "xhttp", "jsonrpc",
    "permissions", "drouting", "domain", "presence", "pua", "ims_usrloc_pcscf",
    "mtree", "lcr", "carrierroute", "rr", "path", "outbound", "auth", "aka",
    "secfilter", "sanity", "keepalive", "ndb_redis", "sqlops", "sipcapture",
}


def _binary(settings: dict[str, Any]) -> str | None:
    path = settings.get("kamcmd") or "kamcmd"
    found = shutil.which(path)
    if found:
        return found
    return path if os.path.exists(path) else None


def _validate(command: str, custom_allow: list[str] | None = None) -> tuple[bool, str, list[str]]:
    try:
        args = shlex.split(command or "")
    except ValueError as exc:
        return False, f"invalid command syntax: {exc}", []
    if not args:
        return False, "empty command", []
    if args[0] in {"-s", "--server"}:
        return False, "do not pass -s; configure the server in the form", []
    root = args[0].split(".", 1)[0].lower()
    low = (command or "").lower()
    for prefix in custom_allow or []:
        if prefix and low.startswith(prefix.lower()):
            return True, "custom allow-list", args
    if root not in ALLOWED_ROOTS:
        return False, (f"command root {root!r} is not allow-listed. Allowed roots: "
                       ", ".join(sorted(ALLOWED_ROOTS))), []
    return True, "allow-listed", args


def test(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or {}
    binary = _binary(settings)
    if not binary:
        return {"ok": False, "error": "kamcmd not found on PATH (set the path in the form)"}
    base = [binary]
    if settings.get("server"):
        base += ["-s", str(settings["server"])]
    started = time.time()
    try:
        proc = subprocess.run(base + ["version"], capture_output=True, text=True,
                              timeout=6, errors="replace")
        if proc.returncode != 0:
            return {"ok": False, "error": (proc.stderr or proc.stdout or "kamcmd failed").strip()[:2000],
                    "binary": binary}
        version = proc.stdout.strip()
        uptime = ""
        try:
            up = subprocess.run(base + ["core.uptime"], capture_output=True, text=True,
                                timeout=6, errors="replace")
            uptime = (up.stdout or up.stderr).strip()
        except Exception:
            pass
        return {"ok": True, "version": version, "uptime": uptime, "binary": binary,
                "server": settings.get("server"),
                "duration_ms": round((time.time() - started) * 1000, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "binary": binary}


def execute(settings: dict[str, Any], command: str) -> dict[str, Any]:
    binary = _binary(settings)
    if not binary:
        return {"ok": False, "error": "kamcmd not found on PATH", "command": command}
    allowed, reason, args = _validate(command, settings.get("custom_allow") or [])
    if not allowed:
        return {"ok": False, "blocked": True, "error": reason, "command": command}
    base = [binary]
    if settings.get("server"):
        base += ["-s", str(settings["server"])]
    started = time.time()
    try:
        proc = subprocess.run(base + args, capture_output=True, text=True, timeout=8,
                              errors="replace")
        output = (proc.stdout or "") + (("\n" + proc.stderr) if proc.stderr else "")
        parsed = None
        stripped = (proc.stdout or "").strip()
        if stripped[:1] in {"{", "["}:
            try:
                parsed = json.loads(stripped)
            except Exception:
                parsed = None
        return {
            "ok": proc.returncode == 0,
            "command": command,
            "returncode": proc.returncode,
            "output": output[:20000],
            "json": parsed,
            "duration_ms": round((time.time() - started) * 1000, 1),
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "kamcmd timed out after 8s", "command": command}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "command": command}
