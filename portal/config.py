"""Configuration, persistence of settings, and target scope enforcement."""

from __future__ import annotations

import fnmatch
import ipaddress
import json
import os
import socket
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("VOIP_PORTAL_DATA", ROOT / "data" / "portal"))
SETTINGS_FILE = DATA_DIR / "settings.json"
UPLOAD_DIR = DATA_DIR / "uploads"
DB_FILE = DATA_DIR / "portal.db"

DEFAULT_SETTINGS: dict[str, Any] = {
    "portal": {
        "host": "127.0.0.1",
        "port": 8088,
        "token": "",
        "public_url": "",
    },
    "scope": {
        "allow_localhost": True,
        "hosts": [],
        "networks": [],
        "notes": "Active tests are only allowed against localhost and the hosts/CIDRs listed here.",
    },
    "safety": {
        "max_pps": 500,
        "max_concurrency": 250,
        "max_load_duration": 3600,
        "require_ack": True,
        "max_upload_mb": 256,
    },
    "adapters": {
        "freeswitch": {
            "host": "127.0.0.1",
            "port": 8021,
            "password": "",
            "custom_allow": [],
        },
        "kamailio": {
            "kamcmd": "kamcmd",
            "server": "127.0.0.1:2046",
            "custom_allow": [],
        },
        "logs": {
            "paths": [],
        },
    },
    "lab": {
        "udp_port": 5060,
        "tcp_port": 5060,
        "rtp_port": 40000,
        "realm": "voip.lab",
        "users": {"alice": "secret", "bob": "secret"},
        "auth": True,
    },
}

_lock = threading.RLock()


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load_settings() -> dict[str, Any]:
    with _lock:
        ensure_dirs()
        if not SETTINGS_FILE.exists():
            return json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            stored = {}
        return _merge(DEFAULT_SETTINGS, stored)


def save_settings(settings: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        ensure_dirs()
        merged = _merge(DEFAULT_SETTINGS, settings)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
        return merged


def public_settings(settings: dict[str, Any]) -> dict[str, Any]:
    """Settings safe to send to the browser (secrets reduced to flags)."""
    out = json.loads(json.dumps(settings))
    portal = out.get("portal", {})
    portal["token_set"] = bool(portal.pop("token", ""))
    fs = out.get("adapters", {}).get("freeswitch", {})
    fs["password_set"] = bool(fs.pop("password", ""))
    return out


# ---------------------------------------------------------------------------
# Scope guard
# ---------------------------------------------------------------------------

def _is_localhost(host: str) -> bool:
    host = (host or "").strip("[]").lower()
    if host in {"localhost", "localhost.localdomain", "ip6-localhost"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _resolve(host: str) -> list[str]:
    host = (host or "").strip("[]")
    try:
        infos = socket.getaddrinfo(host, None, socket.AF_UNSPEC, socket.SOCK_DGRAM)
    except OSError:
        return []
    ips: list[str] = []
    for info in infos:
        addr = info[4][0]
        if addr not in ips:
            ips.append(addr)
    return ips


def check_scope(host: str, settings: dict[str, Any] | None = None,
                port: int | None = None) -> tuple[bool, str]:
    """Return (allowed, reason). Scope is an allow-list; empty means localhost only."""
    settings = settings or load_settings()
    scope = settings.get("scope", {})
    host = (host or "").strip()
    if not host:
        return False, "empty target host"

    if scope.get("allow_localhost", True) and _is_localhost(host):
        return True, "localhost is allowed by policy"

    if any(fnmatch.fnmatch(host.lower(), str(pattern).lower())
           for pattern in scope.get("hosts", []) if pattern):
        return True, f"host pattern matches {host}"

    networks = []
    for cidr in scope.get("networks", []):
        try:
            networks.append(ipaddress.ip_network(str(cidr), strict=False))
        except ValueError:
            continue

    if networks:
        for ip_text in _resolve(host):
            try:
                ip = ipaddress.ip_address(ip_text)
            except ValueError:
                continue
            if any(ip in net for net in networks):
                return True, f"{host} resolves to {ip_text} inside scope"

    if _is_localhost(host) and not scope.get("allow_localhost", True):
        return False, "localhost is disabled in scope settings"

    return False, (
        f"target {host!r} is outside the configured scope. Add it to Settings → Target scope "
        "only if you are authorized to test it."
    )


def require_scope(host: str, settings: dict[str, Any] | None = None) -> None:
    ok, reason = check_scope(host, settings)
    if not ok:
        raise PermissionError(reason)


def redact(value: Any) -> Any:
    """Redact likely secrets recursively for audit logs."""
    secret_keys = {"password", "passwd", "secret", "token", "authorization",
                   "proxy-authorization", "www-authenticate", "proxy-authenticate"}
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if str(key).lower() in secret_keys:
                out[key] = "***" if item else ""
            else:
                out[key] = redact(item)
        return out
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def now() -> float:
    return time.time()
