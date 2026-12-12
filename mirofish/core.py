"""Contexto partilhado da aplicação: base de dados, definições, LLM e tarefas."""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .config import Settings, data_home
from .db import Database, dumps, loads, new_id, now
from .llm import LLMClient


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, core: "Core", job_id: str):
        self.core = core
        self.id = job_id
        self.cancel_event = threading.Event()

    def progress(self, pct: float, message: str = "") -> None:
        if self.cancel_event.is_set():
            raise Cancelled()
        self.core.db.update(
            "jobs", self.id, {"progress": round(max(0.0, min(100.0, pct)), 1), "message": message[:500], "updated_at": now()}
        )

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


class JobManager:
    def __init__(self, core: "Core"):
        self.core = core
        self._jobs: Dict[str, Job] = {}
        self._lock = threading.Lock()
        # tarefas que estavam a correr quando a aplicação fechou
        core.db.execute(
            "UPDATE jobs SET status='interrupted', message='Interrompida (a aplicação foi fechada)' WHERE status IN ('running','queued')"
        )

    def start(self, kind: str, ref_id: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> str:
        with self._lock:
            running = self.core.db.one(
                "SELECT id FROM jobs WHERE kind=? AND ref_id=? AND status='running'", (kind, ref_id)
            )
            if running and running["id"] in self._jobs:
                return running["id"]
            job_id = new_id("job")
            self.core.db.insert(
                "jobs",
                {"id": job_id, "kind": kind, "ref_id": ref_id, "status": "running", "progress": 0,
                 "message": "", "created_at": now(), "updated_at": now()},
            )
            job = Job(self.core, job_id)
            self._jobs[job_id] = job

        def runner():
            try:
                result = fn(job, *args, **kwargs)
                self.core.db.update(
                    "jobs", job_id,
                    {"status": "done", "progress": 100, "result_json": dumps(result) if result is not None else None,
                     "updated_at": now()},
                )
            except Cancelled:
                self.core.db.update("jobs", job_id, {"status": "cancelled", "message": "Cancelada", "updated_at": now()})
            except Exception as exc:  # noqa: BLE001 — registar qualquer falha
                traceback.print_exc()
                self.core.db.update(
                    "jobs", job_id, {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:2000], "updated_at": now()}
                )
            finally:
                with self._lock:
                    self._jobs.pop(job_id, None)

        threading.Thread(target=runner, name=f"{kind}-{job_id}", daemon=True).start()
        return job_id

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job:
            job.cancel_event.set()
            return True
        return False

    def get(self, job_id: str) -> Optional[Dict[str, Any]]:
        row = self.core.db.one("SELECT * FROM jobs WHERE id=?", (job_id,))
        if row:
            row["result"] = loads(row.pop("result_json"), None)
        return row

    def latest(self, kind: str, ref_id: str) -> Optional[Dict[str, Any]]:
        row = self.core.db.one(
            "SELECT * FROM jobs WHERE kind=? AND ref_id=? ORDER BY created_at DESC LIMIT 1", (kind, ref_id)
        )
        if row:
            row["result"] = loads(row.pop("result_json"), None)
        return row


class Core:
    def __init__(self, home: Optional[Path] = None):
        self.home = Path(home) if home else data_home()
        self.settings = Settings(self.home / "settings.json")
        self.db = Database(self.home / "mirofish.db")
        self.jobs = JobManager(self)

    def llm(self) -> LLMClient:
        return LLMClient(self.settings.all(), usage_cb=self._record_usage)

    def _record_usage(self, purpose: str, model: str, pt: int, ct: int, ms: int, ok: bool) -> None:
        self.db.execute(
            "INSERT INTO llm_calls (purpose, model, prompt_tokens, completion_tokens, ms, ok, created_at) VALUES (?,?,?,?,?,?,?)",
            (purpose, model, pt, ct, ms, 1 if ok else 0, now()),
        )

    def usage_summary(self) -> Dict[str, Any]:
        row = self.db.one(
            "SELECT COUNT(*) calls, COALESCE(SUM(prompt_tokens),0) pt, COALESCE(SUM(completion_tokens),0) ct, "
            "COALESCE(SUM(1-ok),0) errors FROM llm_calls"
        ) or {}
        return {"calls": row.get("calls", 0), "prompt_tokens": row.get("pt", 0),
                "completion_tokens": row.get("ct", 0), "errors": row.get("errors", 0)}
