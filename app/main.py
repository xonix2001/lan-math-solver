from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import zipfile
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from statistics import median
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.admin_settings import AdminSettingsStore
from app.config import Settings
from app.db import Database
from app.queue import QueueManager
from app.worker import CodexWorker, apply_worker_result

PROGRESS_BY_STATUS = {
    "queued": 10,
    "running": 60,
    "succeeded": 100,
    "failed": 100,
    "timed_out": 100,
}

PATH_PATTERN = re.compile(r"([A-Za-z]:\\|/[A-Za-z0-9._-]+/)")
STAGE_SPECS = {
    "queued": {"label": "排队中", "start": 8, "end": 16, "target_seconds": 30},
    "preparing": {"label": "整理截图", "start": 20, "end": 34, "target_seconds": 20},
    "starting_model": {"label": "启动模型", "start": 34, "end": 46, "target_seconds": 12},
    "solving": {"label": "解题中", "start": 46, "end": 88, "target_seconds": 240},
    "checking_pdf": {"label": "检查 PDF", "start": 88, "end": 97, "target_seconds": 20},
}
TIMELINE_ORDER = ["queued", "preparing", "starting_model", "solving", "checking_pdf"]
PROGRESS_MESSAGE_ZH = {
    "Task created.": "任务已创建。",
    "Task is queued.": "任务排队中。",
    "Job queued.": "任务排队中。",
    "Job started by worker.": "任务已开始处理。",
    "Preparing uploaded screenshots.": "正在整理上传截图。",
    "Starting solving model.": "正在启动解题模型。",
    "Model is solving the problem.": "模型正在解题。",
    "Checking generated PDF output.": "正在检查生成的 PDF。",
    "PDF is ready.": "PDF 已生成。",
    "Job failed.": "任务失败。",
    "Job timed out.": "任务超时。",
    "Task failed.": "任务失败。",
    "Task timed out.": "任务超时。",
    "Task is running.": "任务运行中。",
    "Reading the diagram.": "正在读取图形信息。",
    "Running command via Codex.": "Codex 正在运行命令。",
    "Finished a Codex command.": "Codex 命令已完成。",
    "Codex is reasoning through the problem.": "Codex 正在推理解题。",
    "Codex is drafting the solution.": "Codex 正在整理答案。",
    "Codex is working.": "Codex 正在处理。",
    "Codex finished a reasoning step.": "Codex 已完成一步推理。",
}


