"""End-to-end smoke test for the VoIP Operations Portal (stdlib only).

Runs the portal in-process on a free HTTP port with its SIP lab on high ports,
then exercises flows, load, security, PCAP, capture, HA, adapters and settings
through the real HTTP API.

    python scripts/portal_smoke.py
    python scripts/portal_smoke.py -v
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DATA_DIR = tempfile.mkdtemp(prefix="voip-portal-smoke-")
os.environ["VOIP_PORTAL_DATA"] = DATA_DIR

from portal import config  # noqa: E402
from portal.capture import CaptureManager  # noqa: E402
from portal.server import Portal, create_server  # noqa: E402
from portal.sip import message as sip  # noqa: E402
from portal.sip.lab import SipLabServer  # noqa: E402

PASS = "\033[92mPASS\033[0m"
FAIL = "\033[91mFAIL\033[0m"
INFO = "\033[94mINFO\033[0m"

RESULTS: list[tuple[str, bool, str]] = []
VERBOSE = False


def log(message: str) -> None:
    print(message, flush=True)


def info(message: str) -> None:
    log(f"{INFO} {message}")


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    log(f"{PASS if ok else FAIL} {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(base: str, method: str, path: str, body=None, raw: bytes | None = None,
            timeout: float = 30.0):
    url = base + path
    headers = {}
    data = None
    if raw is not None:
        data = raw
        headers["Content-Type"] = "application/octet-stream"
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = response.read()
            return response.status, json.loads(payload or b"{}")
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        try:
            parsed = json.loads(payload or b"{}")
        except Exception:
            parsed = {"raw": payload.decode("utf-8", "replace")}
        return exc.code, parsed


def get(base: str, path: str, timeout: float = 30.0):
    return request(base, "GET", path, timeout=timeout)


def post(base: str, path: str, body=None, timeout: float = 30.0):
    return request(base, "POST", path, body=body if body is not None else {}, timeout=timeout)


def wait_job(base: str, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.time() + timeout
    since = 0
    last = {}
    while time.time() < deadline:
        status, data = get(base, f"/api/jobs/{job_id}?since={since}")
        if status != 200:
            raise RuntimeError(f"job poll failed: {status} {data}")
        last = data
        since = data.get("seq", since)
        if data.get("status") in {"succeeded", "failed", "cancelled"}:
            return data
        if VERBOSE:
            for event in data.get("events", []):
                log(f"    [{event.get('level')}] {event.get('message')}")
        time.sleep(0.2)
    raise TimeoutError(f"job {job_id} did not finish: {last.get('message')}")


def run_job(base: str, path: str, body=None, timeout: float = 60.0) -> dict:
    status, data = post(base, path, body)
    if status != 200 or "job_id" not in data:
        raise RuntimeError(f"{path} rejected: {status} {data}")
    return wait_job(base, data["job_id"], timeout=timeout)


def http_ready(base: str, timeout: float = 10.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, _ = get(base, "/api/health", timeout=2)
            if status == 200:
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def main() -> int:
    global VERBOSE
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()
    VERBOSE = args.verbose

    log("=" * 78)
    log("VoIP Operations Portal — end-to-end smoke test")
    log(f"data dir: {DATA_DIR}")
    log("=" * 78)

    http_port = free_port()
    lab_port = free_port()
    rtp_port = free_port()
    mock_port = free_port()
    capture_port = free_port()
    base = f"http://127.0.0.1:{http_port}"

    portal = Portal(host="127.0.0.1", port=http_port, token="")
    portal.lab = SipLabServer(udp_port=lab_port, tcp_port=lab_port, rtp_port=rtp_port,
                              realm="voip.lab", users={"alice": "secret", "bob": "secret"},
                              auth=True, advertised_host="127.0.0.1")
    portal.mocks.base_port = mock_port
    for target in portal.mocks.targets.values():
        target["port"] = mock_port + (0 if target["id"] == "mock-primary" else 1)
    portal.capture = CaptureManager()
    server = create_server(portal)
    server_thread = threading.Thread(target=server.serve_forever, name="smoke-http", daemon=True)
    server_thread.start()

    try:
        check("HTTP server is healthy", http_ready(base))
        status, state = get(base, "/api/state")
        check("GET /api/state", status == 200 and state.get("version"),
              f"version={state.get('version')}")
        check("Capabilities detected", bool(state.get("capabilities", {}).get("python")))

        # -- SIP lab -------------------------------------------------------
        status, lab = post(base, "/api/lab/start", {"udp_port": lab_port,
                                                    "tcp_port": lab_port,
                                                    "rtp_port": rtp_port,
                                                    "realm": "voip.lab",
                                                    "auth": True,
                                                    "users": "alice:secret,bob:secret"})
        check("Start built-in SIP lab", status == 200 and lab.get("lab", {}).get("running"),
              f"udp/tcp {lab_port}")

        target = {"host": "127.0.0.1", "port": lab_port, "transport": "udp"}
        auth = {"username": "alice", "password": "secret", "domain": "voip.lab"}
        common = {"target": target, "auth": auth, "from": "sip:alice@voip.lab",
                  "to": "sip:ivr@voip.lab", "rtp": True}

        flows = [
            ("options", {"flow": "options"}),
            ("register", {"flow": "register", "expires": 120}),
            ("invite", {"flow": "invite", "duration": 0.6}),
            ("cancel", {"flow": "cancel", "wait_provisional": 1.5}),
            ("subscribe", {"flow": "subscribe", "event": "presence", "expires": 120}),
            ("publish", {"flow": "publish", "event": "presence", "expires": 120}),
            ("message", {"flow": "message", "body": "smoke test message"}),
            ("refer", {"flow": "refer", "refer_to": "sip:bob@voip.lab"}),
            ("info", {"flow": "info"}),
            ("update", {"flow": "update"}),
        ]
        for name, extra in flows:
            spec = dict(common)
            spec.update(extra)
            try:
                job = run_job(base, "/api/flows", spec, timeout=45)
                result = job.get("result") or {}
                check(f"SIP flow: {name}", job["status"] == "succeeded" and result.get("ok"),
                      f"final={result.get('final_status')} {result.get('final_reason') or ''}"
                      + ("" if job["status"] == "succeeded" else f" · {job.get('error')}"))
                if VERBOSE:
                    summary = result.get("summary") or {}
                    if summary.get("rtp"):
                        log(f"      RTP: {summary['rtp']}")
                    if summary.get("notify_received") is not None:
                        log(f"      NOTIFY received: {summary.get('notify_received')}")
            except Exception as exc:  # noqa: BLE001
                check(f"SIP flow: {name}", False, f"{type(exc).__name__}: {exc}")

        # -- Load test -----------------------------------------------------
        load_spec = {
            "scenario": "options",
            "target": target,
            "rate": 5,
            "duration": 3,
            "concurrency": 4,
            "auth": auth,
        }
        try:
            job = run_job(base, "/api/loadtest", load_spec, timeout=45)
            result = job.get("result") or {}
            metrics = result.get("metrics") or {}
            check("Load test: OPTIONS 5 cps / 3 s",
                  job["status"] == "succeeded" and metrics.get("completed", 0) > 0
                  and metrics.get("failed", 0) == 0,
                  f"completed={metrics.get('completed')} failed={metrics.get('failed')} "
                  f"cps={metrics.get('cps_achieved')} p95={metrics.get('latency_ms', {}).get('p95')}ms "
                  f"codes={metrics.get('response_codes')}")
        except Exception as exc:  # noqa: BLE001
            check("Load test: OPTIONS 5 cps / 3 s", False, f"{type(exc).__name__}: {exc}")

        load_invite = {
            "scenario": "invite",
            "target": target,
            "rate": 2,
            "duration": 3,
            "concurrency": 2,
            "call_duration": 0.3,
            "rtp": True,
            "auth": auth,
        }
        try:
            job = run_job(base, "/api/loadtest", load_invite, timeout=60)
            result = job.get("result") or {}
            metrics = result.get("metrics") or {}
            check("Load test: INVITE with RTP",
                  job["status"] == "succeeded" and metrics.get("succeeded", 0) > 0,
                  f"completed={metrics.get('completed')} failed={metrics.get('failed')} "
                  f"codes={metrics.get('response_codes')}")
        except Exception as exc:  # noqa: BLE001
            check("Load test: INVITE with RTP", False, f"{type(exc).__name__}: {exc}")

        # -- Security ------------------------------------------------------
        try:
            job = run_job(base, "/api/security/scan", {
                "target": target,
                "auth": auth,
                "checks": ["auth", "methods", "ports"],
            }, timeout=60)
            result = job.get("result") or {}
            findings = result.get("findings") or []
            check("Security scan runs and returns findings",
                  job["status"] == "succeeded" and bool(findings),
                  f"risk={result.get('risk')} counts={result.get('counts')}")
            challenged = any(f.get("check") == "auth" and "challenge" in (f.get("title") or "").lower()
                             for f in findings)
            check("Lab challenges unauthenticated REGISTER/INVITE/SUBSCRIBE", challenged)
        except Exception as exc:  # noqa: BLE001
            check("Security scan runs and returns findings", False, f"{type(exc).__name__}: {exc}")

        # -- PCAP ----------------------------------------------------------
        try:
            job = run_job(base, "/api/pcap/sample", {}, timeout=90)
            result = job.get("result") or {}
            stats = (result.get("sip") or {}).get("stats") or {}
            check("PCAP: sample capture parsed",
                  job["status"] == "succeeded" and result.get("ok")
                  and (result.get("meta") or {}).get("sip_messages", 0) > 20,
                  f"messages={(result.get('meta') or {}).get('sip_messages')} "
                  f"calls={stats.get('total')} rtp_streams={(result.get('rtp') or {}).get('total_streams')}")
            check("PCAP: three sample calls reconstructed", stats.get("total") == 3,
                  f"answered={stats.get('answered')} failed={stats.get('failed')}")
            check("PCAP: RTP quality analysed",
                  ((result.get("rtp") or {}).get("total_streams") or 0) >= 2)
            check("PCAP: issues detected", bool(result.get("issues")),
                  f"{len(result.get('issues') or [])} issue(s)")
            sample_file = Path(os.environ["VOIP_PORTAL_DATA"]) / "sample-capture.pcap"
            check("PCAP: sample file written", sample_file.exists(),
                  f"{sample_file.stat().st_size if sample_file.exists() else 0} bytes")
            # Upload the generated capture back through the API to test the upload path.
            if sample_file.exists():
                status, uploaded = request(
                    base, "POST", "/api/pcap/analyze?name=sample-upload.pcap",
                    raw=sample_file.read_bytes(), timeout=30)
                if status == 200 and uploaded.get("job_id"):
                    job = wait_job(base, uploaded["job_id"], timeout=90)
                    check("PCAP: uploaded capture analysed",
                          job["status"] == "succeeded"
                          and (job.get("result") or {}).get("meta", {}).get("sip_messages", 0) > 20)
                else:
                    check("PCAP: uploaded capture analysed", False, f"{status} {uploaded}")
        except Exception as exc:  # noqa: BLE001
            check("PCAP: sample capture parsed", False, f"{type(exc).__name__}: {exc}")
            traceback.print_exc()

        # -- Capture (plain UDP mirror) -----------------------------------
        try:
            status, cap = post(base, "/api/capture/start",
                               {"mode": "mirror", "port": capture_port})
            check("Capture: mirror listener starts", status == 200 and cap.get("running"),
                  f"port {capture_port}")
            options = sip.build_request(
                "OPTIONS", "sip:capture@127.0.0.1", from_uri="sip:smoke@127.0.0.1",
                to_uri="sip:capture@127.0.0.1", call_id_value="smoke-capture-1",
                cseq=1, from_tag="smoke", via_host="127.0.0.1", via_port=5099,
                branch_value="z9hG4bK-smoke-capture")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                for _ in range(3):
                    sock.sendto(options.to_bytes(), ("127.0.0.1", capture_port))
                    time.sleep(0.1)
            time.sleep(0.6)
            status, cap = get(base, f"/api/capture?since=0")
            counts = cap.get("counts") or {}
            check("Capture: SIP message decoded from mirror",
                  cap.get("running") and counts.get("sip", 0) >= 1,
                  f"counts={counts}")
            status, cap = post(base, "/api/capture/stop")
            check("Capture: stop", status == 200 and not cap.get("running"))
        except Exception as exc:  # noqa: BLE001
            check("Capture: mirror listener starts", False, f"{type(exc).__name__}: {exc}")

        # -- HA mocks, monitor and scenario --------------------------------
        try:
            status, mock = post(base, "/api/ha/mock/start", {"base_port": mock_port})
            check("HA: mock pair starts", status == 200 and mock.get("running"),
                  f"ports {mock_port}/{mock_port + 1}")
            ha_targets = [
                {"id": t["id"], "name": t["name"], "host": "127.0.0.1", "port": t["port"],
                 "protocol": "sip", "transport": "udp", "expect": [200, 401, 403, 404]}
                for t in mock.get("targets", [])
            ]
            job = run_job(base, "/api/ha/monitor", {
                "targets": ha_targets, "interval_ms": 400, "threshold": 2, "duration": 5,
            }, timeout=30)
            result = job.get("result") or {}
            check("HA: monitor probes both targets",
                  job["status"] == "succeeded" and len(result.get("targets") or []) == 2
                  and all(t.get("probes", 0) > 0 for t in result.get("targets") or []),
                  f"healthy={result.get('healthy')} "
                  f"targets={[(t.get('name'), t.get('current'), t.get('availability_pct')) for t in result.get('targets') or []]}")

            # Take the primary down and confirm detection.
            post(base, "/api/ha/mock/toggle", {"id": "mock-primary", "up": False})
            job = run_job(base, "/api/ha/monitor", {
                "targets": ha_targets, "interval_ms": 300, "threshold": 1, "duration": 4,
            }, timeout=30)
            result = job.get("result") or {}
            primary = next((t for t in result.get("targets") or []
                            if t.get("id") == "mock-primary"), {})
            check("HA: monitor detects failed primary",
                  job["status"] == "succeeded" and primary.get("current") == "down",
                  f"state={primary.get('current')} failed={primary.get('failed')} "
                  f"detect={primary.get('detection_ms')}ms")
            post(base, "/api/ha/mock/toggle", {"id": "mock-primary", "up": True})

            # Short controlled failover scenario with fast steps.
            steps = [
                {"action": "wait", "seconds": 1},
                {"action": "set", "id": "mock-primary", "up": False},
                {"action": "wait", "seconds": 2},
                {"action": "set", "id": "mock-primary", "up": True},
                {"action": "wait", "seconds": 1},
            ]
            job = run_job(base, "/api/ha/scenario", {
                "targets": ha_targets, "interval_ms": 300, "threshold": 1,
                "duration": 8, "steps": steps,
            }, timeout=45)
            result = job.get("result") or {}
            events = result.get("scenario_events") or []
            primary = next((t for t in result.get("targets") or []
                            if t.get("id") == "mock-primary"), {})
            transitions = primary.get("transitions") or []
            check("HA: failover scenario injects down/up",
                  job["status"] == "succeeded" and len(events) >= 2
                  and any(t.get("to") == "down" for t in transitions)
                  and any(t.get("to") == "up" for t in transitions),
                  f"events={len(events)} transitions={[(t.get('from'), t.get('to')) for t in transitions]} "
                  f"mismatches={result.get('mismatches')}")

            status, ka = post(base, "/api/ha/config", {
                "vip": "10.0.0.100", "interface": "eth0", "priority": 150,
                "peer": "10.0.0.101", "router_id": 51, "check_port": lab_port,
            })
            check("HA: keepalived config generated",
                  status == 200 and "vrrp_instance VI_SIP" in (ka.get("config") or "")
                  and "chk_sip" in (ka.get("config") or "")
                  and "PORT=" in (ka.get("check_script") or ""))
            post(base, "/api/ha/mock/stop")
        except Exception as exc:  # noqa: BLE001
            check("HA: mock pair starts", False, f"{type(exc).__name__}: {exc}")
            traceback.print_exc()

        # -- Adapters (expect graceful failures when absent) --------------
        status, fs = post(base, "/api/adapters/freeswitch/test",
                          {"host": "127.0.0.1", "port": free_port(), "password": "x"})
        check("FreeSWITCH adapter fails gracefully", status == 200 and fs.get("ok") is False,
              str(fs.get("error"))[:120])
        status, kam = post(base, "/api/adapters/kamailio/test", {"kamcmd": "kamcmd-does-not-exist"})
        check("Kamailio adapter fails gracefully", status == 200 and kam.get("ok") is False,
              str(kam.get("error"))[:120])

        # -- Settings + audit ---------------------------------------------
        status, saved = post(base, "/api/settings", {
            "scope": {"allow_localhost": True, "hosts": ["smoke.local"],
                      "networks": ["10.99.0.0/16"]},
            "safety": {"max_pps": 400, "max_concurrency": 100,
                       "max_load_duration": 1800, "max_upload_mb": 128},
        })
        check("Settings saved", status == 200 and saved.get("ok"))
        status, scope_block = post(base, "/api/flows", {
            "flow": "options", "target": {"host": "192.0.2.123", "port": 5060, "transport": "udp"},
        })
        check("Scope guard blocks out-of-scope target", status == 403,
              str(scope_block.get("error"))[:100])
        status, audit = get(base, "/api/audit?limit=50")
        actions = {entry.get("action") for entry in audit.get("audit", [])}
        check("Audit trail recorded activity", status == 200 and len(actions) >= 4,
              f"{len(audit.get('audit', []))} entries, actions={sorted(actions)[:8]}")

        # -- Static UI -----------------------------------------------------
        with urllib.request.urlopen(base + "/", timeout=10) as response:
            html = response.read().decode("utf-8", "replace")
            check("Portal SPA served", response.status == 200 and "VoIP Ops" in html
                  and "/static/app.js" in html)
        with urllib.request.urlopen(base + "/static/app.js", timeout=10) as response:
            js = response.read().decode("utf-8", "replace")
            check("Frontend JS served", response.status == 200 and "startJob" in js)

    finally:
        try:
            portal.capture.stop()
        except Exception:
            pass
        try:
            portal.mocks.stop()
        except Exception:
            pass
        try:
            portal.lab.stop()
        except Exception:
            pass
        try:
            server.shutdown()
            server.server_close()
        except Exception:
            pass
        shutil.rmtree(DATA_DIR, ignore_errors=True)

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    failed = [name for name, ok, _ in RESULTS if not ok]
    log("=" * 78)
    log(f"RESULT: {passed}/{len(RESULTS)} checks passed")
    if failed:
        log("Failed checks:")
        for name in failed:
            log(f"  - {name}")
    log("=" * 78)
    return 0 if not failed else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
