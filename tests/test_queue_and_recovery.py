from pathlib import Path

from app.main import create_app
from app.db import Database
from app.queue import QueueManager
from app.worker import WorkerResult, apply_worker_result


def test_only_three_jobs_start_running(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    queue = QueueManager(db, data_dir=tmp_path / "data", worker_slots=3)

    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_ids = []
    for index in range(4):
        job_id = db.create_job(user_id=user_id, original_filenames=[f"{index}.png"])
        job_ids.append(job_id)

    started = queue.claim_available_jobs()

    assert len(started) == 3
    statuses = [db.get_job(job_id)["status"] for job_id in job_ids]
    assert statuses[:3] == ["running", "running", "running"]
    assert statuses[3] == "queued"


def test_recover_running_jobs_to_queue(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    queue = QueueManager(db, data_dir=tmp_path / "data", worker_slots=3)
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    db.transition_job(job_id, "running")

    recovered = queue.recover_interrupted_jobs()

    assert recovered == 1
    assert db.get_job(job_id)["status"] == "queued"


def test_recover_running_job_with_existing_pdf_marks_succeeded(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    queue = QueueManager(db, data_dir=tmp_path / "data", worker_slots=3)
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    db.transition_job(job_id, "running")
    pdf_path = queue.ensure_job_dirs(job_id) / "result" / "answer.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 recovered")

    recovered = queue.recover_interrupted_jobs()

    assert recovered == 1
    job = db.get_job(job_id)
    assert job["status"] == "succeeded"
    assert job["pdf_path"].endswith("answer.pdf")


def test_recover_queued_job_with_existing_pdf_marks_succeeded(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    queue = QueueManager(db, data_dir=tmp_path / "data", worker_slots=3)
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    pdf_path = queue.ensure_job_dirs(job_id) / "result" / "answer.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 recovered")

    recovered = queue.recover_interrupted_jobs()

    assert recovered == 1
    job = db.get_job(job_id)
    assert job["status"] == "succeeded"
    assert job["pdf_path"].endswith("answer.pdf")


def test_fourth_job_starts_after_first_completes(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    queue = QueueManager(db, data_dir=tmp_path / "data", worker_slots=3)
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_ids = [db.create_job(user_id=user_id, original_filenames=[f"{index}.png"]) for index in range(4)]

    first_batch = queue.claim_available_jobs()
    assert len(first_batch) == 3

    finished_job_id = first_batch[0]["id"]
    pdf_dir = queue.ensure_job_dirs(finished_job_id) / "result"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = pdf_dir / "answer.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    apply_worker_result(
        db,
        finished_job_id,
        WorkerResult(
            status="succeeded",
            pdf_path=pdf_path,
            summary="done",
            error=None,
            raw_message='{"status":"succeeded"}',
        ),
    )

    next_batch = queue.claim_available_jobs()

    assert len(next_batch) == 1
    assert next_batch[0]["id"] == job_ids[3]
    assert db.get_job(job_ids[3])["status"] == "running"


def test_create_app_does_not_requeue_running_jobs_during_import(tmp_path: Path):
    db_path = tmp_path / "runtime" / "app.db"
    db = Database(db_path)
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    db.transition_job(job_id, "running")

    app = create_app(
        {
            "TESTING": True,
            "DATABASE_PATH": db_path,
            "DATA_DIR": tmp_path / "runtime" / "data",
            "TEMPLATES_DIR": Path(__file__).resolve().parents[1] / "app" / "templates",
            "STATIC_DIR": Path(__file__).resolve().parents[1] / "app" / "static",
            "CODEX_ENABLED": False,
        }
    )

    assert app.state.db.get_job(job_id)["status"] == "running"
