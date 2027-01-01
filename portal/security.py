"""Bounded SIP security checks with evidence, scope guard and audit."""

from __future__ import annotations

import socket
import ssl
import tempfile
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any

from . import config
from .sip.client import SipClient
from .sip.transport import TransportError

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def finding(check: str, severity: str, title: str, detail: str,
            evidence: Any = None, remediation: str = "") -> dict[str, Any]:
    return {
        "check": check,
        "severity": severity,
        "title": title,
        "detail": detail,
        "evidence": evidence,
        "remediation": remediation,
    }


def _target(spec: dict[str, Any]) -> tuple[str, int, str, dict[str, Any]]:
    target = spec.get("target") or {}
    host = target.get("host") or spec.get("host") or "127.0.0.1"
    transport = (target.get("transport") or spec.get("transport") or "udp").lower()
    port = int(target.get("port") or spec.get("port") or (5061 if transport == "tls" else 5060))
    return host, port, transport, target


def _client(spec: dict[str, Any], password: str = "", username: str | None = None,
            timeout: float = 5.0, to_uri: str | None = None) -> SipClient:
    host, port, transport, target = _target(spec)
    auth = spec.get("auth") or {}
    user = username if username is not None else (auth.get("username") or "")
    domain = auth.get("domain") or spec.get("domain") or host
    return SipClient(
        host, port, transport=transport,
        tls_verify=bool(target.get("tls_verify")),
        timeout=timeout,
        from_uri=spec.get("from") or f"sip:{user or 'probe'}@{domain}",
        to_uri=to_uri or spec.get("to") or f"sip:{domain}",
        username=user or "probe", password=password, domain=domain,
        record=False,
    )


def _check_auth(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                transcript: list[dict[str, Any]]) -> None:
    host, port, transport, _ = _target(spec)
    job.emit("Checking authentication enforcement", "info")
    attempts = [
        ("REGISTER", "REGISTER without credentials"),
        ("INVITE", "INVITE without credentials"),
        ("SUBSCRIBE", "SUBSCRIBE without credentials"),
    ]
    for method, label in attempts:
        client = None
        try:
            client = _client(spec, timeout=5)
            if method == "REGISTER":
                result = client.register(60)
            elif method == "INVITE":
                result = client.invite(0, False)
            else:
                result = client.subscribe("presence", 60, wait_notify=False)
            status = result.get("final_status")
            transcript.append({"check": "auth", "method": method, "status": status,
                               "call_id": result.get("call_id")})
            if status and 200 <= status < 300:
                severity = "critical" if method == "REGISTER" else "high"
                findings.append(finding(
                    "auth", severity,
                    f"{label} was accepted",
                    f"{method} received {status} without any credentials. An unauthenticated "
                    "party can create state or calls through this endpoint.",
                    {"method": method, "status": status, "call_id": result.get("call_id")},
                    "Challenge REGISTER/INVITE/SUBSCRIBE with digest (or TLS client cert) and "
                    "reject anonymous requests before routing.",
                ))
            elif status in {401, 407}:
                findings.append(finding(
                    "auth", "info", f"{method} is challenged",
                    f"{method} correctly returned {status}.", {"status": status},
                    "No action required.",
                ))
            elif status in {403, 404, 405, 501}:
                findings.append(finding(
                    "auth", "info", f"{method} rejected / unsupported",
                    f"{method} returned {status}.", {"status": status},
                    "Confirm this is intended for the exposed profile.",
                ))
            else:
                findings.append(finding(
                    "auth", "medium", f"{method} gave no useful response",
                    f"{method} returned {status} or timed out.",
                    {"status": status},
                    "Verify the endpoint is a SIP service and that probes are not blocked.",
                ))
        except Exception as exc:  # noqa: BLE001
            findings.append(finding("auth", "medium", f"{method} probe failed",
                                    f"{type(exc).__name__}: {exc}", None,
                                    "Check reachability, transport and firewall rules."))
        finally:
            if client:
                client.close()
        job.emit(f"Auth check {method}: {transcript[-1]['status'] if transcript else 'error'}",
                 "debug")


