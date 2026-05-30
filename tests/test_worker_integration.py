from pathlib import Path
import zipfile

from fastapi.testclient import TestClient

from app.db import Database
from app.worker import WorkerResult, apply_worker_result


def test_apply_successful_worker_result(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    starting_balance = db.get_user_by_id(user_id)["balance_credits"]
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    db.transition_job(job_id, "running")
    job_dir = tmp_path / "data" / "jobs" / job_id / "result"
    job_dir.mkdir(parents=True)
    pdf_path = job_dir / "answer.pdf"
    pdf_path.write_bytes(b"%PDF-1.4 fake")

    apply_worker_result(
        db,
        job_id,
        WorkerResult(
            status="succeeded",
            pdf_path=pdf_path,
            summary="done",
            error=None,
            raw_message='{"status":"succeeded"}',
            final_cost=4,
        ),
    )

    stored = db.get_job(job_id)
    assert stored["status"] == "succeeded"
    assert stored["pdf_path"].endswith("answer.pdf")
    assert stored["billing_status"] == "settled"
    assert stored["final_cost"] == 4
    assert db.get_user_by_id(user_id)["balance_credits"] == starting_balance - 4


def test_apply_timed_out_worker_result(tmp_path: Path):
    db = Database(tmp_path / "app.db")
    user_id = db.get_user_by_username("admin")["id"]
    db.add_user_credits(user_id, 10)
    starting_balance = db.get_user_by_id(user_id)["balance_credits"]
    job_id = db.create_job(user_id=user_id, original_filenames=["problem.png"])
    db.transition_job(job_id, "running")

    apply_worker_result(
        db,
        job_id,
        WorkerResult(
            status="timed_out",
            pdf_path=None,
            summary="timeout",
            error="timed out",
            raw_message="",
        ),
    )

    stored = db.get_job(job_id)
    assert stored["status"] == "timed_out"
    assert stored["error_message"] == "timed out"
    assert stored["billing_status"] == "waived"
    assert stored["final_cost"] == 0
    assert db.get_user_by_id(user_id)["balance_credits"] == starting_balance


def test_successful_job_can_be_downloaded(app):
    client = TestClient(app)
    client.post(
        "/login",
        data={"username": "admin", "password": "admin-pass"},
        follow_redirects=False,
    )
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", b"fake-image", "image/png"))],
    )
    job_id = create.json()["job_id"]
    job_dir = app.state.queue.job_dir(job_id)
    pdf_path = job_dir / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    app.state.db.update_job_result(
        job_id=job_id,
        status="succeeded",
        summary="done",
        error_message=None,
        pdf_path=str(pdf_path),
        raw_output_path=None,
        log_path=None,
    )

    response = client.get(f"/jobs/{job_id}/download")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"


def test_successful_job_can_be_previewed_inline(app):
    client = TestClient(app)
    client.post(
        "/login",
        data={"username": "admin", "password": "admin-pass"},
        follow_redirects=False,
    )
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", b"fake-image", "image/png"))],
    )
    job_id = create.json()["job_id"]
    job_dir = app.state.queue.job_dir(job_id)
    pdf_path = job_dir / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    app.state.db.update_job_result(
        job_id=job_id,
        status="succeeded",
        summary="done",
        error_message=None,
        pdf_path=str(pdf_path),
        raw_output_path=None,
        log_path=None,
    )

    response = client.get(f"/jobs/{job_id}/preview")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert "inline" in response.headers["content-disposition"]


def test_successful_job_can_be_downloaded_as_zip(app, tmp_path: Path):
    client = TestClient(app)
    client.post(
        "/login",
        data={"username": "admin", "password": "admin-pass"},
        follow_redirects=False,
    )
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", b"fake-image", "image/png"))],
    )
    job_id = create.json()["job_id"]
    job_dir = app.state.queue.job_dir(job_id)
    pdf_path = job_dir / "result" / "answer.pdf"
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    pdf_path.write_bytes(b"%PDF-1.4 fake")
    app.state.db.update_job_result(
        job_id=job_id,
        status="succeeded",
        summary="done",
        error_message=None,
        pdf_path=str(pdf_path),
        raw_output_path=None,
        log_path=None,
    )

    response = client.get(f"/jobs/{job_id}/download-zip")

    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    archive_path = tmp_path / "answer.zip"
    archive_path.write_bytes(response.content)
    with zipfile.ZipFile(archive_path) as archive:
        assert archive.read("answer.pdf").startswith(b"%PDF-1.4 fake")
