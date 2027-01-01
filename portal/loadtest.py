"""Concurrent SIP load generator with live metrics."""

from __future__ import annotations

import itertools
import random
import threading
import time
from collections import Counter
from typing import Any

from . import config
from .sip import message as sip
from .sip.client import SipClient


class Metrics:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.attempted = 0
        self.completed = 0
        self.succeeded = 0
        self.failed = 0
        self.active = 0
        self.codes: Counter[int] = Counter()
        self.errors: Counter[str] = Counter()
        self.error_samples: list[str] = []
        self.samples: list[float] = []
        self.sample_limit = 20000
        self.total_latency = 0.0
        self.started = time.monotonic()
        self.timeline: list[dict[str, Any]] = []

    def begin(self) -> None:
        with self.lock:
            self.attempted += 1
            self.active += 1

    def finish(self, ok: bool, latency: float, code: int | None, error: str = "") -> None:
        with self.lock:
            self.active = max(0, self.active - 1)
            self.completed += 1
            if ok:
                self.succeeded += 1
            else:
                self.failed += 1
            if code is not None:
                self.codes[int(code)] += 1
            if error:
                key = error[:160]
                self.errors[key] += 1
                if len(self.error_samples) < 40:
                    self.error_samples.append(error[:600])
            self.total_latency += latency
            if len(self.samples) < self.sample_limit:
                self.samples.append(latency)
            else:
                self.samples[random.randrange(self.sample_limit)] = latency

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            elapsed = max(0.001, time.monotonic() - self.started)
            samples = sorted(self.samples)
            def pct(p: float) -> float | None:
                if not samples:
                    return None
                index = min(len(samples) - 1, max(0, int(round((p / 100) * (len(samples) - 1)))))
                return round(samples[index], 1)
            avg = round((self.total_latency / self.completed), 1) if self.completed else None
            return {
                "elapsed_sec": round(elapsed, 1),
                "attempted": self.attempted,
                "completed": self.completed,
                "succeeded": self.succeeded,
                "failed": self.failed,
                "active": self.active,
                "cps_achieved": round(self.completed / elapsed, 2),
                "success_pct": round((self.succeeded / self.completed) * 100, 1)
                if self.completed else None,
                "response_codes": {str(k): v for k, v in sorted(self.codes.items())},
                "errors": dict(self.errors.most_common(10)),
                "error_samples": list(self.error_samples[-10:]),
                "latency_ms": {
                    "min": round(samples[0], 1) if samples else None,
                    "avg": avg,
                    "p50": pct(50),
                    "p90": pct(90),
                    "p95": pct(95),
                    "p99": pct(99),
                    "max": round(samples[-1], 1) if samples else None,
                },
            }

    def record_timeline(self) -> dict[str, Any]:
        snap = self.snapshot()
        with self.lock:
            self.timeline.append({
                "t": round(time.monotonic() - self.started, 1),
                "cps": snap["cps_achieved"],
                "active": snap["active"],
                "completed": snap["completed"],
                "failed": snap["failed"],
                "p95": snap["latency_ms"]["p95"],
            })
            if len(self.timeline) > 4000:
                self.timeline = self.timeline[-2000:]
        return snap


class RateGate:
    def __init__(self, rate: float, start: float, ramp: float) -> None:
        self.rate = max(0.01, float(rate))
        self.start = start
        self.ramp = max(0.0, float(ramp))
        self.next_time = start
        self.lock = threading.Lock()

    def _rate_at(self, elapsed: float) -> float:
        if self.ramp <= 0:
            return self.rate
        return max(0.01, self.rate * min(1.0, elapsed / self.ramp))

    def acquire(self, job) -> bool:
        with self.lock:
            now = time.monotonic()
            if self.next_time < now:
                self.next_time = now
            slot = self.next_time
            rate = self._rate_at(now - self.start)
            self.next_time += 1.0 / max(0.01, rate)
        wait = slot - time.monotonic()
        while wait > 0:
            if job.cancelled:
                return False
            if wait > 0.2:
                time.sleep(0.2)
            else:
                time.sleep(wait)
            wait = slot - time.monotonic()
        return not job.cancelled


def _scenario_call(spec: dict[str, Any], username: str) -> tuple[bool, int | None, str, float]:
    target = spec["target"]
    host = target["host"]
    port = int(target["port"])
    flow = spec["scenario"]
    auth = spec.get("auth") or {}
    domain = auth.get("domain") or spec.get("domain") or host
    password = auth.get("password") or spec.get("password") or ""
    user = username or auth.get("username") or "alice"
    from_uri = spec.get("from") or f"sip:{user}@{domain}"
    to_uri = spec.get("to") or f"sip:{domain}"
    started = time.monotonic()
    client = None
    try:
        client = SipClient(
            host, port, transport=target.get("transport") or "udp",
            tls_verify=bool(target.get("tls_verify")),
            timeout=float(spec.get("timeout") or 5),
            from_uri=from_uri, to_uri=to_uri,
            username=user, password=password, domain=domain,
            record=False,
        )
        if flow == "options":
            result = client.options()
        elif flow == "register":
            result = client.register(int(spec.get("expires") or 300))
        elif flow == "invite":
            result = client.invite(float(spec.get("call_duration") or 1),
                                   bool(spec.get("rtp", True)))
        elif flow == "subscribe":
            result = client.subscribe(spec.get("event") or "presence",
                                      int(spec.get("expires") or 300),
                                      wait_notify=False)
        elif flow == "message":
            result = client.message(spec.get("body") or "load-test message")
        elif flow == "publish":
            result = client.publish()
        else:
            raise ValueError(f"unsupported scenario {flow}")
        latency = (time.monotonic() - started) * 1000
        code = result.get("final_status")
        ok = bool(result.get("ok"))
        error = "" if ok else f"{result.get('final_status')} {result.get('final_reason')}"
        return ok, code, error, latency
    except Exception as exc:  # noqa: BLE001
        latency = (time.monotonic() - started) * 1000
        return False, None, f"{type(exc).__name__}: {exc}", latency
    finally:
        if client:
            client.close()


