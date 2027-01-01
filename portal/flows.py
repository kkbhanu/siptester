"""High-level flow job wrapper: scope check, audit, live transcript events."""

from __future__ import annotations

from typing import Any

from . import config
from .sip.client import run_flow


def flow_target(spec: dict[str, Any]) -> tuple[str, int, str]:
    target = spec.get("target") or {}
    host = target.get("host") or spec.get("host") or "127.0.0.1"
    port = int(target.get("port") or spec.get("port") or 5060)
    transport = (target.get("transport") or spec.get("transport") or "udp").lower()
    return host, port, transport


def describe_event(item: dict[str, Any]) -> str:
    direction = item.get("dir")
    msg = item.get("message") or {}
    if msg:
        if msg.get("kind") == "request":
            label = f"{msg.get('method')} {msg.get('start_line', '')}"
            return f"TX {label}" if direction == "tx" else f"RX {label}"
        return (f"{'TX' if direction == 'tx' else 'RX'} {msg.get('status')} "
                f"{msg.get('reason')}")
    if item.get("raw"):
        return f"TX raw ({len(item['raw'])} bytes)"
    return item.get("note") or direction or "event"


def run_flow_job(job, spec: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or config.load_settings()
    host, port, transport = flow_target(spec)
    config.require_scope(host, settings)
    flow = (spec.get("flow") or "options").lower()
    job.audit_target = f"{host}:{port}/{transport}"  # type: ignore[attr-defined]
    job.manager.audit("sip-flow", f"{host}:{port}/{transport}",
                      {"flow": flow, "from": spec.get("from"), "to": spec.get("to")},
                      outcome="started")
    job.emit(f"Target {host}:{port}/{transport} — flow {flow}", "info")

    def on_event(item: dict[str, Any]) -> None:
        msg = item.get("message") or {}
        if msg.get("kind") == "request":
            text = f"{'→' if item['dir'] == 'tx' else '←'} {msg.get('method')} " \
                   f"{msg.get('start_line', '')}"
        elif msg.get("kind") == "response":
            text = f"{'→' if item['dir'] == 'tx' else '←'} {msg.get('status')} {msg.get('reason')}"
        else:
            text = item.get("note") or "event"
        level = "info"
        if msg.get("kind") == "response":
            status = msg.get("status") or 0
            if status >= 400:
                level = "error"
            elif status >= 300:
                level = "warn"
        if item.get("dir") == "tx":
            level = "debug" if level == "info" else level
        job.emit(text, level, {"event": item, "call_id": msg.get("call_id")})

    result = run_flow(spec, on_event=on_event)
    result["target_host"] = host
    result["target_port"] = port
    result["transport"] = transport
    result["params"] = {k: v for k, v in spec.items() if k != "auth"}
    if result.get("ok"):
        job.emit(f"Flow {flow} succeeded ({result.get('final_status')})", "success")
    else:
        job.emit(f"Flow {flow} did not complete successfully: "
                 f"{result.get('final_status')} {result.get('final_reason')}", "error")
    job.manager.audit("sip-flow", f"{host}:{port}/{transport}",
                      {"flow": flow, "final_status": result.get("final_status"),
                       "ok": result.get("ok")},
                      outcome="ok" if result.get("ok") else "failed")
    return result
