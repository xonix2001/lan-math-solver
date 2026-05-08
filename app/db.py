from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from passlib.context import CryptContext

pwd_context = CryptContext(schemes=["pbkdf2_sha256"], deprecated="auto")


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_USERS = [
    ("admin", "admin-pass"),
    ("teacher2", "teacher2-pass"),
    ("teacher3", "teacher3-pass"),
]


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    original_filenames TEXT NOT NULL,
                    result_summary TEXT,
                    error_message TEXT,
                    pdf_path TEXT,
                    raw_output_path TEXT,
                    log_path TEXT,
                    FOREIGN KEY(user_id) REFERENCES users(id)
                );

                CREATE TABLE IF NOT EXISTS job_files (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    stored_name TEXT NOT NULL,
                    original_name TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );

                CREATE TABLE IF NOT EXISTS job_events (
                    id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );

                CREATE TABLE IF NOT EXISTS auth_events (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    session_token TEXT,
                    event_type TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS active_sessions (
                    session_token TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    username TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL
                );
                """
            )
            for username, password in DEFAULT_USERS:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO users (id, username, password_hash, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (str(uuid.uuid4()), username, pwd_context.hash(password), utcnow()),
                )
            connection.commit()

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def verify_user(self, username: str, password: str) -> dict[str, Any] | None:
        user = self.get_user_by_username(username)
        if not user:
            return None
        return user if pwd_context.verify(password, user["password_hash"]) else None

    def create_job(self, user_id: str, original_filenames: list[str]) -> str:
        job_id = uuid.uuid4().hex
        now = utcnow()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO jobs (
                    id, user_id, status, created_at, updated_at, original_filenames
                ) VALUES (?, ?, 'queued', ?, ?, ?)
                """,
                (job_id, user_id, now, now, json.dumps(original_filenames, ensure_ascii=False)),
            )
            connection.execute(
                """
                INSERT INTO job_events (id, job_id, event_type, message, created_at)
                VALUES (?, ?, 'queued', 'Job queued.', ?)
                """,
                (uuid.uuid4().hex, job_id, now),
            )
            connection.commit()
        return job_id

    def add_job_file(self, job_id: str, stored_name: str, original_name: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO job_files (id, job_id, stored_name, original_name, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, job_id, stored_name, original_name, utcnow()),
            )
            connection.commit()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None

    def get_job_for_user(self, job_id: str, user_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM jobs WHERE id = ? AND user_id = ?", (job_id, user_id)
            ).fetchone()
        return dict(row) if row else None

    def list_jobs_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE user_id = ? ORDER BY created_at DESC", (user_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def list_job_events(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM job_events WHERE job_id = ? ORDER BY created_at ASC", (job_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def queued_job_position(self, job_id: str) -> int | None:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM jobs WHERE status = 'queued' ORDER BY created_at ASC"
            ).fetchall()
        job_ids = [row["id"] for row in rows]
        return job_ids.index(job_id) + 1 if job_id in job_ids else None

    def count_running_jobs(self) -> int:
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS count FROM jobs WHERE status = 'running'").fetchone()
        return int(row["count"])

    def list_queued_jobs(self, limit: int) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def transition_job(self, job_id: str, status: str, message: str | None = None) -> None:
        now = utcnow()
        finished_at = now if status in {"succeeded", "failed", "timed_out"} else None
        with self._connect() as connection:
            if status == "running":
                connection.execute(
                    """
                    UPDATE jobs
                    SET status = ?, updated_at = ?, started_at = COALESCE(started_at, ?), finished_at = NULL
                    WHERE id = ?
                    """,
                    (status, now, now, job_id),
                )
            elif finished_at:
                connection.execute(
                    "UPDATE jobs SET status = ?, updated_at = ?, finished_at = ? WHERE id = ?",
                    (status, now, finished_at, job_id),
                )
            else:
                connection.execute(
                    "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, job_id),
                )
            connection.execute(
                """
                INSERT INTO job_events (id, job_id, event_type, message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, job_id, status, message or f"Job {status}.", now),
            )
            connection.commit()

    def update_job_result(
        self,
        job_id: str,
        status: str,
        summary: str | None,
        error_message: str | None,
        pdf_path: str | None,
        raw_output_path: str | None,
        log_path: str | None,
    ) -> None:
        now = utcnow()
        event_message = {
            "succeeded": "PDF is ready.",
            "failed": "Job failed.",
            "timed_out": "Job timed out.",
        }.get(status, f"Job {status}.")
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE jobs
                SET status = ?, updated_at = ?, finished_at = ?, result_summary = ?, error_message = ?,
                    pdf_path = ?, raw_output_path = ?, log_path = ?
                WHERE id = ?
                """,
                (status, now, now, summary, error_message, pdf_path, raw_output_path, log_path, job_id),
            )
            connection.execute(
                """
                INSERT INTO job_events (id, job_id, event_type, message, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    uuid.uuid4().hex,
                    job_id,
                    status,
                    event_message,
                    now,
                ),
            )
            connection.commit()

    def delete_failed_jobs(self) -> list[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM jobs WHERE status IN ('failed', 'timed_out')"
            ).fetchall()
            job_ids = [row["id"] for row in rows]
            if not job_ids:
                return []
            placeholders = ",".join("?" for _ in job_ids)
            connection.execute(f"DELETE FROM job_events WHERE job_id IN ({placeholders})", job_ids)
            connection.execute(f"DELETE FROM job_files WHERE job_id IN ({placeholders})", job_ids)
            connection.execute(f"DELETE FROM jobs WHERE id IN ({placeholders})", job_ids)
            connection.commit()
            return job_ids

    def requeue_running_jobs(self) -> int:
        now = utcnow()
        with self._connect() as connection:
            running = connection.execute("SELECT id FROM jobs WHERE status = 'running'").fetchall()
            for row in running:
                connection.execute(
                    "UPDATE jobs SET status = 'queued', updated_at = ?, started_at = NULL WHERE id = ?",
                    (now, row["id"]),
                )
                connection.execute(
                    """
                    INSERT INTO job_events (id, job_id, event_type, message, created_at)
                    VALUES (?, ?, 'queued', 'Recovered interrupted job back to queue.', ?)
                    """,
                    (uuid.uuid4().hex, row["id"], now),
                )
            connection.commit()
        return len(running)

    def list_all_jobs(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def record_auth_event(self, username: str, event_type: str, session_token: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO auth_events (id, username, session_token, event_type, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (uuid.uuid4().hex, username, session_token, event_type, utcnow()),
            )
            connection.commit()

    def list_auth_events(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM auth_events
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def upsert_active_session(self, session_token: str, user_id: str, username: str) -> None:
        now = utcnow()
        with self._connect() as connection:
            connection.execute(
                "DELETE FROM active_sessions WHERE user_id = ? AND session_token <> ?",
                (user_id, session_token),
            )
            connection.execute(
                """
                INSERT INTO active_sessions (session_token, user_id, username, created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(session_token) DO UPDATE SET
                    user_id = excluded.user_id,
                    username = excluded.username,
                    last_seen_at = excluded.last_seen_at
                """,
                (session_token, user_id, username, now, now),
            )
            connection.commit()

    def remove_active_session(self, session_token: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM active_sessions WHERE session_token = ?", (session_token,))
            connection.commit()

    def touch_active_session(self, session_token: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE active_sessions SET last_seen_at = ? WHERE session_token = ?",
                (utcnow(), session_token),
            )
            connection.commit()

    def list_active_sessions(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT session_token, user_id, username, created_at, last_seen_at
                FROM active_sessions
                WHERE session_token IN (
                    SELECT session_token
                    FROM active_sessions AS latest
                    WHERE latest.username = active_sessions.username
                    ORDER BY latest.last_seen_at DESC, latest.created_at DESC
                    LIMIT 1
                )
                ORDER BY last_seen_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def latest_job_event(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM job_events
                WHERE job_id = ?
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (job_id,),
            ).fetchone()
        return dict(row) if row else None