def projected_pps(spec: dict[str, Any]) -> float:
    rate = float(spec.get("rate") or 0)
    flow = spec.get("scenario")
    multiplier = 2.5
    if flow == "invite":
        multiplier += (float(spec.get("call_duration") or 1) * 50) if spec.get("rtp", True) else 0
    return rate * multiplier


def run_load_job(job, spec: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = settings or config.load_settings()
    target = spec.get("target") or {}
    host = target.get("host") or "127.0.0.1"
    port = int(target.get("port") or 5060)
    transport = (target.get("transport") or "udp").lower()
    config.require_scope(host, settings)

    scenario = (spec.get("scenario") or "options").lower()
    allowed = {"options", "register", "invite", "subscribe", "message", "publish"}
    if scenario not in allowed:
        raise ValueError(f"scenario must be one of {sorted(allowed)}")
    rate = float(spec.get("rate") or 1)
    duration = float(spec.get("duration") or 10)
    concurrency = int(spec.get("concurrency") or 10)
    ramp = float(spec.get("ramp") or 0)
    safety = settings.get("safety", {})
    max_duration = float(safety.get("max_load_duration") or 3600)
    max_concurrency = int(safety.get("max_concurrency") or 250)
    max_pps = float(safety.get("max_pps") or 500)
    if rate <= 0:
        raise ValueError("rate must be > 0")
    if duration <= 0 or duration > max_duration:
        raise ValueError(f"duration must be between 1 and {max_duration} seconds")
    if concurrency <= 0 or concurrency > max_concurrency:
        raise ValueError(f"concurrency must be between 1 and {max_concurrency}")
    projected = projected_pps(spec)
    if projected > max_pps and not bool(spec.get("acknowledge")):
        raise PermissionError(
            f"projected ~{projected:.0f} packets/s exceeds the safety cap of {max_pps:.0f} pps. "
            "Lower the rate or explicitly acknowledge the authorized high-rate test."
        )

    spec = dict(spec)
    spec["target"] = {"host": host, "port": port, "transport": transport,
                      "tls_verify": bool(target.get("tls_verify"))}
    spec["scenario"] = scenario
    unique = bool(spec.get("unique_users", False))
    prefix = str(spec.get("username_prefix") or "load")
    base_user = (spec.get("auth") or {}).get("username") or "alice"
    counter = itertools.count(1)
    counter_lock = threading.Lock()

    def next_user() -> str:
        if not unique:
            return base_user
        with counter_lock:
            return f"{prefix}{next(counter):06d}"

    metrics = Metrics()
    gate = RateGate(rate, time.monotonic(), ramp)
    stop_at = time.monotonic() + duration
    job.manager.audit("load-test", f"{host}:{port}/{transport}",
                      {"scenario": scenario, "rate": rate, "duration": duration,
                       "concurrency": concurrency, "projected_pps": projected},
                      outcome="started")
    job.emit(f"Load test {scenario} → {host}:{port}/{transport} at {rate:g} cps "
             f"for {duration:g}s (concurrency {concurrency}, projected ~{projected:.0f} pps)", "info")

    stop_monitor = threading.Event()

    def monitor() -> None:
        while not stop_monitor.wait(1.0):
            snap = metrics.record_timeline()
            job.set_progress(min(98.0, (time.monotonic() - metrics.started) / duration * 100),
                             f"{snap['completed']} completed, {snap['active']} active, "
                             f"{snap['cps_achieved']} cps")
            job.emit("metrics", "metric", snap)

    def worker() -> None:
        while not job.cancelled and time.monotonic() < stop_at:
            if not gate.acquire(job):
                break
            if time.monotonic() >= stop_at:
                break
            metrics.begin()
            ok, code, error, latency = _scenario_call(spec, next_user())
            metrics.finish(ok, latency, code, error)

    monitor_thread = threading.Thread(target=monitor, name="load-monitor", daemon=True)
    monitor_thread.start()
    workers = [threading.Thread(target=worker, name=f"load-worker-{i}", daemon=True)
               for i in range(concurrency)]
    for thread in workers:
        thread.start()
    for thread in workers:
        while thread.is_alive():
            thread.join(timeout=0.4)
            if job.cancelled:
                break
    stop_monitor.set()
    monitor_thread.join(timeout=2)
    job.check_cancel()
    final = metrics.record_timeline()
    result = {
        "scenario": scenario,
        "target": f"{host}:{port}/{transport}",
        "config": {
            "rate": rate, "duration": duration, "concurrency": concurrency,
            "ramp": ramp, "unique_users": unique,
            "call_duration": spec.get("call_duration"), "rtp": spec.get("rtp", True),
            "projected_pps": round(projected, 1),
        },
        "elapsed_sec": final["elapsed_sec"],
        "metrics": final,
        "timeline": metrics.timeline,
        "success": final["failed"] == 0 and final["succeeded"] > 0,
    }
    job.manager.audit("load-test", f"{host}:{port}/{transport}",
                      {"scenario": scenario, "completed": final["completed"],
                       "succeeded": final["succeeded"], "failed": final["failed"],
                       "cps": final["cps_achieved"]},
                      outcome="ok")
    job.emit(f"Finished: {final['succeeded']}/{final['completed']} succeeded, "
             f"{final['cps_achieved']} cps, p95 "
             f"{final['latency_ms']['p95']} ms", "success" if result["success"] else "warn")
    return result
