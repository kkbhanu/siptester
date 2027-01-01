"""High-availability probes, failover scenarios, mock targets and keepalived config."""

from __future__ import annotations

import select
import socket
import struct
import threading
import time
import urllib.request
from collections import Counter
from typing import Any

from . import config
from .sip.client import SipClient
from .sip import message as sip


# ---------------------------------------------------------------------------
# Probes
# ---------------------------------------------------------------------------

def probe(target: dict[str, Any]) -> dict[str, Any]:
    protocol = (target.get("protocol") or "sip").lower()
    host = target.get("host") or "127.0.0.1"
    port = int(target.get("port") or (5061 if target.get("transport") == "tls" else 5060))
    timeout = max(0.2, float(target.get("timeout_ms") or 2000) / 1000.0)
    started = time.monotonic()
    try:
        if protocol == "sip":
            client = SipClient(
                host, port,
                transport=target.get("transport") or "udp",
                tls_verify=bool(target.get("tls_verify")),
                timeout=timeout,
                from_uri="sip:health@voip.portal",
                to_uri=target.get("uri") or f"sip:health@{host}",
                username="health", password="", domain=host, record=False,
            )
            try:
                result = client.options()
            finally:
                client.close()
            status = result.get("final_status")
            expected = [int(x) for x in (target.get("expect") or [200, 401, 403, 404])]
            ok = status in expected
            latency = round((time.monotonic() - started) * 1000, 1)
            return {"ok": ok, "latency_ms": latency, "status": status,
                    "detail": f"SIP OPTIONS {status}" if status else "SIP OPTIONS timeout"}
        if protocol == "tcp":
            with socket.create_connection((host, port), timeout=timeout):
                pass
            latency = round((time.monotonic() - started) * 1000, 1)
            return {"ok": True, "latency_ms": latency, "status": None,
                    "detail": f"TCP connect {host}:{port}"}
        if protocol == "http":
            url = target.get("url") or f"http://{host}:{port}{target.get('path') or '/health'}"
            try:
                with urllib.request.urlopen(url, timeout=timeout) as response:
                    code = response.status
                    body = response.read(2000).decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                code = exc.code
                body = ""
            expected = [int(x) for x in (target.get("expect") or [200])]
            latency = round((time.monotonic() - started) * 1000, 1)
            return {"ok": code in expected, "latency_ms": latency, "status": code,
                    "detail": f"HTTP {code} {url}" + (f" — {body[:200]}" if body else "")}
        return {"ok": False, "latency_ms": 0, "status": None,
                "detail": f"unknown probe protocol {protocol!r}"}
    except Exception as exc:  # noqa: BLE001
        latency = round((time.monotonic() - started) * 1000, 1)
        return {"ok": False, "latency_ms": latency, "status": None,
                "detail": f"{type(exc).__name__}: {exc}"}


def _p95(values: list[float]) -> float | None:
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, int(round(0.95 * (len(values) - 1))))]


# ---------------------------------------------------------------------------
# Monitor / scenario
# ---------------------------------------------------------------------------

