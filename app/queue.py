from __future__ import annotations

from pathlib import Path

from app.db import Database
from app.worker import WorkerResult, apply_worker_result


class QueueManager:
    def __init__(self, db: Database, data_dir: Path, worker_slots: int) -> None:
        self.db = db
        self.data_dir = Path(data_dir)
        self.worker_slots = worker_slots
        (self.data_dir / "jobs").mkdir(parents=True, exist_ok=True)

    def job_dir(self, job_id: str) -> Path:
        return self.data_dir / "jobs" / job_id

    def ensure_job_dirs(self, job_id: str) -> Path:
        job_dir = self.job_dir(job_id)
        (job_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (job_dir / "result").mkdir(parents=True, exist_ok=True)
        (job_dir / "logs").mkdir(parents=True, exist_ok=True)
        return job_dir

    def reconcile_completed_jobs(self) -> int:
        recovered = 0
        for job in self.db.list_all_jobs():
            if job["status"] in {"succeeded", "failed", "timed_out"}:
                continue
            pdf_path = self.job_dir(job["id"]) / "result" / "answer.pdf"
            if not pdf_path.exists():
                continue
            apply_worker_result(
                self.db,
                job["id"],
                WorkerResult(
                    status="succeeded",
                    pdf_path=pdf_path,
                    summary="Recovered completed PDF after restart.",
                    error=None,
                    raw_message="Recovered completed PDF after restart.",
                ),
            )
            recovered += 1
        return recovered

    def recover_interrupted_jobs(self) -> int:
        recovered = self.reconcile_completed_jobs()
        recovered += self.db.requeue_running_jobs()
        return recovered

    def claim_available_jobs(self) -> list[dict]:
        available = self.worker_slots - self.db.count_running_jobs()
        if available <= 0:
            return []
        jobs = self.db.list_queued_jobs(available)
        claimed = []
        for job in jobs:
            self.db.transition_job(job["id"], "running", "Job started by worker.")
            claimed.append(self.db.get_job(job["id"]))
        return claimed
