from io import BytesIO
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app import main as main_module


def login(client: TestClient, username: str = "admin", password: str = "admin-pass") -> None:
    response = client.post("/login", data={"username": username, "password": password}, follow_redirects=False)
    assert response.status_code == 303


def test_login_required_for_jobs(app):
    client = TestClient(app)

    response = client.get("/jobs", follow_redirects=False)

    assert response.status_code == 303
    assert response.headers["location"] == "/login"


def test_http_requests_redirect_to_https_when_forced(temp_paths):
    app = main_module.create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": temp_paths["db_path"],
            "DATA_DIR": temp_paths["data_dir"],
            "TEMPLATES_DIR": temp_paths["templates_dir"],
            "STATIC_DIR": temp_paths["static_dir"],
            "CODEX_ENABLED": False,
            "PUBLIC_HTTPS": True,
            "FORCE_HTTPS_REDIRECT": True,
        }
    )
    client = TestClient(app)

    response = client.get(
        "/login?next=%2Fjobs",
        headers={"host": "math.modelgate.website", "x-forwarded-proto": "http"},
        follow_redirects=False,
    )

    assert response.status_code == 308
    assert response.headers["location"] == "https://math.modelgate.website/login?next=%2Fjobs"


def test_https_forwarded_requests_are_served_normally_when_forced(temp_paths):
    app = main_module.create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": temp_paths["db_path"],
            "DATA_DIR": temp_paths["data_dir"],
            "TEMPLATES_DIR": temp_paths["templates_dir"],
            "STATIC_DIR": temp_paths["static_dir"],
            "CODEX_ENABLED": False,
            "PUBLIC_HTTPS": True,
            "FORCE_HTTPS_REDIRECT": True,
        }
    )
    client = TestClient(app)

    response = client.get("/login", headers={"host": "math.modelgate.website", "x-forwarded-proto": "https"})

    assert response.status_code == 200


def test_cf_visitor_http_takes_precedence_over_forwarded_https(temp_paths):
    app = main_module.create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": temp_paths["db_path"],
            "DATA_DIR": temp_paths["data_dir"],
            "TEMPLATES_DIR": temp_paths["templates_dir"],
            "STATIC_DIR": temp_paths["static_dir"],
            "CODEX_ENABLED": False,
            "PUBLIC_HTTPS": True,
            "FORCE_HTTPS_REDIRECT": True,
        }
    )
    client = TestClient(app)

    response = client.get(
        "/login",
        headers={
            "host": "math.modelgate.website",
            "x-forwarded-proto": "https",
            "cf-visitor": '{"scheme":"http"}',
        },
        follow_redirects=False,
    )

    assert response.status_code == 308
    assert response.headers["location"] == "https://math.modelgate.website/login"


def test_login_success_and_job_creation(app):
    client = TestClient(app)
    login(client)
    user_id = app.state.db.get_user_by_username("admin")["id"]
    app.state.db.add_user_credits(user_id, 5)
    starting_balance = app.state.db.get_user_by_id(user_id)["balance_credits"]

    response = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "queued"
    assert payload["queue_position"] == 1
    assert payload["job_id"]
    assert payload["title"] == payload["job_id"]
    assert payload["estimated_cost"] == 1.0
    assert payload["balance_credits"] == starting_balance - 1


def test_register_creates_user_and_logs_in(app):
    client = TestClient(app)

    response = client.post(
        "/register",
        data={"username": "new-user", "password": "secret1"},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert response.headers["location"] == "/jobs"
    assert app.state.db.get_user_by_username("new-user") is not None


def test_job_creation_requires_sufficient_credits(app):
    client = TestClient(app)
    login(client, "teacher2", "teacher2-pass")
    user_id = app.state.db.get_user_by_username("teacher2")["id"]
    with app.state.db._connect() as connection:
        connection.execute("UPDATE users SET balance_credits = 0 WHERE id = ?", (user_id,))
        connection.commit()

    response = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )

    assert response.status_code == 402
    assert response.json()["detail"] == "Insufficient credits."