def _check_methods(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                   transcript: list[dict[str, Any]]) -> None:
    job.emit("Fingerprinting OPTIONS response", "info")
    client = None
    try:
        client = _client(spec, timeout=5)
        result = client.options()
        final = result.get("final_status")
        summary = result.get("summary") or {}
        transcript.append({"check": "methods", "status": final,
                           "allow": summary.get("allow"),
                           "server": summary.get("server"),
                           "supported": summary.get("supported"),
                           "user_agent": summary.get("user_agent")})
        if final is None:
            findings.append(finding("methods", "medium", "No OPTIONS response",
                                    "The target did not answer an OPTIONS request.",
                                    None, "Check SIP listener, transport and ACLs."))
            return
        banner = " | ".join(str(x) for x in (
            summary.get("server"), summary.get("user_agent"),
            summary.get("allow"), summary.get("supported")) if x)
        findings.append(finding(
            "methods", "info", "SIP endpoint fingerprint",
            f"OPTIONS returned {final}. Allow: {summary.get('allow') or '—'}; "
            f"Server: {summary.get('server') or '—'}; User-Agent: "
            f"{summary.get('user_agent') or '—'}",
            {"status": final, "allow": summary.get("allow"),
             "server": summary.get("server"), "supported": summary.get("supported"),
             "user_agent": summary.get("user_agent")},
            "Minimize version banners and restrict unnecessary methods to reduce exposure.",
        ))
        if final in {401, 407}:
            findings.append(finding("methods", "info", "OPTIONS requires authentication",
                                    "OPTIONS is protected; fingerprinting is limited.", None, ""))
        if banner:
            job.emit(f"Fingerprint: {banner[:200]}", "info")
    except Exception as exc:  # noqa: BLE001
        findings.append(finding("methods", "medium", "OPTIONS failed",
                                f"{type(exc).__name__}: {exc}", None,
                                "Verify target and transport."))
    finally:
        if client:
            client.close()


def _decode_cert(der: bytes) -> dict[str, Any]:
    try:
        pem = ssl.DER_cert_to_PEM_cert(der)
        path = Path(tempfile.gettempdir()) / f"voip-portal-cert-{time.time_ns()}.pem"
        path.write_text(pem, encoding="ascii")
        try:
            decoded = ssl._ssl._test_decode_cert(str(path))  # type: ignore[attr-defined]
        finally:
            try:
                path.unlink()
            except OSError:
                pass
        return decoded or {}
    except Exception:
        return {}


def _check_tls(job, spec: dict[str, Any], findings: list[dict[str, Any]],
               transcript: list[dict[str, Any]]) -> None:
    host, port, transport, target = _target(spec)
    tls_port = int(spec.get("tls_port") or (port if transport == "tls" else 5061))
    job.emit(f"Inspecting TLS on {host}:{tls_port}", "info")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host, tls_port), timeout=4) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                cert = tls.getpeercert(binary_form=True)
                decoded = _decode_cert(cert) if cert else {}
                version = tls.version()
                cipher = tls.cipher()
                transcript.append({"check": "tls", "port": tls_port, "version": version,
                                   "cipher": cipher[0] if cipher else None})
                not_after = decoded.get("notAfter")
                expired = False
                if not_after:
                    try:
                        expired = ssl.cert_time_to_seconds(not_after) < time.time()
                    except ValueError:
                        expired = False
                san = [item[1] for item in decoded.get("subjectAltName", [])]
                subject = decoded.get("subject", [])
                issuer = decoded.get("issuer", [])
                weak = version in {"TLSv1", "TLSv1.1", "SSLv3"} or (
                    cipher is not None and any(x in cipher[0] for x in ("RC4", "3DES", "NULL")))
                self_signed = bool(decoded) and subject == issuer
                if expired:
                    findings.append(finding("tls", "high", "TLS certificate has expired",
                                            f"Certificate notAfter={not_after}.",
                                            {"not_after": not_after, "subject": subject},
                                            "Renew the certificate and automate expiry monitoring."))
                if weak:
                    findings.append(finding("tls", "high", "Weak TLS protocol or cipher",
                                            f"Negotiated {version} with {cipher[0] if cipher else 'unknown'}.",
                                            {"version": version, "cipher": cipher},
                                            "Disable TLS < 1.2 and legacy ciphers."))
                if self_signed:
                    findings.append(finding("tls", "medium", "Self-signed certificate",
                                            "The certificate subject equals the issuer.",
                                            {"subject": subject}, "Use a trusted CA for production."))
                findings.append(finding(
                    "tls", "info", "TLS endpoint reachable",
                    f"{host}:{tls_port} negotiated {version}, cipher "
                    f"{cipher[0] if cipher else '—'}, expires {not_after or '—'}.",
                    {"version": version, "cipher": cipher, "not_after": not_after,
                     "subject": subject, "issuer": issuer, "san": san},
                    "Review certificate chain and TLS policy."))
    except Exception as exc:  # noqa: BLE001
        findings.append(finding("tls", "high", "TLS endpoint unavailable",
                                f"Could not complete a TLS handshake on {host}:{tls_port}: "
                                f"{type(exc).__name__}: {exc}", {"port": tls_port},
                                "Check the TLS listener, certificate and firewall."))


