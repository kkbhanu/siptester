"""Runtime capability detection for the dashboard."""

from __future__ import annotations

import os
import platform
import shutil
import socket
import sys
from typing import Any


def which(name: str) -> str | None:
    if not name:
        return None
    found = shutil.which(name)
    if found:
        return found
    for ext in (".exe", ".cmd", ".bat"):
        found = shutil.which(name + ext)
        if found:
            return found
    return None


def probe_tcp(host: str, port: int, timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def detect(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or {}
    adapters = settings.get("adapters", {})
    fs = adapters.get("freeswitch", {})
    kam = adapters.get("kamailio", {})
    tools = {
        name: which(name) for name in (
            "fs_cli", "kamcmd", "kamctl", "tshark", "dumpcap", "sipp", "sngrep",
            "heplify", "docker", "ffmpeg", "openssl", "git",
        )
    }
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "hostname": socket.gethostname(),
        "tools": tools,
        "freeswitch": {
            "esl_reachable": probe_tcp(fs.get("host", "127.0.0.1"),
                                       int(fs.get("port", 8021))),
            "fs_cli": tools.get("fs_cli"),
        },
        "kamailio": {
            "kamcmd": tools.get("kamcmd"),
            "server": kam.get("server"),
            "kamctl": tools.get("kamctl"),
        },
        "lab": {"sip": True, "tls": False,
                "note": "Built-in lab supports SIP over UDP and TCP; use a real endpoint for TLS."},
        "capture": {"hep": True, "mirror": True},
        "pcap": {"native": True, "tshark": tools.get("tshark")},
        "container": tools.get("docker") is not None,
        "python_version": sys.version,
    }
