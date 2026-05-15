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


DEV_DEFAULT_USERS = [
    ("admin", "admin-pass"),
    ("teacher2", "teacher2-pass"),
    ("teacher3", "teacher3-pass"),
]


class Database:
    def __init__(
        self,
        db_path: Path,
        initial_admin_username: str = "admin",
        initial_admin_password: str | None = None,
        seed_dev_users: bool = True,
        seed_user_credits: float = 0.0,
    ) -> None:
        self.db_path = Path(db_path)
        self.initial_admin_username = initial_admin_username
        self.initial_admin_password = initial_admin_password
        self.seed_dev_users = seed_dev_users
        self.seed_user_credits = seed_user_credits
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
                    created_at TEXT NOT NULL,
                    is_admin INTEGER NOT NULL DEFAULT 0,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    balance_credits REAL NOT NULL DEFAULT 0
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
                    accuracy_mode TEXT NOT NULL DEFAULT 'standard',
                    title TEXT,
                    estimated_cost REAL NOT NULL DEFAULT 0,
                    final_cost REAL,
                    billing_status TEXT NOT NULL DEFAULT 'none',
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

                CREATE TABLE IF NOT EXISTS credit_transactions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    job_id TEXT,
                    amount REAL NOT NULL,
                    balance_after REAL NOT NULL,
                    transaction_type TEXT NOT NULL,
                    note TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(user_id) REFERENCES users(id),
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );
                """
            )
            self._ensure_user_columns(connection)
            self._ensure_job_columns(connection)
            if self.seed_dev_users:
                for username, password in DEV_DEFAULT_USERS:
                    connection.execute(
                        """
                        INSERT OR IGNORE INTO users (
                            id, username, password_hash, created_at, is_admin, is_active, balance_credits
                        )
                        VALUES (?, ?, ?, ?, ?, 1, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            username,
                            pwd_context.hash(password),
                            utcnow(),
                            1 if username == "admin" else 0,
                            self.seed_user_credits,
                        ),
                    )
            if self.initial_admin_password:
                connection.execute(
                    """
                    INSERT INTO users (
                        id, username, password_hash, created_at, is_admin, is_active
                    )
                    VALUES (?, ?, ?, ?, 1, 1)
                    ON CONFLICT(username) DO UPDATE SET
                        password_hash = excluded.password_hash,
                        is_admin = 1,
                        is_active = 1
                    """,
                    (
                        str(uuid.uuid4()),
                        self.initial_admin_username,
                        pwd_context.hash(self.initial_admin_password),
                        utcnow(),
                    ),
                )
            connection.execute("UPDATE users SET is_admin = 1 WHERE username = 'admin'")
            connection.commit()

    def _ensure_user_columns(self, connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(users)").fetchall()}
        if "is_admin" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        if "is_active" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
        if "balance_credits" not in columns:
            connection.execute("ALTER TABLE users ADD COLUMN balance_credits REAL NOT NULL DEFAULT 0")

    def _ensure_job_columns(self, connection: sqlite3.Connection) -> None:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(jobs)").fetchall()}
        if "accuracy_mode" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN accuracy_mode TEXT NOT NULL DEFAULT 'standard'")
        if "title" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN title TEXT")
        if "estimated_cost" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN estimated_cost REAL NOT NULL DEFAULT 0")
        if "final_cost" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN final_cost REAL")
        if "billing_status" not in columns:
            connection.execute("ALTER TABLE jobs ADD COLUMN billing_status TEXT NOT NULL DEFAULT 'none'")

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
        if not user.get("is_active", 1):
            return None
        return user if pwd_context.verify(password, user["password_hash"]) else None

    def list_users(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, username, created_at, is_admin, is_active, balance_credits
                FROM users
                ORDER BY is_admin DESC, username ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def create_user(
        self,
        username: str,
        password: str,
        is_admin: bool = False,
        initial_credits: float = 0.0,
    ) -> str:
        user_id = uuid.uuid4().hex
        now = utcnow()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO users (
                    id, username, password_hash, created_at, is_admin, is_active, balance_credits
                )
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (user_id, username, pwd_context.hash(password), now, 1 if is_admin else 0, initial_credits),
            )
            if initial_credits:
                connection.execute(
                    """
                    INSERT INTO credit_transactions (
                        id, user_id, job_id, amount, balance_after, transaction_type, note, created_at
                    )
                    VALUES (?, ?, NULL, ?, ?, 'grant', ?, ?)
                    """,
                    (uuid.uuid4().hex, user_id, initial_credits, initial_credits, "Initial credits", now),
                )
            connection.commit()
        return user_id

    def update_user_password(self, user_id: str, password: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET password_hash = ? WHERE id = ?",
                (pwd_context.hash(password), user_id),
            )
            connection.commit()
        return cursor.rowcount > 0

    def set_user_active(self, user_id: str, is_active: bool) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE users SET is_active = ? WHERE id = ?",
                (1 if is_active else 0, user_id),
            )
            if not is_active:
                connection.execute("DELETE FROM active_sessions WHERE user_id = ?", (user_id,))
            connection.commit()
        return cursor.rowcount > 0

    def add_user_credits(self, user_id: str, amount: float, note: str = "Admin recharge") -> float | None:
        if amount <= 0:
            raise ValueError("Amount must be positive.")
        now = utcnow()
        with self._connect() as connection:
            row = connection.execute("SELECT balance_credits FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                return None
            balance = float(row["balance_credits"]) + amount
            connection.execute("UPDATE users SET balance_credits = ? WHERE id = ?", (balance, user_id))
            connection.execute(
                """
                INSERT INTO credit_transactions (
                    id, user_id, job_id, amount, balance_after, transaction_type, note, created_at
                )
                VALUES (?, ?, NULL, ?, ?, 'recharge', ?, ?)
                """,
                (uuid.uuid4().hex, user_id, amount, balance, note, now),
            )
            connection.commit()
        return balance

    def list_credit_transactions(self, user_id: str, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM credit_transactions
                WHERE user_id = ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_all_credit_transactions(self, limit: int = 80) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    credit_transactions.*,
                    users.username AS username
                FROM credit_transactions
                LEFT JOIN users ON users.id = credit_transactions.user_id
                ORDER BY credit_transactions.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def create_job(
        self,
        user_id: str,
        original_filenames: list[str],
        accuracy_mode: str = "standard",
        estimated_cost: float = 0.0,
        title: str | None = None,
    ) -> str:
        job_id = uuid.uuid4().hex
        now = utcnow()
        mode = accuracy_mode if accuracy_mode in {"standard", "high"} else "standard"
        with self._connect() as connection:
            billing_status = "charged" if estimated_cost > 0 else "none"
            if estimated_cost > 0:
                user = connection.execute("SELECT balance_credits FROM users WHERE id = ?", (user_id,)).fetchone()
                if not user:
                    raise ValueError("User not found.")
                balance = float(user["balance_credits"])
                if balance + 1e-9 < estimated_cost:
                    raise ValueError("Insufficient credits.")
                balance_after = balance - estimated_cost
                connection.execute(
                    "UPDATE users SET balance_credits = ? WHERE id = ?",
                    (balance_after, user_id),
                )
            else:
                balance_after = 0.0
            connection.execute(
                """
                INSERT INTO jobs (
                    id, user_id, status, created_at, updated_at, original_filenames, accuracy_mode,
                    title, estimated_cost, final_cost, billing_status
                ) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    job_id,
                    user_id,
                    now,
                    now,
                    json.dumps(original_filenames, ensure_ascii=False),
                    mode,
                    title,
                    estimated_cost,
                    billing_status,
                ),
            )
            if estimated_cost > 0:
                connection.execute(
                    """
                    INSERT INTO credit_transactions (
                        id, user_id, job_id, amount, balance_after, transaction_type, note, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'charge', ?, ?)
                    """,
                    (
                        uuid.uuid4().hex,
                        user_id,
                        job_id,
                        -estimated_cost,
                        balance_after,
                        "Task charge",
                        now,
                    ),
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

    def list_job_files(self, job_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM job_files
                WHERE job_id = ?
                ORDER BY stored_name ASC
                """,
                (job_id,),
            ).fetchall()
        return [dict(row) for row in rows]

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
        final_cost: float | None = None,
        title: str | None = None,
    ) -> None:
        now = utcnow()
        event_message = {
            "succeeded": "PDF is ready.",
            "failed": "Job failed.",
            "timed_out": "Job timed out.",
        }.get(status, f"Job {status}.")
        with self._connect() as connection:
            job = connection.execute(
                "SELECT user_id, estimated_cost, billing_status FROM jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            connection.execute(
                """
                UPDATE jobs
                SET status = ?, updated_at = ?, finished_at = ?, result_summary = ?, error_message = ?,
                    pdf_path = ?, raw_output_path = ?, log_path = ?,
                    title = COALESCE(?, title)
                WHERE id = ?
                """,
                (status, now, now, summary, error_message, pdf_path, raw_output_path, log_path, title, job_id),
            )
            if job and status in {"failed", "timed_out"} and job["billing_status"] == "charged":
                refund_amount = float(job["estimated_cost"])
                user = connection.execute(
                    "SELECT balance_credits FROM users WHERE id = ?",
                    (job["user_id"],),
                ).fetchone()
                if user and refund_amount > 0:
                    balance_after = float(user["balance_credits"]) + refund_amount
                    connection.execute(
                        "UPDATE users SET balance_credits = ? WHERE id = ?",
                        (balance_after, job["user_id"]),
                    )
                    connection.execute(
                        "UPDATE jobs SET billing_status = 'refunded', final_cost = 0 WHERE id = ?",
                        (job_id,),
                    )
                    connection.execute(
                        """
                        INSERT INTO credit_transactions (
                            id, user_id, job_id, amount, balance_after, transaction_type, note, created_at
                        )
                        VALUES (?, ?, ?, ?, ?, 'refund', ?, ?)
                        """,
                        (
                            uuid.uuid4().hex,
                            job["user_id"],
                            job_id,
                            refund_amount,
                            balance_after,
                            "Task failed refund",
                            now,
                        ),
                    )
            elif job and status == "succeeded" and job["billing_status"] == "charged":
                estimated_cost = float(job["estimated_cost"])
                settled_cost = max(0.0, float(final_cost if final_cost is not None else estimated_cost))
                delta = round(settled_cost - estimated_cost, 2)
                if abs(delta) > 1e-9:
                    user = connection.execute(
                        "SELECT balance_credits FROM users WHERE id = ?",
                        (job["user_id"],),
                    ).fetchone()
                    if user:
                        amount = -delta
                        balance_after = float(user["balance_credits"]) + amount
                        connection.execute(
                            "UPDATE users SET balance_credits = ? WHERE id = ?",
                            (balance_after, job["user_id"]),
                        )
                        connection.execute(
                            """
                            INSERT INTO credit_transactions (
                                id, user_id, job_id, amount, balance_after, transaction_type, note, created_at
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                uuid.uuid4().hex,
                                job["user_id"],
                                job_id,
                                amount,
                                balance_after,
                                "charge" if amount < 0 else "refund",
                                "Task final settlement",
                                now,
                            ),
                        )
                connection.execute(
                    "UPDATE jobs SET billing_status = 'settled', final_cost = ? WHERE id = ?",
                    (settled_cost, job_id),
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
