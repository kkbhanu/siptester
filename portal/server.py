"""HTTP server, API routing and application wiring for the VoIP portal."""

from __future__ import annotations

import hmac
import json
import mimetypes
import os
import re
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__, capabilities, config
from .adapters import freeswitch, kamailio, logs
from .analysis import analyze_job, sample_job
from .capture import HEP_CONFIG_SNIPPETS, CaptureManager
from .flows import flow_target, run_flow_job
from .ha import MockHaSet, keepalived_config, run_monitor_job, run_scenario_job
from .loadtest import run_load_job
from .security import run_security_job
from .sip.lab import SipLabServer
from .store import JobManager

STATIC_DIR = Path(__file__).resolve().parent / "static"
FLOW_NAMES = {"options", "register", "invite", "cancel", "subscribe", "publish",
              "message", "refer", "info", "update", "raw"}
SECURITY_CHECKS = {"auth", "methods", "tls", "ports", "relay", "credential-probe",
                   "resilience"}


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _safe_name(name: str) -> str:
    base = Path(str(name or "upload.pcap")).name
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)[:120]
    return base or "upload.pcap"


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


class Portal:
    def __init__(self, host: str = "", port: int = 0, token: str | None = None) -> None:
        self.settings = config.load_settings()
        self.host = host or os.environ.get("VOIP_PORTAL_HOST") or \
            self.settings["portal"].get("host", "127.0.0.1")
        self.port = int(port or os.environ.get("VOIP_PORTAL_PORT") or
                        self.settings["portal"].get("port", 8088))
        env_token = os.environ.get("VOIP_PORTAL_TOKEN", "")
        self.token = env_token if env_token else (token if token is not None else
                                                  self.settings["portal"].get("token", ""))
        self.jobs = JobManager()
        lab = self.settings.get("lab", {})
        self.lab = SipLabServer(
            udp_port=int(lab.get("udp_port", 5060)),
            tcp_port=int(lab.get("tcp_port", 5060)),
            rtp_port=int(lab.get("rtp_port", 40000)),
            realm=lab.get("realm", "voip.lab"),
            users=lab.get("users") or {"alice": "secret", "bob": "secret"},
            auth=bool(lab.get("auth", True)),
            advertised_host=lab.get("advertised_host", "127.0.0.1"),
        )
        self.capture = CaptureManager()
        self.mocks = MockHaSet(5090)
        self.started_at = time.time()
        self._cap_lock = threading.Lock()
        self._cap_cache: tuple[float, dict[str, Any]] | None = None

    # ------------------------------------------------------------------
    def capabilities(self, refresh: bool = False) -> dict[str, Any]:
        with self._cap_lock:
            now = time.time()
            if (not refresh and self._cap_cache and now - self._cap_cache[0] < 15):
                return self._cap_cache[1]
            data = capabilities.detect(self.settings)
            self._cap_cache = (now, data)
            return data

    def state(self) -> dict[str, Any]:
        return {
            "app": "VoIP Operations Portal",
            "version": __version__,
            "uptime_sec": round(time.time() - self.started_at, 1),
            "host": self.host,
            "port": self.port,
            "token_required": bool(self.token),
            "settings": config.public_settings(self.settings),
            "capabilities": self.capabilities(),
            "lab": self.lab.state(),
            "capture": self.capture.state(include_messages=False),
            "ha": {"mocks": self.mocks.state(), "snippets": HEP_CONFIG_SNIPPETS},
            "jobs": self.jobs.list(20),
            "job_stats": self.jobs.stats(),
            "audit": self.jobs.audit_list(10),
        }

    # ------------------------------------------------------------------
    def api(self, method: str, path: str, query: dict[str, list[str]],
            body: Any, headers: dict[str, str], raw_body: bytes = b"") -> tuple[int, Any]:
        if self.token and path != "/api/health":
            provided = headers.get("x-portal-token") or \
                (query.get("token", [""])[0] if query else "")
            if not hmac.compare_digest(str(provided), str(self.token)):
                raise ApiError(401, "portal token required")
        path = path.rstrip("/") or "/"

        if path == "/api/health":
            return 200, {"ok": True, "app": "VoIP Operations Portal",
                         "version": __version__, "time": time.time()}
        if path == "/api/state":
            if query.get("refresh"):
                self.capabilities(refresh=True)
            return 200, self.state()
        if path == "/api/audit":
            limit = int((query.get("limit") or ["100"])[0])
            return 200, {"audit": self.jobs.audit_list(limit)}
        if path == "/api/jobs":
            limit = int((query.get("limit") or ["50"])[0])
            return 200, {"jobs": self.jobs.list(limit)}
        match = re.fullmatch(r"/api/jobs/([\w.-]+)(/cancel)?", path)
        if match:
            job_id = match.group(1)
            if match.group(2):
                if method != "POST":
                    raise ApiError(405, "use POST to cancel")
                ok = self.jobs.cancel(job_id)
                return (200 if ok else 404), {"ok": ok}
            if method == "DELETE":
                return (200 if self.jobs.remove(job_id) else 404), {"ok": True}
            since = int((query.get("since") or ["0"])[0])
            job = self.jobs.get(job_id, since)
            if not job:
                raise ApiError(404, "job not found")
            return 200, job
        if path == "/api/settings" and method == "POST":
            return self.save_settings(body if isinstance(body, dict) else {})

        # -- SIP flows -----------------------------------------------------
        if path == "/api/flows" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            flow = (spec.get("flow") or "options").lower()
            if flow not in FLOW_NAMES:
                raise ApiError(400, f"unknown flow {flow!r}")
            host, port, transport = flow_target(spec)
            self.check_scope(host)
            title = f"{flow} → {host}:{port}/{transport}"
            job = self.jobs.create("flow", title, spec,
                                   lambda j: run_flow_job(j, spec, self.settings))
            return 200, {"job_id": job.id, "title": title}

        # -- Load test -----------------------------------------------------
        if path == "/api/loadtest" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            target = spec.get("target") or {}
            host = target.get("host") or "127.0.0.1"
            self.check_scope(host)
            scenario = (spec.get("scenario") or "options").lower()
            title = (f"Load {scenario} {host}:{target.get('port', 5060)} "
                     f"@ {spec.get('rate', '?')} cps")
            job = self.jobs.create("loadtest", title, spec,
                                   lambda j: run_load_job(j, spec, self.settings))
            return 200, {"job_id": job.id, "title": title}

        # -- Security ------------------------------------------------------
        if path == "/api/security/scan" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            target = spec.get("target") or {}
            host = target.get("host") or "127.0.0.1"
            self.check_scope(host)
            checks = [c for c in (spec.get("checks") or []) if c in SECURITY_CHECKS]
            if any(c in {"credential-probe", "resilience"} for c in checks) and \
                    not spec.get("confirm"):
                raise ApiError(400, "credential probe / resilience checks require explicit "
                                    "confirmation (confirm=true)")
            title = f"Security scan {host}:{target.get('port', 5060)}"
            job = self.jobs.create("security", title, spec,
                                   lambda j: run_security_job(j, spec, self.settings))
            return 200, {"job_id": job.id, "title": title}

        # -- PCAP ----------------------------------------------------------
        if path == "/api/pcap/analyze" and method == "POST":
            name = _safe_name((query.get("name") or ["upload.pcap"])[0])
            if not raw_body:
                raise ApiError(400, "empty upload")
            max_mb = int(self.settings.get("safety", {}).get("max_upload_mb") or 256)
            if len(raw_body) > max_mb * 1024 * 1024:
                raise ApiError(413, f"upload exceeds {max_mb} MiB")
            config.ensure_dirs()
            saved = config.UPLOAD_DIR / f"{int(time.time())}-{name}"
            saved.write_bytes(raw_body)
            title = f"Analyze {name} ({len(raw_body) / 1024:.0f} KiB)"
            job = self.jobs.create("pcap", title, {"name": name, "size": len(raw_body)},
                                   lambda j: analyze_job(j, str(saved), name))
            return 200, {"job_id": job.id, "title": title, "saved": str(saved)}
        if path == "/api/pcap/sample" and method == "POST":
            job = self.jobs.create("pcap", "Analyze generated sample capture", {},
                                   lambda j: sample_job(j))
            return 200, {"job_id": job.id, "title": "Sample capture analysis"}

        # -- Capture -------------------------------------------------------
        if path == "/api/capture/start" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            try:
                state = self.capture.start(spec.get("mode") or "hep",
                                           spec.get("port"))
            except RuntimeError as exc:
                raise ApiError(400, str(exc)) from exc
            self.jobs.audit("capture-start", f"{state['mode']}:{state['port']}",
                            None, outcome="ok")
            return 200, state
        if path == "/api/capture/stop" and method == "POST":
            state = self.capture.stop()
            self.jobs.audit("capture-stop", f"{state['mode']}:{state['port']}",
                            None, outcome="ok")
            return 200, state
        if path == "/api/capture/reset" and method == "POST":
            self.capture.reset()
            return 200, self.capture.state(include_messages=False)
        if path == "/api/capture" and method == "GET":
            since = int((query.get("since") or ["0"])[0])
            return 200, self.capture.state(include_messages=True, since=since)
        if path == "/api/capture/snippets":
            return 200, {"snippets": HEP_CONFIG_SNIPPETS,
                         "state": self.capture.state(include_messages=False)}

        # -- Lab -----------------------------------------------------------
        if path == "/api/lab/start" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            users = spec.get("users")
            if isinstance(users, str):
                parsed: dict[str, str] = {}
                for line in users.replace(";", "\n").replace(",", "\n").splitlines():
                    if ":" in line:
                        user, _, password = line.partition(":")
                        if user.strip():
                            parsed[user.strip()] = password.strip()
                users = parsed
            self.lab.stop()
            self.lab = SipLabServer(
                udp_port=int(spec.get("udp_port") or 5060),
                tcp_port=int(spec.get("tcp_port") or spec.get("udp_port") or 5060),
                rtp_port=int(spec.get("rtp_port") or 40000),
                realm=spec.get("realm") or "voip.lab",
                users=users or {"alice": "secret", "bob": "secret"},
                auth=bool(spec.get("auth", True)),
                advertised_host=spec.get("advertised_host") or "127.0.0.1",
            )
            try:
                self.lab.start()
            except RuntimeError as exc:
                raise ApiError(400, str(exc)) from exc
            if not self.mocks.running:
                try:
                    self.mocks.base_port = int(spec.get("ha_port") or 5090)
                    for target in self.mocks.targets.values():
                        target["port"] = self.mocks.base_port + (
                            0 if target["id"] == "mock-primary" else 1)
                    self.mocks.start()
                except OSError:
                    pass
            self.jobs.audit("lab-start", f"udp:{self.lab.udp_port} tcp:{self.lab.tcp_port}",
                            {"realm": self.lab.realm, "auth": self.lab.auth_required},
                            outcome="ok")
            return 200, {"lab": self.lab.state(), "ha": self.mocks.state()}
        if path == "/api/lab/stop" and method == "POST":
            self.lab.stop()
            self.jobs.audit("lab-stop", "sip-lab", None, outcome="ok")
            return 200, {"lab": self.lab.state()}
        if path == "/api/lab/reset" and method == "POST":
            self.lab.reset()
            return 200, {"lab": self.lab.state()}
        if path == "/api/lab" and method == "GET":
            return 200, {"lab": self.lab.state(), "ha": self.mocks.state()}

        # -- Adapters ------------------------------------------------------
        if path.startswith("/api/adapters/freeswitch/") and method == "POST":
            action = path.rsplit("/", 1)[-1]
            payload = body if isinstance(body, dict) else {}
            settings = _merge(self.settings.get("adapters", {}).get("freeswitch", {}),
                              {k: payload.get(k) for k in
                               ("host", "port", "password", "custom_allow")
                               if payload.get(k) is not None})
            if action == "test":
                result = freeswitch.test(settings)
                self.jobs.audit("freeswitch-test",
                                f"{settings.get('host')}:{settings.get('port')}",
                                {"ok": result.get("ok")}, outcome="ok" if result.get("ok") else "failed")
                return 200, result
            if action == "exec":
                result = freeswitch.execute(settings, str(payload.get("command") or ""))
                self.jobs.audit("freeswitch-exec",
                                f"{settings.get('host')}:{settings.get('port')}",
                                {"command": payload.get("command"),
                                 "ok": result.get("ok"), "blocked": result.get("blocked")},
                                outcome="ok" if result.get("ok") else "failed")
                return 200, result
            raise ApiError(404, "unknown FreeSWITCH adapter action")
        if path.startswith("/api/adapters/kamailio/") and method == "POST":
            action = path.rsplit("/", 1)[-1]
            payload = body if isinstance(body, dict) else {}
            settings = _merge(self.settings.get("adapters", {}).get("kamailio", {}),
                              {k: payload.get(k) for k in
                               ("kamcmd", "server", "custom_allow")
                               if payload.get(k) is not None})
            if action == "test":
                result = kamailio.test(settings)
                self.jobs.audit("kamailio-test", str(settings.get("server")),
                                {"ok": result.get("ok")},
                                outcome="ok" if result.get("ok") else "failed")
                return 200, result
            if action == "exec":
                result = kamailio.execute(settings, str(payload.get("command") or ""))
                self.jobs.audit("kamailio-exec", str(settings.get("server")),
                                {"command": payload.get("command"),
                                 "ok": result.get("ok"), "blocked": result.get("blocked")},
                                outcome="ok" if result.get("ok") else "failed")
                return 200, result
            raise ApiError(404, "unknown Kamailio adapter action")
        if path == "/api/logs/tail" and method == "POST":
            payload = body if isinstance(body, dict) else {}
            allowed = (self.settings.get("adapters", {}).get("logs", {}) or {}).get("paths") or []
            result = logs.tail(str(payload.get("path") or ""),
                               int(payload.get("lines") or 200),
                               str(payload.get("grep") or ""),
                               allowed_paths=allowed)
            return 200, result

        # -- HA ------------------------------------------------------------
        if path == "/api/ha/mock/start" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            self.mocks.stop()
            self.mocks.base_port = int(spec.get("base_port") or 5090)
            for target in self.mocks.targets.values():
                target["port"] = self.mocks.base_port + (
                    0 if target["id"] == "mock-primary" else 1)
                target["up"] = True
            try:
                self.mocks.start()
            except OSError as exc:
                raise ApiError(400, f"cannot start mock targets: {exc}") from exc
            self.jobs.audit("ha-mock-start", f"udp:{self.mocks.base_port}", None, outcome="ok")
            return 200, self.mocks.state()
        if path == "/api/ha/mock/stop" and method == "POST":
            self.mocks.stop()
            return 200, self.mocks.state()
        if path == "/api/ha/mock/toggle" and method == "POST":
            payload = body if isinstance(body, dict) else {}
            self.mocks.set_up(str(payload.get("id") or ""), bool(payload.get("up")))
            return 200, self.mocks.state()
        if path == "/api/ha/monitor" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            for target in spec.get("targets") or []:
                self.check_scope(target.get("host") or "127.0.0.1")
            title = f"HA monitor ({len(spec.get('targets') or [])} targets)"
            job = self.jobs.create("ha-monitor", title, spec,
                                   lambda j: run_monitor_job(j, spec, self.settings,
                                                             self.mocks))
            return 200, {"job_id": job.id, "title": title}
        if path == "/api/ha/scenario" and method == "POST":
            spec = body if isinstance(body, dict) else {}
            if not self.mocks.running:
                raise ApiError(400, "start the HA mock pair before running a scenario")
            for target in spec.get("targets") or []:
                self.check_scope(target.get("host") or "127.0.0.1")
            title = "HA failover scenario"
            job = self.jobs.create("ha-monitor", title, spec,
                                   lambda j: run_scenario_job(j, spec, self.settings,
                                                              self.mocks))
            return 200, {"job_id": job.id, "title": title}
        if path == "/api/ha/config" and method == "POST":
            return 200, keepalived_config(body if isinstance(body, dict) else {})
        if path == "/api/ha" and method == "GET":
            return 200, self.mocks.state()

        raise ApiError(404, f"no API route for {method} {path}")

    # ------------------------------------------------------------------
    def check_scope(self, host: str) -> None:
        ok, reason = config.check_scope(host, self.settings)
        if not ok:
            self.jobs.audit("scope-block", host, {"reason": reason}, outcome="blocked")
            raise ApiError(403, reason)

    def save_settings(self, body: dict[str, Any]) -> tuple[int, Any]:
        current = config.load_settings()
        for key in ("scope", "safety", "adapters", "lab"):
            if isinstance(body.get(key), dict):
                current[key] = _merge(current.get(key, {}), body[key])
        if body.get("token") is not None:
            current.setdefault("portal", {})["token"] = str(body.get("token") or "")
            self.token = current["portal"]["token"]
        # Validate scope networks before saving.
        import ipaddress
        for cidr in current.get("scope", {}).get("networks", []):
            try:
                ipaddress.ip_network(str(cidr), strict=False)
            except ValueError as exc:
                raise ApiError(400, f"invalid scope network {cidr!r}: {exc}") from exc
        # Never persist adapter secrets.
        persist = json.loads(json.dumps(current))
        persist.setdefault("adapters", {}).setdefault("freeswitch", {})["password"] = ""
        config.save_settings(persist)
        self.settings = config.load_settings()
        self.capabilities(refresh=True)
        self.jobs.audit("settings-update", "portal",
                        {"scope": self.settings.get("scope"),
                         "safety": self.settings.get("safety")}, outcome="ok")
        return 200, {"ok": True, "settings": config.public_settings(self.settings)}

    # ------------------------------------------------------------------
    def static_file(self, path: str) -> tuple[bytes, str] | None:
        if path in {"/", "/index.html"}:
            target = STATIC_DIR / "index.html"
        elif path.startswith("/static/"):
            relative = unquote(path[len("/static/"):])
            target = (STATIC_DIR / relative).resolve()
            if not str(target).startswith(str(STATIC_DIR.resolve())):
                return None
        elif path == "/favicon.ico":
            return b"", "image/x-icon"
        else:
            return None
        if not target.exists() or not target.is_file():
            return None
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        if target.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif target.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif target.suffix == ".html":
            mime = "text/html; charset=utf-8"
        return target.read_bytes(), mime


