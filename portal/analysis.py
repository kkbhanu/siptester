"""PCAP analysis jobs (uploaded files and generated sample)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from . import config
from .pcap import analyze_pcap
from .samples import generate_sample_pcap


def analyze_job(job, path: str, original_name: str = "") -> dict[str, Any]:
    job.emit(f"Parsing {original_name or Path(path).name} "
             f"({Path(path).stat().st_size} bytes)", "info")
    job.manager.audit("pcap-analyze", original_name or Path(path).name,
                      {"path": path}, outcome="started")
    result = analyze_pcap(path)
    result["file"] = {"name": original_name or Path(path).name, "path": path}
    if not result.get("ok"):
        job.emit(f"Analysis failed: {result.get('error')}", "error")
        return result
    sip = result.get("sip", {})
    rtp = result.get("rtp", {})
    job.emit(f"{result['meta'].get('sip_messages', 0)} SIP messages, "
             f"{sip.get('stats', {}).get('total', 0)} INVITE dialogs, "
             f"{rtp.get('total_streams', 0)} RTP streams", "success")
    job.manager.audit("pcap-analyze", original_name or Path(path).name,
                      {"sip_messages": result["meta"].get("sip_messages"),
                       "calls": sip.get("stats", {}).get("total"),
                       "rtp_streams": rtp.get("total_streams")}, outcome="ok")
    return result


def sample_job(job) -> dict[str, Any]:
    config.ensure_dirs()
    path = config.DATA_DIR / "sample-capture.pcap"
    job.emit("Generating deterministic sample capture", "info")
    meta = generate_sample_pcap(path, base_ts=time.time() - 120)
    job.emit(f"Wrote {meta['frames']} packets to {path}", "info")
    result = analyze_job(job, str(path), "sample-capture.pcap")
    result["sample"] = meta
    return result