def _monitor(job, spec: dict[str, Any], settings: dict[str, Any],
             mocks: "MockHaSet | None" = None,
             scenario_steps: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    targets = spec.get("targets") or []
    if not targets:
        raise ValueError("at least one HA target is required")
    for target in targets:
        config.require_scope(target.get("host") or "127.0.0.1", settings)
    interval = max(0.25, float(spec.get("interval_ms") or 1000) / 1000.0)
    threshold = max(1, int(spec.get("threshold") or 3))
    steps = scenario_steps or []
    scenario_mode = bool(scenario_steps is not None)
    duration = float(spec.get("duration") or 0)
    if steps:
        duration = max(duration, sum(float(step.get("seconds") or 0) for step in steps) + 2)
    if duration <= 0:
        duration = 30
    duration = min(duration, 3600)

    state: dict[str, dict[str, Any]] = {}
    for target in targets:
        state[target["id"]] = {
            "current": "unknown", "consecutive_fail": 0, "consecutive_ok": 0,
            "since": 0.0, "first_failure": None, "transitions": [],
            "probes": 0, "ok": 0, "failed": 0, "latencies": [],
            "last_detail": "", "down_total": 0.0, "last_down_at": None,
        }
    timeline: list[dict[str, Any]] = []
    scenario_events: list[dict[str, Any]] = []
    expected_state: dict[str, str] = {t["id"]: "up" for t in targets}
    started = time.monotonic()
    deadline = started + duration
    step_index = 0
    cumulative = 0.0
    step_times: list[float] = []
    for step in steps:
        cumulative += float(step.get("seconds") or 0)
        step_times.append(cumulative)

    job.emit(f"HA monitor started: {len(targets)} target(s), interval {interval:g}s, "
             f"threshold {threshold}, duration {duration:g}s", "info")
    job.manager.audit("ha-monitor", ",".join(t.get("name") or t["id"] for t in targets),
                      {"interval": interval, "threshold": threshold, "duration": duration,
                       "scenario": scenario_mode}, outcome="started")

    while time.monotonic() < deadline:
        job.check_cancel()
        elapsed = time.monotonic() - started
        # Apply scenario steps on schedule.
        while step_index < len(steps) and elapsed >= step_times[step_index]:
            step = steps[step_index]
            action = step.get("action") or "wait"
            if action == "set":
                target_id = step.get("id")
                up = bool(step.get("up", True))
                if mocks and target_id in mocks.targets:
                    mocks.set_up(target_id, up)
                    expected_state[target_id] = "up" if up else "down"
                    event = {"t": round(elapsed, 2), "action": "set", "id": target_id,
                             "up": up, "description": f"mock {target_id} set {'UP' if up else 'DOWN'}"}
                else:
                    event = {"t": round(elapsed, 2), "action": "set", "id": target_id,
                             "up": up, "description": f"cannot control non-mock target {target_id}"}
                scenario_events.append(event)
                job.emit(event["description"], "warn" if not up else "info")
            else:
                event = {"t": round(elapsed, 2), "action": "wait",
                         "description": f"wait {step.get('seconds')}s"}
                scenario_events.append(event)
            step_index += 1
        cycle: dict[str, Any] = {"t": round(elapsed, 2), "targets": {}}
        for target in targets:
            result = probe(target)
            st = state[target["id"]]
            st["probes"] += 1
            st["latencies"].append(result["latency_ms"])
            st["last_detail"] = result["detail"]
            if result["ok"]:
                st["ok"] += 1
                st["consecutive_ok"] += 1
                st["consecutive_fail"] = 0
                if st["current"] in {"unknown", "down"}:
                    previous = st["current"]
                    st["current"] = "up"
                    st["since"] = elapsed
                    if previous == "down" and st["last_down_at"] is not None:
                        st["down_total"] += time.monotonic() - st["last_down_at"]
                        st["last_down_at"] = None
                    transition = {
                        "t": round(elapsed, 2), "from": previous, "to": "up",
                        "detail": result["detail"],
                        "recovery_ms": round((time.monotonic() - st["first_failure"]) * 1000, 1)
                        if st["first_failure"] else None,
                    }
                    st["transitions"].append(transition)
                    if previous == "down":
                        job.emit(f"{target.get('name') or target['id']} recovered after "
                                 f"{transition['recovery_ms']}ms", "success")
                    st["first_failure"] = None
            else:
                st["failed"] += 1
                st["consecutive_fail"] += 1
                st["consecutive_ok"] = 0
                if st["current"] == "up" and not st["first_failure"]:
                    st["first_failure"] = time.monotonic()
                if st["current"] in {"up", "unknown"} and st["consecutive_fail"] >= threshold:
                    previous = st["current"]
                    st["current"] = "down"
                    st["since"] = elapsed
                    st["last_down_at"] = time.monotonic()
                    detection = round((time.monotonic() - st["first_failure"]) * 1000, 1) \
                        if st["first_failure"] else None
                    transition = {"t": round(elapsed, 2), "from": previous, "to": "down",
                                  "detail": result["detail"], "detection_ms": detection}
                    st["transitions"].append(transition)
                    job.emit(f"{target.get('name') or target['id']} DOWN after "
                             f"{st['consecutive_fail']} failures — {result['detail']}",
                             "error")
            cycle["targets"][target["id"]] = {
                "state": st["current"], "latency_ms": result["latency_ms"],
                "detail": result["detail"],
            }
        timeline.append(cycle)
        if len(timeline) > 600:
            timeline = timeline[-500:]
        job.emit("health", "metric", {"targets": cycle["targets"],
                                      "elapsed": cycle["t"]})
        job.set_progress(min(99.0, elapsed / duration * 100),
                         f"HA monitor {elapsed:.0f}/{duration:.0f}s")
        sleep_for = interval - ((time.monotonic() - started) % interval)
        # Check cancellation frequently during long intervals.
        woke = time.monotonic() + max(0.02, sleep_for)
        while time.monotonic() < woke:
            if job.cancelled:
                break
            time.sleep(min(0.2, woke - time.monotonic()))

    results = []
    for target in targets:
        st = state[target["id"]]
        if st["current"] == "down" and st["last_down_at"] is not None:
            st["down_total"] += time.monotonic() - st["last_down_at"]
        availability = round(st["ok"] / st["probes"] * 100, 2) if st["probes"] else None
        results.append({
            "id": target["id"],
            "name": target.get("name") or target["id"],
            "protocol": target.get("protocol") or "sip",
            "endpoint": f"{target.get('host')}:{target.get('port')}",
            "current": st["current"],
            "probes": st["probes"],
            "ok": st["ok"],
            "failed": st["failed"],
            "availability_pct": availability,
            "avg_ms": round(sum(st["latencies"]) / len(st["latencies"]), 1)
            if st["latencies"] else None,
            "p95_ms": _p95(st["latencies"]),
            "max_ms": max(st["latencies"]) if st["latencies"] else None,
            "outage_sec": round(st["down_total"], 2),
            "detection_ms": next((t.get("detection_ms") for t in st["transitions"]
                                  if t["to"] == "down" and t.get("detection_ms")), None),
            "recovery_ms": next((t.get("recovery_ms") for t in reversed(st["transitions"])
                                 if t["to"] == "up" and t.get("recovery_ms")), None),
            "transitions": st["transitions"],
            "last_detail": st["last_detail"],
        })
    observed = {item["id"]: item["current"] for item in results}
    mismatches = [target_id for target_id, want in expected_state.items()
                  if scenario_mode and observed.get(target_id) != want]
    result = {
        "kind": "ha-monitor",
        "started": time.time() - (time.monotonic() - started),
        "duration_sec": round(time.monotonic() - started, 2),
        "interval_ms": round(interval * 1000),
        "threshold": threshold,
        "targets": results,
        "timeline": timeline,
        "scenario_events": scenario_events,
        "scenario_mode": scenario_mode,
        "expected_state": expected_state if scenario_mode else None,
        "mismatches": mismatches,
        "healthy": all(item["current"] == "up" for item in results),
    }
    job.manager.audit("ha-monitor", ",".join(t.get("name") or t["id"] for t in targets),
                      {"duration": result["duration_sec"], "healthy": result["healthy"],
                       "mismatches": mismatches}, outcome="ok")
    job.emit(f"HA monitor finished: " +
             ", ".join(f"{item['name']}={item['current']} "
                       f"({item['availability_pct']}%)" for item in results),
             "success" if result["healthy"] else "warn")
    return result


def run_monitor_job(job, spec: dict[str, Any], settings: dict[str, Any] | None = None,
                    mocks: "MockHaSet | None" = None) -> dict[str, Any]:
    return _monitor(job, spec, settings or config.load_settings(), mocks=mocks)


def run_scenario_job(job, spec: dict[str, Any], settings: dict[str, Any] | None = None,
                     mocks: "MockHaSet | None" = None) -> dict[str, Any]:
    steps = spec.get("steps") or [
        {"action": "wait", "seconds": 3},
        {"action": "set", "id": "mock-primary", "up": False},
        {"action": "wait", "seconds": 5},
        {"action": "set", "id": "mock-primary", "up": True},
        {"action": "wait", "seconds": 4},
    ]
    if mocks is None:
        raise RuntimeError("HA mock targets are not running; start the mock pair first")
    for step in steps:
        if step.get("action") == "set" and step.get("id") not in mocks.targets:
            raise ValueError(f"scenario can only control mock targets, unknown id "
                             f"{step.get('id')!r}")
    return _monitor(job, spec, settings or config.load_settings(), mocks=mocks,
                    scenario_steps=steps)


# ---------------------------------------------------------------------------
# Mock primary/standby SIP responders
# ---------------------------------------------------------------------------

class MockHaSet:
    def __init__(self, base_port: int = 5090) -> None:
        self.base_port = int(base_port)
        self.targets: dict[str, dict[str, Any]] = {
            "mock-primary": {"id": "mock-primary", "name": "Mock primary", "port": self.base_port,
                             "up": True, "requests": 0},
            "mock-standby": {"id": "mock-standby", "name": "Mock standby",
                             "port": self.base_port + 1, "up": True, "requests": 0},
        }
        self._sockets: dict[str, socket.socket] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self.running = False

    def start(self) -> None:
        if self.running:
            return
        for target in self.targets.values():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", target["port"]))
            sock.setblocking(False)
            self._sockets[target["id"]] = sock
        self._stop.clear()
        self.running = True
        self._thread = threading.Thread(target=self._loop, name="ha-mock", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        for sock in self._sockets.values():
            try:
                sock.close()
            except OSError:
                pass
        self._sockets.clear()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None
        self.running = False

    def set_up(self, target_id: str, up: bool) -> None:
        with self._lock:
            if target_id in self.targets:
                self.targets[target_id]["up"] = bool(up)

    def _loop(self) -> None:
        while not self._stop.is_set():
            sockets = [s for s in self._sockets.values()]
            if not sockets:
                break
            try:
                readable, _, _ = select.select(sockets, [], [], 0.3)
            except (OSError, ValueError):
                break
            for sock in readable:
                try:
                    data, addr = sock.recvfrom(65535)
                except OSError:
                    continue
                target = next((t for t in self.targets.values()
                               if self._sockets.get(t["id"]) is sock), None)
                if not target:
                    continue
                with self._lock:
                    target["requests"] += 1
                    up = target["up"]
                if not up:
                    continue
                try:
                    msg = sip.SipMessage.parse(data)
                    response = sip.build_response(
                        msg, 200, "OK",
                        contact=f"<sip:mock@{addr[0]}:{target['port']}>",
                        extra_headers={"X-Mock": target["id"]})
                    sock.sendto(response.to_bytes(), addr)
                except Exception:
                    pass

    def state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "running": self.running,
                "base_port": self.base_port,
                "targets": [
                    {"id": t["id"], "name": t["name"], "port": t["port"],
                     "up": t["up"], "requests": t["requests"],
                     "host": "127.0.0.1", "protocol": "sip",
                     "endpoint": f"127.0.0.1:{t['port']}"}
                    for t in self.targets.values()
                ],
            }


# ---------------------------------------------------------------------------
# keepalived config generator
# ---------------------------------------------------------------------------

def keepalived_config(spec: dict[str, Any]) -> dict[str, Any]:
    vip = spec.get("vip") or "10.0.0.100"
    interface = spec.get("interface") or "eth0"
    state = (spec.get("state") or "MASTER").upper()
    priority = int(spec.get("priority") or 150)
    router_id = int(spec.get("router_id") or 51)
    peer = spec.get("peer") or ""
    auth_pass = spec.get("auth_pass") or "changeme"
    port = int(spec.get("check_port") or 5060)
    script_path = spec.get("check_script_path") or "/usr/local/bin/check_sip.sh"
    config = f"""# keepalived.conf — SIP VIP example generated by VoIP Operations Portal
global_defs {{
    router_id VOIP_{router_id}
    enable_script_security
    script_user root
}}

vrrp_script chk_sip {{
    script "{script_path}"
    interval 1
    timeout 2
    fall 3
    rise 2
    weight -30
}}

vrrp_instance VI_SIP {{
    state {state}
    interface {interface}
    virtual_router_id {router_id}
    priority {priority}
    advert_int 1
    authentication {{
        auth_type PASS
        auth_pass {auth_pass}
    }}
""" + (f"""    unicast_peer {{
        {peer}
    }}
""" if peer else "") + f"""    virtual_ipaddress {{
        {vip}/24 dev {interface}
    }}
    track_script {{
        chk_sip
    }}
    notify_master "/usr/local/bin/notify.sh MASTER"
    notify_backup "/usr/local/bin/notify.sh BACKUP"
    notify_fault  "/usr/local/bin/notify.sh FAULT"
}}
"""
    check_script = f"""#!/usr/bin/env bash
# Check SIP health on the local node. Exit 0 when healthy.
set -u
PORT={port}
if command -v sipsak >/dev/null 2>&1; then
    sipsak -s sip:127.0.0.1:$PORT -H 127.0.0.1 -t 1 >/dev/null 2>&1 && exit 0
    exit 1
fi
if command -v kamcmd >/dev/null 2>&1; then
    kamcmd core.uptime >/dev/null 2>&1 && exit 0
    exit 1
fi
# Fallback: UDP probe via python3 (works on most Linux nodes).
python3 - "$PORT" <<'PY'
import socket, sys, time
port = int(sys.argv[1])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(2)
msg = ("OPTIONS sip:127.0.0.1 SIP/2.0\\r\\n"
       "Via: SIP/2.0/UDP 127.0.0.1:5070;branch=z9hG4bK-keepalive\\r\\n"
       "Max-Forwards: 70\\r\\nFrom: <sip:keepalived@127.0.0.1>;tag=ka\\r\\n"
       "To: <sip:127.0.0.1>\\r\\nCall-ID: keepalive@127.0.0.1\\r\\n"
       "CSeq: 1 OPTIONS\\r\\nContent-Length: 0\\r\\n\\r\\n")
s.sendto(msg.encode(), ("127.0.0.1", port))
try:
    data, _ = s.recvfrom(4096)
    sys.exit(0 if b"SIP/2.0" in data[:16] else 1)
except Exception:
    sys.exit(1)
PY
"""
    notify_script = """#!/usr/bin/env bash
# notify.sh — log state transitions and optionally move the VIP/flush conntrack.
set -u
STATE="${1:-UNKNOWN}"
logger -t keepalived-sip "state=$STATE"
# Optional: conntrack -F >/dev/null 2>&1
# Optional: systemctl reload kamailio
exit 0
"""
    return {
        "ok": True,
        "vip": vip,
        "config": config,
        "check_script": check_script,
        "notify_script": notify_script,
        "notes": [
            "Set state MASTER on one node and BACKUP on the other; never both MASTER.",
            "Use unicast_peer on cloud networks that block VRRP multicast.",
            "validate with: keepalived -t -f /etc/keepalived/keepalived.conf",
            "Keep auth_pass identical on both nodes; prefer a secret manager in production.",
        ],
    }