class Handler(BaseHTTPRequestHandler):
    server_version = f"VoIPPortal/{__version__}"
    protocol_version = "HTTP/1.1"

    @property
    def portal(self) -> Portal:
        return self.server.portal  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("VOIP_PORTAL_HTTP_LOG"):
            super().log_message(fmt, *args)

    def _send(self, status: int, payload: Any, content_type: str = "application/json",
              extra: dict[str, str] | None = None) -> None:
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload, default=str, ensure_ascii=False).encode("utf-8")
        elif isinstance(payload, str):
            data = payload.encode("utf-8")
        else:
            data = payload or b""
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self' "
                         "'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                         "font-src 'self' data:")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _handle(self, method: str) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        headers = {k.lower(): v for k, v in self.headers.items()}
        try:
            if path.startswith("/api/"):
                body: Any = {}
                raw = b""
                length = int(self.headers.get("Content-Length") or 0)
                max_bytes = 300 * 1024 * 1024
                if length > max_bytes:
                    raise ApiError(413, "request body too large")
                if length:
                    raw = self.rfile.read(length)
                content_type = headers.get("content-type", "")
                if raw and "json" in content_type:
                    try:
                        body = json.loads(raw.decode("utf-8"))
                    except Exception as exc:
                        raise ApiError(400, f"invalid JSON: {exc}") from exc
                status, payload = self.portal.api(method, path, query, body,
                                                  headers, raw)
                self._send(status, payload)
                return
            if method not in {"GET", "HEAD"}:
                self._send(405, {"error": "method not allowed"})
                return
            found = self.portal.static_file(path)
            if not found:
                self._send(404, {"error": "not found"})
                return
            data, mime = found
            self._send(200, data, mime)
        except ApiError as exc:
            self._send(exc.status, {"error": exc.message})
        except PermissionError as exc:
            self._send(403, {"error": str(exc)})
        except ValueError as exc:
            self._send(400, {"error": str(exc)})
        except BrokenPipeError:
            pass
        except Exception as exc:  # noqa: BLE001
            traceback.print_exc()
            self._send(500, {"error": f"{type(exc).__name__}: {exc}"})

    def do_GET(self) -> None:  # noqa: N802
        self._handle("GET")

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle("HEAD")

    def do_POST(self) -> None:  # noqa: N802
        self._handle("POST")

    def do_DELETE(self) -> None:  # noqa: N802
        self._handle("DELETE")


class PortalHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], portal: Portal) -> None:
        self.portal = portal
        super().__init__(address, Handler)


def create_server(portal: Portal) -> PortalHTTPServer:
    return PortalHTTPServer((portal.host, portal.port), portal)