def _check_ports(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                 transcript: list[dict[str, Any]]) -> None:
    host, _, _, _ = _target(spec)
    ports = spec.get("ports") or [5060, 5061, 5080]
    ports = [int(p) for p in ports][:20]
    job.emit(f"Checking TCP reachability on {ports}", "info")
    open_ports = []
    for item in ports:
        try:
            with socket.create_connection((host, item), timeout=1.5):
                open_ports.append(item)
        except OSError:
            pass
    transcript.append({"check": "ports", "open_tcp": open_ports})
    if open_ports:
        findings.append(finding("ports", "info", "SIP-related TCP ports are open",
                                f"Open TCP ports: {open_ports}", {"open_tcp": open_ports},
                                "Restrict management/backup ports and enforce ACLs."))
    else:
        findings.append(finding("ports", "info", "No common SIP TCP ports reachable",
                                "5060/5061/5080 did not accept TCP connections (UDP may still work).",
                                None, "Confirm whether TCP/TLS is expected on this endpoint."))


def _check_relay(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                 transcript: list[dict[str, Any]]) -> None:
    host, port, transport, target = _target(spec)
    job.emit("Testing for unauthenticated call relay (heuristic)", "info")
    client = None
    try:
        client = _client(spec, timeout=4, to_uri="sip:relay-probe@invalid.example")
        result = client.invite(0, False)
        status = result.get("final_status")
        provisional = getattr(client, "last_provisional", [])
        transcript.append({"check": "relay", "status": status,
                           "provisional": provisional,
                           "to": "sip:relay-probe@invalid.example"})
        if status and 200 <= status < 300:
            findings.append(finding(
                "relay", "high", "Unauthenticated INVITE seems to be relayed",
                f"An INVITE to an external, non-existent domain returned {status}.",
                {"status": status}, "Require authentication and restrict dial destinations."))
        elif 180 in provisional or 183 in provisional:
            findings.append(finding(
                "relay", "high", "Proxy progressed an external INVITE",
                f"Provisional {provisional} received for sip:relay-probe@invalid.example "
                "without credentials.", {"provisional": provisional},
                "Enforce authentication before any DNS lookup or relay."))
        elif status in {401, 407, 403}:
            findings.append(finding("relay", "info", "Relay probe was rejected/challenged",
                                    f"The proxy returned {status} for an external INVITE.",
                                    {"status": status}, "No action required."))
        else:
            findings.append(finding("relay", "info", "Relay probe inconclusive",
                                    f"Final status {status}, provisional {provisional}.",
                                    {"status": status, "provisional": provisional},
                                    "Review dial-plan ACLs manually."))
    except Exception as exc:  # noqa: BLE001
        findings.append(finding("relay", "low", "Relay probe failed",
                                f"{type(exc).__name__}: {exc}", None,
                                "Check target reachability."))
    finally:
        if client:
            client.close()