def test_admin_can_recharge_user(app):
    client = TestClient(app)
    login(client)
    user_id = app.state.db.get_user_by_username("teacher2")["id"]
    starting_balance = app.state.db.get_user_by_id(user_id)["balance_credits"]

    response = client.post(
        f"/admin/users/{user_id}/recharge",
        json={"amount": 8, "note": "test recharge"},
    )

    assert response.status_code == 200
    assert response.json()["balance_credits"] == starting_balance + 8
    assert app.state.db.get_user_by_id(user_id)["balance_credits"] == starting_balance + 8

    ledger = client.get("/admin/credits")
    assert ledger.status_code == 200
    assert any(item["username"] == "teacher2" and item["amount"] == 8 for item in ledger.json())


def test_failed_job_refunds_credits(app):
    client = TestClient(app)
    login(client)
    user_id = app.state.db.get_user_by_username("admin")["id"]
    app.state.db.add_user_credits(user_id, 5)
    starting_balance = app.state.db.get_user_by_id(user_id)["balance_credits"]

    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    assert app.state.db.get_user_by_id(user_id)["balance_credits"] == starting_balance - 1

    app.state.db.update_job_result(job_id, "failed", None, "failed", None, None, None)

    assert app.state.db.get_user_by_id(user_id)["balance_credits"] == starting_balance
    detail = client.get(f"/jobs/{job_id}").json()
    assert detail["job"]["billing_status"] == "refunded"

    credits = client.get("/api/credits")
    assert credits.status_code == 200
    transaction_types = [item["transaction_type"] for item in credits.json()]
    assert "charge" in transaction_types
    assert "refund" in transaction_types


def test_successful_job_settles_to_final_cost(app):
    client = TestClient(app)
    login(client)
    user_id = app.state.db.get_user_by_username("admin")["id"]
    starting_balance = app.state.db.get_user_by_id(user_id)["balance_credits"]

    create = client.post(
        "/jobs",
        files=[("files", ("paper.pdf", BytesIO(b"%PDF-1.4\n%fake"), "application/pdf"))],
    )
    job_id = create.json()["job_id"]
    assert app.state.db.get_user_by_id(user_id)["balance_credits"] == starting_balance - 1

    app.state.db.update_job_result(job_id, "succeeded", "done", None, "answer.pdf", None, None, final_cost=21)

    assert app.state.db.get_user_by_id(user_id)["balance_credits"] == starting_balance - 21
    detail = client.get(f"/jobs/{job_id}").json()
    assert detail["job"]["billing_status"] == "settled"
    assert detail["job"]["final_cost"] == 21


