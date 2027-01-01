"""SQLite-backed job manager and audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import traceback
import uuid
from collections import deque
from typing import Any, Callable

from . import config


class JobCancelled(Exception):
    """Raised by a job body when it notices cooperative cancellation."""


class Job:
    def __init__(self, manager: "JobManager", job_id: str, kind: str, title: str,
                 params: dict[str, Any]) -> None:
        self.manager = manager
        self.id = job_id
        self.kind = kind
        self.title = title
        self.params = params
        self.status = "queued"
        self.created_at = time.time()
        self.started_at: float | None = None
        self.ended_at: float | None = None
        self.progress = 0.0
        self.message = "queued"
        self.error: str | None = None
        self.result: Any = None
        self._cancel = threading.Event()
        self._seq = 0
        self._events: deque[dict[str, Any]] = deque(maxlen=6000)
        self._lock = threading.Lock()

    # -- cooperative cancellation -----------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancel(self) -> None:
        if self.cancelled:
            raise JobCancelled("cancelled by operator")

    def cancel(self) -> None:
        self._cancel.set()
        self.emit("Cancellation requested", "warn")

    # -- live events -------------------------------------------------------
    def emit(self, message: str, level: str = "info", data: Any = None) -> None:
        with self._lock:
            self._seq += 1
            event = {
                "seq": self._seq,
                "t": time.time(),
                "level": level,
                "message": message,
            }
            if data is not None:
                event["data"] = data
            self._events.append(event)

    def set_progress(self, pct: float, message: str | None = None) -> None:
        self.progress = max(0.0, min(100.0, float(pct)))
        if message is not None:
            self.message = message
            self.emit(message, "info")

    def events_since(self, since: int) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(e) for e in self._events if e["seq"] > int(since or 0)]

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "progress": self.progress,
            "message": self.message,
            "error": self.error,
            "params": self.params,
        }

    def snapshot(self, since: int = 0) -> dict[str, Any]:
        out = self.summary()
        out["seq"] = self._seq
        out["events"] = self.events_since(since)
        if self.status in {"succeeded", "failed", "cancelled"}:
            out["result"] = self.result
        return out


class JobManager:
    def __init__(self, db_path: str | None = None) -> None:
        config.ensure_dirs()
        self.db_path = db_path or str(config.DB_FILE)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._init_db()

    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created REAL NOT NULL,
                    started REAL,
                    ended REAL,
                    progress REAL,
                    message TEXT,
                    params TEXT,
                    result TEXT,
                    error TEXT
                )"""
            )
            conn.execute(
                """CREATE TABLE IF NOT EXISTS audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    actor TEXT,
                    action TEXT NOT NULL,
                    target TEXT,
                    outcome TEXT,
                    detail TEXT
                )"""
            )
            conn.execute("UPDATE jobs SET status='failed', error='portal restarted' "
                         "WHERE status IN ('queued','running')")
        try:
            with self._connect() as conn:
                for row in conn.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 200"):
                    job = Job(self, row["id"], row["kind"], row["title"],
                              json.loads(row["params"] or "{}"))
                    job.status = row["status"]
                    job.created_at = row["created"]
                    job.started_at = row["started"]
                    job.ended_at = row["ended"]
                    job.progress = row["progress"] or (100 if row["status"] == "succeeded" else 0)
                    job.message = row["message"] or row["status"]
                    job.error = row["error"]
                    if row["result"]:
                        try:
                            job.result = json.loads(row["result"])
                        except Exception:
                            job.result = None
                    self._jobs[job.id] = job
        except Exception:
            pass

    # ------------------------------------------------------------------
    def create(self, kind: str, title: str, params: dict[str, Any],
               fn: Callable[[Job], Any], start: bool = True) -> Job:
        job_id = f"{kind[:10]}-{uuid.uuid4().hex[:10]}"
        job = Job(self, job_id, kind, title, params)
        with self._lock:
            self._jobs[job_id] = job
            self._persist(job)
            self._prune()
        if start:
            thread = threading.Thread(target=self._run, args=(job, fn),
                                      name=f"job-{job_id}", daemon=True)
            thread.start()
        return job

    def _run(self, job: Job, fn: Callable[[Job], Any]) -> None:
        job.status = "running"
        job.started_at = time.time()
        job.message = "running"
        job.emit("Job started", "info")
        self._persist(job)
        try:
            result = fn(job)
            job.result = result
            if job.cancelled:
                job.status = "cancelled"
                job.message = "cancelled"
            else:
                job.status = "succeeded"
                job.message = "completed"
            job.progress = 100.0
            job.emit("Job completed", "success")
        except JobCancelled:
            job.status = "cancelled"
            job.message = "cancelled"
            job.emit("Job cancelled", "warn")
        except PermissionError as exc:
            job.status = "failed"
            job.error = str(exc)
            job.message = "blocked by scope guard"
            job.emit(str(exc), "error")
        except Exception as exc:  # noqa: BLE001 - surface all failures to the UI
            job.status = "failed"
            job.error = f"{type(exc).__name__}: {exc}"
            job.message = "failed"
            job.emit(job.error, "error", {"traceback": traceback.format_exc()[-4000:]})
        finally:
            job.ended_at = time.time()
            self._persist(job)

    def _persist(self, job: Job) -> None:
        try:
            result = json.dumps(job.result, default=str) if job.result is not None else None
        except Exception:
            result = json.dumps({"_error": "result not serializable"})
        try:
            with self._connect() as conn:
                conn.execute(
                    """INSERT INTO jobs (id,kind,title,status,created,started,ended,progress,
                                         message,params,result,error)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(id) DO UPDATE SET
                         status=excluded.status, started=excluded.started, ended=excluded.ended,
                         progress=excluded.progress, message=excluded.message,
                         result=excluded.result, error=excluded.error""",
                    (job.id, job.kind, job.title, job.status, job.created_at, job.started_at,
                     job.ended_at, job.progress, job.message,
                     json.dumps(config.redact(job.params), default=str), result, job.error),
                )
        except Exception:
            pass

    def _prune(self) -> None:
        if len(self._jobs) <= 300:
            return
        finished = sorted(
            (j for j in self._jobs.values() if j.status in {"succeeded", "failed", "cancelled"}),
            key=lambda j: j.created_at,
        )
        for job in finished[: max(0, len(self._jobs) - 250)]:
            self._jobs.pop(job.id, None)

    # ------------------------------------------------------------------
    def get(self, job_id: str, since: int = 0) -> dict[str, Any] | None:
        job = self._jobs.get(job_id)
        if not job:
            return None
        return job.snapshot(since)

    def get_job(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
        return [j.summary() for j in jobs[: max(1, min(limit, 200))]]

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if not job:
            return False
        job.cancel()
        return True

    def remove(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.pop(job_id, None)
            if not job:
                return False
        try:
            with self._connect() as conn:
                conn.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        except Exception:
            pass
        return True

    def active(self) -> list[dict[str, Any]]:
        return [j.summary() for j in self._jobs.values()
                if j.status in {"queued", "running"}]

    # ------------------------------------------------------------------
    def audit(self, action: str, target: str, detail: Any = None,
              outcome: str = "ok", actor: str = "operator") -> None:
        try:
            with self._connect() as conn:
                conn.execute(
                    "INSERT INTO audit (ts,actor,action,target,outcome,detail) VALUES (?,?,?,?,?,?)",
                    (time.time(), actor, action, target, outcome,
                     json.dumps(config.redact(detail), default=str)),
                )
        except Exception:
            pass

    def audit_list(self, limit: int = 100) -> list[dict[str, Any]]:
        out = []
        try:
            with self._connect() as conn:
                for row in conn.execute(
                        "SELECT * FROM audit ORDER BY id DESC LIMIT ?", (max(1, min(limit, 1000)),)):
                    item = dict(row)
                    try:
                        item["detail"] = json.loads(item["detail"] or "{}")
                    except Exception:
                        item["detail"] = {}
                    out.append(item)
        except Exception:
            pass
        return out

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "jobs": len(self._jobs),
                "running": sum(1 for j in self._jobs.values() if j.status == "running"),
                "succeeded": sum(1 for j in self._jobs.values() if j.status == "succeeded"),
                "failed": sum(1 for j in self._jobs.values() if j.status == "failed"),
            }