def _check_credential_probe(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                            transcript: list[dict[str, Any]]) -> None:
    if not spec.get("confirm"):
        raise PermissionError("credential probe requires confirm=true")
    auth = spec.get("auth") or {}
    username = auth.get("username") or ""
    if not username:
        raise ValueError("credential probe needs auth.username")
    words = spec.get("wordlist") or ["123456", "password", "secret", "admin", "sip",
                                      "voip", "test", "letmein", "changeme", "alice"]
    if isinstance(words, str):
        words = [w.strip() for w in words.replace("\n", ",").split(",") if w.strip()]
    words = [str(w) for w in words][:200]
    delay = max(0.2, float(spec.get("probe_delay") or 0.3))
    job.emit(f"Credential probe for user {username!r} with {len(words)} candidate(s) "
             f"at {delay:g}s intervals", "warn")
    matched = None
    for index, word in enumerate(words, 1):
        job.check_cancel()
        client = None
        try:
            client = _client(spec, password=word, username=username, timeout=4)
            result = client.register(60)
            status = result.get("final_status")
            transcript.append({"check": "credential-probe", "attempt": index,
                               "status": status})
            if status and 200 <= status < 300:
                matched = index
                break
        except Exception:
            pass
        finally:
            if client:
                client.close()
        job.set_progress(30 + index / max(1, len(words)) * 40,
                         f"credential attempt {index}/{len(words)}")
        time.sleep(delay)
    if matched is not None:
        findings.append(finding(
            "credential-probe", "critical", "Weak SIP credential accepted",
            f"REGISTER succeeded for user {username!r} using candidate #{matched} from the "
            "supplied word list. The actual password is not stored in this report.",
            {"username": username, "matched_index": matched, "attempts": len(words)},
            "Rotate the credential, enforce strong passwords and rate-limit/alert on "
            "failed REGISTER attempts."))
    else:
        findings.append(finding(
            "credential-probe", "info", "No weak credential matched",
            f"Tested {len(words)} candidate(s) for {username!r} without success.",
            {"username": username, "attempts": len(words)},
            "Continue enforcing strong credentials and lockout/rate-limits."))


def _check_resilience(job, spec: dict[str, Any], findings: list[dict[str, Any]],
                      transcript: list[dict[str, Any]]) -> None:
    if not spec.get("confirm"):
        raise PermissionError("resilience flood requires confirm=true")
    rate = min(50.0, max(1.0, float(spec.get("flood_rate") or 20)))
    duration = min(20.0, max(2.0, float(spec.get("flood_duration") or 5)))
    concurrency = min(20, max(1, int(spec.get("flood_concurrency") or 8)))
    job.emit(f"Resilience probe: OPTIONS flood {rate:g} pps for {duration:g}s, "
             f"concurrency {concurrency}", "warn")

    def probe_once() -> tuple[bool, float]:
        started = time.monotonic()
        client = None
        try:
            client = _client(spec, timeout=3)
            result = client.options()
            return bool(result.get("ok")), (time.monotonic() - started) * 1000
        except Exception:
            return False, (time.monotonic() - started) * 1000
        finally:
            if client:
                client.close()

    baseline = [probe_once() for _ in range(3)]
    base_ok = sum(1 for ok, _ in baseline if ok)
    base_latency = sum(ms for _, ms in baseline) / len(baseline)
    job.emit(f"Baseline OPTIONS: {base_ok}/3 ok, avg {base_latency:.1f} ms", "info")

    stop = time.monotonic() + duration
    sent = 0
    failures = 0
    lock = threading.Lock()

    def flood_worker() -> None:
        nonlocal sent, failures
        while time.monotonic() < stop and not job.cancelled:
            ok, _ = probe_once()
            with lock:
                sent += 1
                if not ok:
                    failures += 1
            time.sleep(max(0.0, 1.0 / rate))

    workers = [threading.Thread(target=flood_worker, daemon=True) for _ in range(concurrency)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=duration + 3)
    after = [probe_once() for _ in range(3)]
    after_ok = sum(1 for ok, _ in after if ok)
    after_latency = sum(ms for _, ms in after) / len(after)
    transcript.append({"check": "resilience", "baseline_ok": base_ok,
                       "sent": sent, "failures": failures,
                       "after_ok": after_ok, "baseline_ms": round(base_latency, 1),
                       "after_ms": round(after_latency, 1)})
    if after_ok < 3:
        findings.append(finding(
            "resilience", "high", "Service degraded after a short OPTIONS burst",
            f"Post-burst health probes: {after_ok}/3 successful; {failures}/{sent} flood "
            f"requests failed. Baseline {base_latency:.0f} ms → after {after_latency:.0f} ms.",
            {"sent": sent, "failures": failures, "after_ok": after_ok},
            "Investigate rate limits, worker exhaustion, pike/ratelimit modules and sizing."))
    elif failures / max(1, sent) > 0.2:
        findings.append(finding(
            "resilience", "medium", "Flood caused measurable request failures",
            f"{failures}/{sent} requests failed during {rate:g} pps OPTIONS burst, but the "
            "service recovered.", {"sent": sent, "failures": failures},
            "Tune rate limiting and monitor under expected peak load."))
    else:
        findings.append(finding(
            "resilience", "info", "Service stayed healthy during capped OPTIONS burst",
            f"{sent} requests sent, {failures} failed; post-burst probes {after_ok}/3. "
            f"Latency {base_latency:.0f} → {after_latency:.0f} ms.",
            {"sent": sent, "failures": failures},
            "Validate at production-representative load with the Load Test module."))