def test_successful_job_keeps_hash_title(app):
    client = TestClient(app)
    login(client)

    create = client.post(
        "/jobs",
        files=[("files", ("upload.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    app.state.db.update_job_result(
        job_id,
        "succeeded",
        "done",
        None,
        "answer.pdf",
        None,
        None,
        final_cost=1,
    )

    detail = client.get(f"/jobs/{job_id}").json()
    assert detail["job"]["title"] == job_id


def test_high_accuracy_mode_is_stored(app):
    client = TestClient(app)
    login(client)

    response = client.post(
        "/jobs",
        data={"accuracy_mode": "high"},
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )

    assert response.status_code == 200
    job_id = response.json()["job_id"]
    detail = client.get(f"/jobs/{job_id}").json()
    assert detail["job"]["accuracy_mode"] == "high"


def test_pdf_upload_is_accepted(app):
    client = TestClient(app)
    login(client)

    response = client.post(
        "/jobs",
        files=[("files", ("problem.pdf", BytesIO(b"%PDF-1.4\n%fake"), "application/pdf"))],
    )

    assert response.status_code == 200
    assert response.json()["estimated_cost"] == 1.0
    job_id = response.json()["job_id"]
    detail = client.get(f"/jobs/{job_id}").json()
    assert detail["files"][0]["stored_name"] == "01.pdf"
    assert detail["files"][0]["original_name"] == "problem.pdf"


def test_high_accuracy_deposit_uses_file_count(app):
    client = TestClient(app)
    login(client)

    response = client.post(
        "/jobs",
        data={"accuracy_mode": "high"},
        files=[("files", ("paper.pdf", BytesIO(b"%PDF-1.4\n%fake"), "application/pdf"))],
    )

    assert response.status_code == 200
    assert response.json()["estimated_cost"] == 3.0


def test_jobs_page_contains_readable_chinese_text(app):
    client = TestClient(app)
    login(client)

    response = client.get("/jobs")

    assert response.status_code == 200
    assert "form" in response.text
    assert "job-detail" in response.text
    assert "bottom-nav" in response.text
    assert "mobile-job-list" in response.text
    assert "图片 / PDF" in response.text
    assert "历史/结果" in response.text


def test_reject_more_than_five_files(app):
    client = TestClient(app)
    login(client)
    files = [
        ("files", (f"problem-{index}.png", BytesIO(b"fake-image"), "image/png"))
        for index in range(6)
    ]

    response = client.post("/jobs", files=files)

    assert response.status_code == 400
    assert response.json()["detail"] == "At most 5 files are allowed per job."


def test_reject_unsupported_extension(app):
    client = TestClient(app)
    login(client)

    response = client.post(
        "/jobs",
        files=[("files", ("problem.gif", BytesIO(b"fake-image"), "image/gif"))],
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "Unsupported file type: .gif"


def test_user_can_only_see_own_jobs(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    client.cookies.clear()
    login(client, "teacher2", "teacher2-pass")

    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 404


def test_job_detail_contains_progress_feedback(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    app.state.db.transition_job(job_id, "running", "Preparing uploaded screenshots.")

    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["progress"]["current_step"] == "正在整理上传截图。"
    assert payload["progress"]["percent"] >= 20


def test_job_detail_includes_uploaded_files_and_preview_endpoint(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.jpg", BytesIO(b"fake-image"), "image/jpeg"))],
    )
    job_id = create.json()["job_id"]

    detail = client.get(f"/jobs/{job_id}")
    assert detail.status_code == 200
    files = detail.json()["files"]
    assert files[0]["stored_name"] == "01.jpg"
    assert files[0]["original_name"] == "problem.jpg"

    preview = client.get(files[0]["preview_url"])
    assert preview.status_code == 200
    assert preview.content == b"fake-image"


def test_failed_job_can_be_retried_with_original_uploads(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        data={"accuracy_mode": "high"},
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    app.state.db.update_job_result(job_id, "failed", None, "failed", None, None, None)

    retry = client.post(f"/jobs/{job_id}/retry")

    assert retry.status_code == 200
    new_job_id = retry.json()["job_id"]
    assert new_job_id != job_id
    new_detail = client.get(f"/jobs/{new_job_id}").json()
    assert new_detail["job"]["status"] == "queued"
    assert new_detail["job"]["accuracy_mode"] == "high"
    assert new_detail["files"][0]["stored_name"] == "01.png"
    assert client.get(new_detail["files"][0]["preview_url"]).content == b"fake-image"


def test_job_detail_includes_recent_streamed_events(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    app.state.db.transition_job(job_id, "running", "Reading the diagram.")
    app.state.db.transition_job(job_id, "running", "Running command via Codex.")

    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["events"][-2]["message"] == "正在读取图形信息。"
    assert payload["events"][-1]["message"] == "Codex 正在运行命令。"


def test_job_detail_collapses_duplicate_completion_events(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    app.state.db.update_job_result(job_id, "succeeded", "done", None, "answer.pdf", None, None)
    app.state.db.update_job_result(job_id, "succeeded", "done", None, "answer.pdf", None, None)
    app.state.db.update_job_result(job_id, "succeeded", "done", None, "answer.pdf", None, None)

    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 200
    messages = [event["message"] for event in response.json()["events"]]
    assert messages.count("PDF 已生成。") == 1


def test_job_detail_smooth_progress_and_timing_breakdown(app, monkeypatch):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    create = client.post(
        "/jobs",
        files=[("files", ("problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    job_id = create.json()["job_id"]
    db = app.state.db

    with db._connect() as connection:
        connection.execute(
            """
            UPDATE jobs
            SET started_at = ?, updated_at = ?, status = 'running'
            WHERE id = ?
            """,
            ("2026-05-08T08:00:10+00:00", "2026-05-08T08:02:10+00:00", job_id),
        )
        connection.execute("DELETE FROM job_events WHERE job_id = ?", (job_id,))
        connection.executemany(
            """
            INSERT INTO job_events (id, job_id, event_type, message, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                ("evt-1", job_id, "queued", "Job queued.", "2026-05-08T08:00:00+00:00"),
                (
                    "evt-2",
                    job_id,
                    "running",
                    "Preparing uploaded screenshots.",
                    "2026-05-08T08:00:10+00:00",
                ),
                (
                    "evt-3",
                    job_id,
                    "running",
                    "Model is solving the problem.",
                    "2026-05-08T08:00:40+00:00",
                ),
            ],
        )
        connection.commit()

    monkeypatch.setattr(
        main_module,
        "utc_now",
        lambda: datetime(2026, 5, 8, 8, 2, 10, tzinfo=timezone.utc),
    )
    response = client.get(f"/jobs/{job_id}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["progress"]["current_step"] == "模型正在解题。"
    assert 75 <= payload["progress"]["percent"] <= 90
    assert payload["timing"]["queued_seconds"] == 10
    assert payload["timing"]["running_seconds"] == 120
    assert payload["timing"]["total_seconds"] == 130
    assert payload["timing"]["queued_label"]
    assert payload["timing"]["running_label"]
    assert payload["timing"]["stages"][0]["stage"] == "queued"
    assert payload["timing"]["timeline"][0]["label"] == "排队中"
    assert payload["timing"]["timeline"][1]["label"] == "整理截图"
    assert payload["timing"]["timeline"][2]["label"] == "启动模型"
    assert payload["timing"]["timeline"][3]["label"] == "解题中"
    assert payload["timing"]["timeline"][4]["label"] == "检查 PDF"
    assert any(stage["stage"] == "solving" for stage in payload["timing"]["stages"])
    assert [item["stage"] for item in payload["timing"]["timeline"]] == [
        "queued",
        "preparing",
        "starting_model",
        "solving",
        "checking_pdf",
    ]
    assert [item["state"] for item in payload["timing"]["timeline"]] == [
        "done",
        "done",
        "done",
        "active",
        "todo",
    ]
    assert payload["timing"]["timeline"][3]["duration_label"] == "1m 30s"
    assert payload["timing"]["timeline"][4]["duration_label"] is None


def test_login_and_logout_create_auth_audit_events(app):
    client = TestClient(app)

    login(client, "teacher2", "teacher2-pass")
    logout = client.post("/logout", follow_redirects=False)

    assert logout.status_code == 303
    events = app.state.db.list_auth_events(limit=10)
    assert [event["event_type"] for event in events[:2]] == ["logout", "login"]
    assert all(event["username"] == "teacher2" for event in events[:2])


def test_admin_monitor_returns_online_users_auth_history_and_queue_summary(app):
    client = TestClient(app)

    login(client, "admin", "admin-pass")
    client.post(
        "/jobs",
        files=[("files", ("admin-problem.png", BytesIO(b"fake-image"), "image/png"))],
    )

    second_client = TestClient(app)
    login(second_client, "teacher2", "teacher2-pass")
    second_create = second_client.post(
        "/jobs",
        files=[("files", ("teacher2-problem.png", BytesIO(b"fake-image"), "image/png"))],
    )
    second_job_id = second_create.json()["job_id"]
    app.state.db.transition_job(second_job_id, "running", "Worker picked up teacher2 job.")

    response = client.get("/admin/monitor")

    assert response.status_code == 200
    payload = response.json()
    assert payload["online_users"]
    assert {user["username"] for user in payload["online_users"]} == {"admin", "teacher2"}
    assert payload["auth_history"]
    assert {event["username"] for event in payload["auth_history"][:2]} <= {"admin", "teacher2"}
    assert payload["task_summary"]["worker_slots"] == 3
    assert len(payload["task_summary"]["running_jobs"]) == 1
    assert len(payload["task_summary"]["queued_jobs"]) == 1
    assert {item["username"] for item in payload["account_summary"]} == {"admin", "teacher2"}


def test_repeated_admin_login_keeps_single_active_session(app):
    client = TestClient(app)

    login(client, "admin", "admin-pass")
    first_sessions = app.state.db.list_active_sessions()
    assert len([item for item in first_sessions if item["username"] == "admin"]) == 1

    client.cookies.clear()
    login(client, "admin", "admin-pass")
    second_sessions = app.state.db.list_active_sessions()

    admin_sessions = [item for item in second_sessions if item["username"] == "admin"]
    assert len(admin_sessions) == 1
    assert admin_sessions[0]["last_seen_at"]


def test_active_sessions_list_deduplicates_existing_same_username_rows(app):
    db = app.state.db
    admin = db.get_user_by_username("admin")
    assert admin is not None

    with db._connect() as connection:
        connection.execute(
            """
            INSERT INTO active_sessions (session_token, user_id, username, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("token-old", admin["id"], "admin", "2026-05-08T06:00:00+00:00", "2026-05-08T06:05:00+00:00"),
        )
        connection.execute(
            """
            INSERT INTO active_sessions (session_token, user_id, username, created_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("token-new", admin["id"], "admin", "2026-05-08T07:00:00+00:00", "2026-05-08T07:05:00+00:00"),
        )
        connection.commit()

    sessions = db.list_active_sessions()

    admin_sessions = [item for item in sessions if item["username"] == "admin"]
    assert len(admin_sessions) == 1
    assert admin_sessions[0]["session_token"] == "token-new"


def test_non_admin_cannot_access_monitor(app):
    client = TestClient(app)
    login(client, "teacher2", "teacher2-pass")

    response = client.get("/admin/monitor")

    assert response.status_code == 403


def test_admin_page_available_to_admin(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")

    response = client.get("/admin")

    assert response.status_code == 200
    assert "管理后台" in response.text


def test_admin_can_update_model_settings(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")

    response = client.post(
        "/admin/settings/model",
        json={"codex_model": "gpt-5.5", "codex_reasoning_effort": "medium"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["codex_model"] == "gpt-5.5"
    assert payload["codex_reasoning_effort"] == "medium"
    assert app.state.admin_settings.get()["codex_model"] == "gpt-5.5"
    assert app.state.admin_settings.get()["codex_reasoning_effort"] == "medium"


def test_admin_can_create_disable_enable_and_reset_user(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")

    create = client.post(
        "/admin/users",
        json={"username": "teacher4", "password": "teacher4-pass", "is_admin": False},
    )
    assert create.status_code == 200
    user_id = create.json()["id"]

    client.cookies.clear()
    login(client, "teacher4", "teacher4-pass")

    client.cookies.clear()
    login(client, "admin", "admin-pass")
    disable = client.post(f"/admin/users/{user_id}/disable")
    assert disable.status_code == 200

    client.cookies.clear()
    response = client.post(
        "/login",
        data={"username": "teacher4", "password": "teacher4-pass"},
        follow_redirects=False,
    )
    assert response.status_code == 401

    client.cookies.clear()
    login(client, "admin", "admin-pass")
    assert client.post(f"/admin/users/{user_id}/enable").status_code == 200
    assert client.post(f"/admin/users/{user_id}/password", json={"password": "new-pass-123"}).status_code == 200

    client.cookies.clear()
    login(client, "teacher4", "new-pass-123")


def test_admin_cannot_disable_self(app):
    client = TestClient(app)
    login(client, "admin", "admin-pass")
    admin = app.state.db.get_user_by_username("admin")

    response = client.post(f"/admin/users/{admin['id']}/disable")

    assert response.status_code == 400