class BackgroundOwnerLock:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.owner_pid = os.getpid()
        self.acquired = False

    def acquire(self) -> bool:
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                existing_pid = self._read_pid()
                if existing_pid == self.owner_pid:
                    self.acquired = True
                    return True
                if existing_pid and pid_is_running(existing_pid):
                    return False
                self.path.unlink(missing_ok=True)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(str(self.owner_pid))
            self.acquired = True
            return True
        return False

    def release(self) -> None:
        if not self.acquired:
            return
        if self._read_pid() == self.owner_pid:
            self.path.unlink(missing_ok=True)
        self.acquired = False

    def _read_pid(self) -> int | None:
        if not self.path.exists():
            return None
        try:
            return int(self.path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None


class SessionStore:
    def __init__(self) -> None:
        self._sessions: dict[str, str] = {}

    def create(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        self._sessions[token] = user_id
        return token

    def get_user_id(self, token: str | None) -> str | None:
        if not token:
            return None
        return self._sessions.get(token)

    def clear(self, token: str | None) -> None:
        if token:
            self._sessions.pop(token, None)


class ModelSettingsPayload(BaseModel):
    codex_model: str
    codex_reasoning_effort: str


def sanitize_progress_message(status: str, message: str) -> str:
    if status == "queued":
        return "任务排队中。"
    if status == "succeeded":
        return "PDF 已生成。"
    if status == "failed":
        return "任务失败。"
    if status == "timed_out":
        return "任务超时。"
    if PATH_PATTERN.search(message) or "](" in message:
        return "任务运行中。"
    return PROGRESS_MESSAGE_ZH.get(message, message)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def seconds_between(start: datetime | None, end: datetime | None) -> int:
    if start is None or end is None:
        return 0
    return max(0, int((end - start).total_seconds()))


def format_duration(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds}s"
    minutes, remain = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {remain}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m {remain}s"


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            result = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        for row in csv.reader(result.stdout.splitlines()):
            if len(row) >= 2 and row[1].strip() == str(pid):
                return True
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def infer_stage(message: str, status: str) -> str:
    normalized = (message or "").lower()
    if status == "queued" or "queue" in normalized or "排队" in message:
        return "queued"
    if "prepar" in normalized or "整理" in message or "截图" in message:
        return "preparing"
    if (
        "starting solving model" in normalized
        or "started solving model" in normalized
        or "starting solving" in normalized
        or "启动" in message
    ):
        return "starting_model"
    if "solving the problem" in normalized or "analy" in normalized or "解题" in message or "推理" in message:
        return "solving"
    if "pdf" in normalized or "output" in normalized or "checking generated" in normalized or "检查" in message:
        return "checking_pdf"
    return "solving" if status == "running" else "queued"


def estimate_running_target_seconds(db: Database) -> int:
    samples: list[tuple[datetime, int]] = []
    for job in db.list_all_jobs():
        if job["status"] != "succeeded":
            continue
        started_at = parse_timestamp(job["started_at"])
        finished_at = parse_timestamp(job["finished_at"])
        duration = seconds_between(started_at, finished_at)
        if duration > 0 and finished_at is not None:
            samples.append((finished_at, duration))
    if not samples:
        return 120
    recent_durations = [duration for _, duration in sorted(samples, key=lambda item: item[0], reverse=True)[:8]]
    return int(clamp(float(median(recent_durations)), 90, 360))


def build_timing(db: Database, job: dict, now: datetime | None = None) -> dict:
    reference_now = now or utc_now()
    events = db.list_job_events(job["id"])
    latest_event = db.latest_job_event(job["id"])
    created_at = parse_timestamp(job["created_at"])
    started_at = parse_timestamp(job["started_at"])
    finished_at = parse_timestamp(job["finished_at"])
    active_end = finished_at or reference_now
    total_end = finished_at or reference_now
    queued_started_at = created_at
    if events:
        first_event_time = parse_timestamp(events[0]["created_at"])
        if first_event_time is not None:
            queued_started_at = first_event_time
    total_started_at = queued_started_at or created_at
    total_seconds = seconds_between(total_started_at, total_end)
    queued_seconds = seconds_between(queued_started_at, started_at or total_end)
    running_seconds = seconds_between(started_at, active_end) if started_at else 0

    stages: list[dict] = []
    for index, event in enumerate(events):
        stage = infer_stage(event["message"], event["event_type"])
        started = parse_timestamp(event["created_at"])
        if stage not in STAGE_SPECS or started is None:
            continue
        if index + 1 < len(events):
            ended = parse_timestamp(events[index + 1]["created_at"])
        else:
            ended = active_end
        duration_seconds = seconds_between(started, ended)
        if stages and stages[-1]["stage"] == stage:
            stages[-1]["duration_seconds"] += duration_seconds
            stages[-1]["duration_label"] = format_duration(stages[-1]["duration_seconds"])
            stages[-1]["ended_at"] = ended.isoformat() if ended else None
            continue
        stages.append(
            {
                "stage": stage,
                "label": STAGE_SPECS[stage]["label"],
                "started_at": started.isoformat(),
                "ended_at": ended.isoformat() if ended else None,
                "duration_seconds": duration_seconds,
                "duration_label": format_duration(duration_seconds),
            }
        )

    current_stage = infer_stage(
        sanitize_progress_message(job["status"], latest_event["message"])
        if latest_event
        else "Task created.",
        job["status"],
    )

    timeline: list[dict] = []
    aggregated_stages = {item["stage"]: item for item in stages}
    current_index = TIMELINE_ORDER.index(current_stage) if current_stage in TIMELINE_ORDER else 0
    for index, stage_key in enumerate(TIMELINE_ORDER):
        stage_details = aggregated_stages.get(stage_key)
        if job["status"] == "succeeded":
            state = "done"
        elif job["status"] in {"failed", "timed_out"} and index == current_index:
            state = "active"
        elif index < current_index:
            state = "done"
        elif index == current_index:
            state = "active"
        else:
            state = "todo"
        timeline.append(
            {
                "stage": stage_key,
                "label": STAGE_SPECS[stage_key]["label"],
                "state": state,
                "duration_seconds": stage_details["duration_seconds"] if stage_details else None,
                "duration_label": stage_details["duration_label"] if stage_details else None,
            }
        )

    return {
        "total_seconds": total_seconds,
        "queued_seconds": queued_seconds,
        "running_seconds": running_seconds,
        "total_label": format_duration(total_seconds),
        "queued_label": format_duration(queued_seconds),
        "running_label": format_duration(running_seconds),
        "stages": stages,
        "timeline": timeline,
    }


def build_progress(db: Database, job: dict) -> dict:
    latest_event = db.latest_job_event(job["id"])
    raw_step = latest_event["message"] if latest_event else "Task created."
    current_step = sanitize_progress_message(job["status"], raw_step)
    percent = PROGRESS_BY_STATUS.get(job["status"], 0)
    if job["status"] == "running":
        stage = infer_stage(current_step, job["status"])
        observed_at = utc_now()
        if stage == "solving":
            running_started_at = parse_timestamp(job["started_at"])
            running_elapsed = seconds_between(running_started_at, observed_at)
            running_target = estimate_running_target_seconds(db)
            linear_ratio = clamp(running_elapsed / running_target, 0.0, 0.97)
            eased_ratio = 1 - (1 - linear_ratio) ** 2
            running_start = STAGE_SPECS["preparing"]["start"]
            running_end = STAGE_SPECS["checking_pdf"]["start"]
            percent = int(running_start + (running_end - running_start) * eased_ratio)
        else:
            stage_spec = STAGE_SPECS.get(stage, STAGE_SPECS["solving"])
            stage_started_at = parse_timestamp(latest_event["created_at"]) if latest_event else parse_timestamp(job["started_at"])
            elapsed_seconds = seconds_between(stage_started_at, observed_at)
            span = stage_spec["end"] - stage_spec["start"]
            ratio = min(0.98, elapsed_seconds / stage_spec["target_seconds"]) if stage_spec["target_seconds"] else 0.98
            percent = max(stage_spec["start"], min(stage_spec["end"], int(stage_spec["start"] + span * ratio)))
    return {
        "current_step": current_step,
        "percent": percent,
        "status_label": job["status"],
    }


def serialize_job_event(event: dict) -> dict:
    message = sanitize_progress_message(event["event_type"], event["message"])
    return {
        "event_type": event["event_type"],
        "message": message,
        "created_at": event["created_at"],
        "stage": infer_stage(message, event["event_type"]),
    }


def serialize_job_events(events: list[dict], limit: int = 20) -> list[dict]:
    serialized: list[dict] = []
    last_key: tuple[str, str] | None = None
    for event in events:
        item = serialize_job_event(event)
        key = (item["event_type"], item["message"])
        if key == last_key:
            continue
        serialized.append(item)
        last_key = key
    return serialized[-limit:]


def serialize_job_for_client(job: dict) -> dict:
    return {
        "id": job["id"],
        "title": job.get("title") or "",
        "status": job["status"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "accuracy_mode": job.get("accuracy_mode", "standard"),
        "estimated_cost": job.get("estimated_cost", 0),
        "final_cost": job.get("final_cost"),
        "billing_status": job.get("billing_status", "none"),
        "has_pdf": bool(job["status"] == "succeeded" and job["pdf_path"]),
    }


def display_job_title(job: dict) -> str:
    title = str(job.get("title") or "").strip()
    if title:
        return title
    short_id = re.sub(r"[^a-zA-Z0-9]", "", str(job.get("id") or ""))[:8].upper() or "UNKNOWN"
    return f"数学解析 #{short_id}"


def format_job_created_at(value: str | None) -> str:
    parsed = parse_timestamp(value)
    if parsed is None:
        return value or ""
    return parsed.strftime("%m/%d %H:%M")


def serialize_monitor_job(job: dict, db: Database) -> dict:
    user = db.get_user_by_id(job["user_id"])
    return {
        "id": job["id"],
        "username": user["username"] if user else "unknown",
        "status": job["status"],
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "finished_at": job["finished_at"],
        "progress": build_progress(db, job),
        "timing": build_timing(db, job),
    }


def build_account_summary(db: Database, jobs: list[dict]) -> list[dict]:
    summary: dict[str, dict] = {}
    for job in jobs:
        user = db.get_user_by_id(job["user_id"])
        username = user["username"] if user else "unknown"
        counts = summary.setdefault(
            username,
            {
                "username": username,
                "queued": 0,
                "running": 0,
                "succeeded": 0,
                "failed": 0,
                "timed_out": 0,
                "total": 0,
            },
        )
        counts["total"] += 1
        counts[job["status"]] = counts.get(job["status"], 0) + 1
    return sorted(summary.values(), key=lambda item: item["username"])


async def scheduler_loop(app: FastAPI) -> None:
    settings = app.state.settings
    while True:
        jobs = app.state.queue.claim_available_jobs()
        if jobs:
            for job in jobs:
                task = asyncio.create_task(run_job(app, job["id"]))
                app.state.running_tasks.add(task)
                task.add_done_callback(app.state.running_tasks.discard)
        await asyncio.sleep(settings.POLL_INTERVAL_SECONDS)


async def run_job(app: FastAPI, job_id: str) -> None:
    db: Database = app.state.db
    queue: QueueManager = app.state.queue
    worker: CodexWorker = app.state.worker
    job = db.get_job(job_id)
    job_dir = queue.ensure_job_dirs(job_id)
    upload_dir = job_dir / "uploads"
    image_paths = sorted(path for path in upload_dir.iterdir() if path.is_file())
    result = await worker.run(
        job_dir,
        image_paths,
        accuracy_mode=job.get("accuracy_mode", "standard"),
        progress_callback=lambda message: db.transition_job(job_id, "running", message),
    )
    apply_worker_result(db, job_id, result)


def create_app(overrides: dict | None = None) -> FastAPI:
    settings = Settings(overrides)
    settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings.TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    settings.STATIC_DIR.mkdir(parents=True, exist_ok=True)
    db = Database(settings.DATABASE_PATH, seed_user_credits=getattr(settings, "INITIAL_USER_CREDITS", 0.0))
    queue = QueueManager(db, settings.DATA_DIR, settings.WORKER_SLOTS)
    admin_settings = AdminSettingsStore(settings.ADMIN_SETTINGS_PATH, settings)
    worker = CodexWorker(settings, admin_settings)
    sessions = SessionStore()
    templates = Jinja2Templates(directory=str(settings.TEMPLATES_DIR))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler_task = None
        owner_lock = None
        if not settings.TESTING:
            owner_lock = BackgroundOwnerLock(settings.DATA_DIR / "server.owner.pid")
            if owner_lock.acquire():
                app.state.recovered_jobs = queue.recover_interrupted_jobs()
                scheduler_task = asyncio.create_task(scheduler_loop(app))
            else:
                app.state.recovered_jobs = 0
        try:
            yield
        finally:
            if scheduler_task:
                scheduler_task.cancel()
                try:
                    await scheduler_task
                except asyncio.CancelledError:
                    pass
            if owner_lock is not None:
                owner_lock.release()

    app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=str(settings.STATIC_DIR)), name="static")
    app.state.settings = settings
    app.state.db = db
    app.state.queue = queue
    app.state.worker = worker
    app.state.admin_settings = admin_settings
    app.state.sessions = sessions
    app.state.templates = templates
    app.state.running_tasks = set()

    def request_scheme(request: Request) -> str:
        cf_visitor = request.headers.get("cf-visitor")
        if cf_visitor:
            try:
                scheme = json.loads(cf_visitor).get("scheme")
            except json.JSONDecodeError:
                scheme = None
            if scheme:
                return str(scheme)
        forwarded = request.headers.get("x-forwarded-proto")
        if forwarded:
            return forwarded.split(",", 1)[0].strip()
        return request.url.scheme

    @app.middleware("http")
    async def https_middleware(request: Request, call_next):
        if settings.PUBLIC_HTTPS and settings.FORCE_HTTPS_REDIRECT and request_scheme(request) != "https":
            url = request.url.replace(scheme="https")
            return RedirectResponse(str(url), status_code=308)
        response = await call_next(request)
        if settings.PUBLIC_HTTPS:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    def current_user(request: Request):
        token = request.cookies.get("session_token")
        user_id = app.state.sessions.get_user_id(token)
        if not user_id:
            return None
        if token:
            app.state.db.touch_active_session(token)
        return app.state.db.get_user_by_id(user_id)

    def require_user(request: Request):
        user = current_user(request)
        if not user:
            raise HTTPException(status_code=303, headers={"Location": "/login"})
        return user

    def require_admin(request: Request):
        user = require_user(request)
        if not user.get("is_admin"):
            raise HTTPException(status_code=403, detail="Admin only.")
        return user

    @app.get("/", response_class=HTMLResponse)
    async def home(request: Request):
        user = current_user(request)
        if not user:
            return RedirectResponse("/login", status_code=303)
        return RedirectResponse("/jobs", status_code=303)

    @app.get("/health")
    async def health():
        return {
            "status": "ok",
            "worker_slots": app.state.settings.WORKER_SLOTS,
            "codex_enabled": app.state.settings.CODEX_ENABLED,
            **app.state.admin_settings.get(),
        }

    @app.get("/register", response_class=HTMLResponse)
    async def register_page(request: Request):
        return templates.TemplateResponse(request, "register.html", {"request": request, "error": None})

    @app.post("/register")
    async def register(
        request: Request,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
    ):
        if len(password) < 6:
            return templates.TemplateResponse(
                request,
                "register.html",
                {"request": request, "error": "Password must be at least 6 characters."},
                status_code=400,
            )
        try:
            user_id = app.state.db.create_user(username, password)
        except Exception:
            return templates.TemplateResponse(
                request,
                "register.html",
                {"request": request, "error": "Username is unavailable."},
                status_code=400,
            )
        token = app.state.sessions.create(user_id)
        app.state.db.record_auth_event(username, "login", token)
        app.state.db.upsert_active_session(token, user_id, username)
        response = RedirectResponse("/jobs", status_code=303)
        response.set_cookie("session_token", token, httponly=True, samesite="lax")
        return response

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return templates.TemplateResponse(
            request,
            "login.html",
            {"request": request, "error": None},
        )

    @app.post("/login")
    async def login(
        request: Request,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
    ):
        user = app.state.db.verify_user(username, password)
        if not user:
            return templates.TemplateResponse(
                request,
                "login.html",
                {"request": request, "error": "Invalid username or password."},
                status_code=401,
            )
        token = app.state.sessions.create(user["id"])
        app.state.db.record_auth_event(username, "login", token)
        app.state.db.upsert_active_session(token, user["id"], username)
        response = RedirectResponse("/jobs", status_code=303)
        response.set_cookie("session_token", token, httponly=True, samesite="lax")
        return response

    @app.post("/logout")
    async def logout(request: Request):
        token = request.cookies.get("session_token")
        user = current_user(request)
        if user:
            app.state.db.record_auth_event(user["username"], "logout", token)
        app.state.db.remove_active_session(token)
        app.state.sessions.clear(token)
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie("session_token")
        return response

    @app.get("/jobs", response_class=HTMLResponse)
    async def jobs_page(request: Request, user=Depends(require_user)):
        jobs = [
            {**job, "display_title": display_job_title(job), "display_created_at": format_job_created_at(job["created_at"])}
            for job in app.state.db.list_jobs_for_user(user["id"])
        ]
        return templates.TemplateResponse(
            request,
            "jobs.html",
            {"request": request, "jobs": jobs, "user": user},
        )

    @app.get("/credits", response_class=HTMLResponse)
    async def credits_page(request: Request, user=Depends(require_user)):
        credits = app.state.db.list_credit_transactions(user["id"])
        return templates.TemplateResponse(
            request,
            "credits.html",
            {"request": request, "user": user, "credits": credits},
        )

    @app.get("/api/jobs")
    async def list_jobs_api(user=Depends(require_user)):
        jobs = app.state.db.list_jobs_for_user(user["id"])
        return JSONResponse(
            [{**serialize_job_for_client(job), "progress": build_progress(app.state.db, job)} for job in jobs]
        )

    @app.get("/admin/monitor")
    async def admin_monitor(user=Depends(require_admin)):
        jobs = app.state.db.list_all_jobs()
        running_jobs = [serialize_monitor_job(job, app.state.db) for job in jobs if job["status"] == "running"]
        queued_jobs = [serialize_monitor_job(job, app.state.db) for job in jobs if job["status"] == "queued"]
        return {
            "model_settings": app.state.admin_settings.get(),
            "online_users": app.state.db.list_active_sessions(),
            "auth_history": app.state.db.list_auth_events(limit=20),
            "task_summary": {
                "running_jobs": running_jobs,
                "queued_jobs": queued_jobs,
                "worker_slots": app.state.settings.WORKER_SLOTS,
                "running_task_count": len(app.state.running_tasks),
                "codex_enabled": app.state.settings.CODEX_ENABLED,
            },
            "account_summary": build_account_summary(app.state.db, jobs),
        }

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request, user=Depends(require_admin)):
        return templates.TemplateResponse(request, "admin.html", {"request": request, "user": user})

    @app.get("/admin/users")
    async def admin_users(user=Depends(require_admin)):
        return app.state.db.list_users()

    @app.post("/admin/users")
    async def admin_create_user(payload: dict, user=Depends(require_admin)):
        user_id = app.state.db.create_user(
            str(payload.get("username", "")),
            str(payload.get("password", "")),
            bool(payload.get("is_admin", False)),
        )
        return app.state.db.get_user_by_id(user_id)

    @app.post("/admin/users/{user_id}/disable")
    async def admin_disable_user(user_id: str, user=Depends(require_admin)):
        if user_id == user["id"]:
            raise HTTPException(status_code=400, detail="Cannot disable yourself.")
        if not app.state.db.set_user_active(user_id, False):
            raise HTTPException(status_code=404, detail="User not found.")
        return {"ok": True}

    @app.post("/admin/users/{user_id}/enable")
    async def admin_enable_user(user_id: str, user=Depends(require_admin)):
        if not app.state.db.set_user_active(user_id, True):
            raise HTTPException(status_code=404, detail="User not found.")
        return {"ok": True}

    @app.post("/admin/users/{user_id}/password")
    async def admin_reset_password(user_id: str, payload: dict, user=Depends(require_admin)):
        if not app.state.db.update_user_password(user_id, str(payload.get("password", ""))):
            raise HTTPException(status_code=404, detail="User not found.")
        return {"ok": True}

    @app.post("/admin/users/{user_id}/recharge")
    async def admin_recharge_user(user_id: str, payload: dict, user=Depends(require_admin)):
        try:
            balance = app.state.db.add_user_credits(user_id, float(payload.get("amount", 0)), str(payload.get("note", "")))
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        if balance is None:
            raise HTTPException(status_code=404, detail="User not found.")
        return {"balance_credits": balance}

    @app.get("/admin/credits")
    async def admin_credits(user=Depends(require_admin)):
        return app.state.db.list_all_credit_transactions()

    @app.get("/api/credits")
    async def user_credits(user=Depends(require_user)):
        return app.state.db.list_credit_transactions(user["id"])

    @app.post("/admin/settings/model")
    async def update_model_settings(payload: ModelSettingsPayload, user=Depends(require_admin)):
        return app.state.admin_settings.update(payload.codex_model, payload.codex_reasoning_effort)

    @app.post("/admin/jobs/cleanup-failed")
    async def cleanup_failed_jobs(user=Depends(require_admin)):
        removed_job_ids = app.state.db.delete_failed_jobs()
        for job_id in removed_job_ids:
            job_dir = app.state.queue.job_dir(job_id)
            if job_dir.exists():
                shutil.rmtree(job_dir, ignore_errors=True)
        return {"removed_count": len(removed_job_ids)}

    @app.post("/jobs")
    async def create_job(
        request: Request,
        accuracy_mode: Annotated[str, Form()] = "standard",
        files: list[UploadFile] = File(...),
        user=Depends(require_user),
    ):
        settings = app.state.settings
        if len(files) > settings.MAX_FILES_PER_JOB:
            raise HTTPException(status_code=400, detail="At most 10 files are allowed per job.")
        if len(files) == 0:
            raise HTTPException(status_code=400, detail="At least one file is required.")

        validated: list[tuple[UploadFile, bytes]] = []
        for upload in files:
            suffix = Path(upload.filename or "").suffix.lower()
            if suffix not in settings.ALLOWED_EXTENSIONS:
                raise HTTPException(status_code=400, detail=f"Unsupported file type: {suffix}")
            content = await upload.read()
            if len(content) > settings.MAX_FILE_SIZE_BYTES:
                raise HTTPException(status_code=400, detail=f"File too large: {upload.filename}")
            validated.append((upload, content))

        mode = accuracy_mode if accuracy_mode in {"standard", "high"} else "standard"
        estimated_cost = float(len(validated) * (3 if mode == "high" else 1))
        try:
            job_id = app.state.db.create_job(
                user_id=user["id"],
                original_filenames=[upload.filename or "upload" for upload, _ in validated],
                accuracy_mode=mode,
                estimated_cost=0.0,
            )
        except ValueError as error:
            if str(error) == "Positive credits are required to submit tasks.":
                raise HTTPException(status_code=402, detail=str(error)) from error
            raise
        job_dir = app.state.queue.ensure_job_dirs(job_id)
        for index, (upload, content) in enumerate(validated, start=1):
            suffix = Path(upload.filename or "").suffix.lower()
            stored_name = f"{index:02d}{suffix}"
            target = job_dir / "uploads" / stored_name
            target.write_bytes(content)
            app.state.db.add_job_file(job_id, stored_name, upload.filename or stored_name)
        return {
            "job_id": job_id,
            "title": job_id,
            "status": "queued",
            "estimated_cost": 0.0,
            "balance_credits": app.state.db.get_user_by_id(user["id"])["balance_credits"],
            "queue_position": app.state.db.queued_job_position(job_id),
        }

    @app.get("/jobs/{job_id}")
    async def job_detail(job_id: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        return {
            "job": serialize_job_for_client(job),
            "files": [
                {
                    **file,
                    "preview_url": f"/jobs/{job_id}/files/{file['stored_name']}",
                }
                for file in app.state.db.list_job_files(job_id)
            ],
            "progress": build_progress(app.state.db, job),
            "timing": build_timing(app.state.db, job),
            "events": serialize_job_events(app.state.db.list_job_events(job_id)),
            "queue_position": app.state.db.queued_job_position(job_id),
        }

    @app.get("/jobs/{job_id}/files/{stored_name}")
    async def preview_upload(job_id: str, stored_name: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        files = app.state.db.list_job_files(job_id)
        if stored_name not in {file["stored_name"] for file in files}:
            raise HTTPException(status_code=404, detail="File not found.")
        return FileResponse(app.state.queue.job_dir(job_id) / "uploads" / stored_name)

    @app.post("/jobs/{job_id}/retry")
    async def retry_job(job_id: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        files = app.state.db.list_job_files(job_id)
        try:
            new_job_id = app.state.db.create_job(
                user_id=user["id"],
                original_filenames=[file["original_name"] for file in files],
                accuracy_mode=job.get("accuracy_mode", "standard"),
                estimated_cost=0.0,
            )
        except ValueError as error:
            if str(error) == "Positive credits are required to submit tasks.":
                raise HTTPException(status_code=402, detail=str(error)) from error
            raise
        old_upload_dir = app.state.queue.job_dir(job_id) / "uploads"
        new_job_dir = app.state.queue.ensure_job_dirs(new_job_id)
        for file in files:
            shutil.copy2(old_upload_dir / file["stored_name"], new_job_dir / "uploads" / file["stored_name"])
            app.state.db.add_job_file(new_job_id, file["stored_name"], file["original_name"])
        return {"job_id": new_job_id, "status": "queued", "queue_position": app.state.db.queued_job_position(new_job_id)}

    @app.get("/jobs/{job_id}/download")
    async def download_job(job_id: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] != "succeeded" or not job["pdf_path"]:
            raise HTTPException(status_code=400, detail="PDF is not ready.")
        return FileResponse(
            job["pdf_path"],
            media_type="application/pdf",
            filename=f"{job_id}.pdf",
        )

    @app.get("/jobs/{job_id}/download-zip")
    async def download_job_zip(job_id: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] != "succeeded" or not job["pdf_path"]:
            raise HTTPException(status_code=400, detail="PDF is not ready.")
        pdf_path = Path(job["pdf_path"])
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, mode="w", compression=zipfile.ZIP_DEFLATED) as zip_file:
            zip_file.write(pdf_path, arcname="answer.pdf")
        return Response(
            archive.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{job_id}.zip"'},
        )

    @app.get("/jobs/{job_id}/preview")
    async def preview_job(job_id: str, user=Depends(require_user)):
        job = app.state.db.get_job_for_user(job_id, user["id"])
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] != "succeeded" or not job["pdf_path"]:
            raise HTTPException(status_code=400, detail="PDF is not ready.")
        return FileResponse(
            job["pdf_path"],
            media_type="application/pdf",
            filename=f"{job_id}.pdf",
            content_disposition_type="inline",
        )

    @app.get("/admin/queue")
    async def admin_queue(user=Depends(require_admin)):
        jobs = app.state.db.list_all_jobs()
        return {
            "running_jobs": [job for job in jobs if job["status"] == "running"],
            "queued_jobs": [job for job in jobs if job["status"] == "queued"],
            "worker_slots": app.state.settings.WORKER_SLOTS,
            "running_task_count": len(app.state.running_tasks),
            "codex_enabled": app.state.settings.CODEX_ENABLED,
        }

    return app


app = create_app()