CHECKS = {
    "auth": _check_auth,
    "methods": _check_methods,
    "tls": _check_tls,
    "ports": _check_ports,
    "relay": _check_relay,
    "credential-probe": _check_credential_probe,
    "resilience": _check_resilience,
}


def run_security_job(job, spec: dict[str, Any], settings: dict[str, Any] | None = None
                     ) -> dict[str, Any]:
    settings = settings or config.load_settings()
    host, port, transport, _ = _target(spec)
    config.require_scope(host, settings)
    checks = spec.get("checks") or ["auth", "methods", "tls", "ports", "relay"]
    checks = [c for c in checks if c in CHECKS] or ["auth", "methods"]
    job.manager.audit("security-scan", f"{host}:{port}/{transport}",
                      {"checks": checks, "confirm": bool(spec.get("confirm"))},
                      outcome="started")
    job.emit(f"Security scan of {host}:{port}/{transport}: {', '.join(checks)}", "info")
    findings: list[dict[str, Any]] = []
    transcript: list[dict[str, Any]] = []
    started = time.time()
    for index, name in enumerate(checks, 1):
        job.check_cancel()
        job.set_progress((index - 1) / len(checks) * 100, f"Running {name}")
        try:
            CHECKS[name](job, spec, findings, transcript)
        except PermissionError:
            raise
        except Exception as exc:  # noqa: BLE001
            findings.append(finding(name, "medium", f"{name} check errored",
                                    f"{type(exc).__name__}: {exc}", None,
                                    "Review target configuration and retry."))
            job.emit(f"{name} error: {exc}", "error")
        job.set_progress(index / len(checks) * 100)
    findings.sort(key=lambda item: SEVERITY_ORDER.get(item["severity"], 9))
    counts = Counter(item["severity"] for item in findings)
    result = {
        "target": f"{host}:{port}/{transport}",
        "started": started,
        "elapsed_ms": round((time.time() - started) * 1000, 1),
        "checks": checks,
        "findings": findings,
        "counts": {level: counts.get(level, 0)
                   for level in ("critical", "high", "medium", "low", "info")},
        "transcript": transcript,
        "risk": ("critical" if counts.get("critical") else
                 "high" if counts.get("high") else
                 "medium" if counts.get("medium") else "low"),
    }
    job.manager.audit("security-scan", f"{host}:{port}/{transport}",
                      {"checks": checks, "counts": result["counts"]}, outcome="ok")
    job.emit(f"Scan complete: {result['counts']}", "success")
    return result
