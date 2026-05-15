# AGENTS.md

## Project Summary

This project is a Windows-first and Linux-deployed high-school math solving website.

Project root:

- `C:\Users\11\Desktop\lan-math-solver`

Core goals:

- After login, a user uploads screenshots or PDFs belonging to the same math problem or exam paper.
- The backend stores the job in SQLite and pushes it into a FIFO queue.
- At most 3 solving jobs run concurrently.
- The backend invokes local Codex through `codex exec`, using an embedded Beijing high-school math PDF prompt derived from the original skill workflow.
- The fixed final artifact is `result/answer.pdf`.
- Users can track job progress in the web UI, preview the PDF, and download the PDF.
- Users have credit balances; jobs are precharged lightly and settled after the final LaTeX reveals the actual problem count.
- A local desktop GUI starts, stops, opens, and monitors the website.

## Current Architecture

Backend:

- Web framework: FastAPI
- Templates: Jinja2
- Frontend interaction: lightweight JavaScript
- Database: SQLite
- Queue/scheduler: in-process scheduler with fixed 3 worker slots

Storage:

- Main database: `data/app.db`
- Admin settings file: `data/admin_settings.json`
- Per-job directory: `data/jobs/<job_id>/`
- Each job directory should contain uploads, prepared images, logs, and `result/answer.pdf`.

Main files:

- `app/main.py`: FastAPI routes, scheduler loop, job launch entrypoint, admin monitor, model-setting endpoints, billing endpoints
- `app/worker.py`: job orchestration, `codex exec` invocation, image/PDF preprocessing, model/reasoning selection, final title/problem-count extraction
- `app/latex.py`: LaTeX extraction, normalization, JSON fallback rendering helpers, and log quality checks
- `app/pdf.py`: XeLaTeX compilation with conditional second pass
- `app/admin_settings.py`: persistence for GUI/admin-configurable model and reasoning settings
- `app/db.py`: users, jobs, files, job events, auth audit history, active sessions, credit ledger
- `app/queue.py`: queueing, worker-slot claiming, recovery on restart
- `app/control.py`: start/stop/status probing for the website process
- `gui.py`: local Tk GUI control panel and lightweight admin console
- `app/templates/jobs.html`: user job center page
- `app/templates/login.html`: login page
- `app/static/app.js`: polling, detail loading, upload submit, PDF preview entry

## Business Rules

- The concurrency limit is not "at most 3 logged-in users".
- It is "at most 3 solving jobs running at the same time".
- The 4th and later jobs wait in FIFO order.
- Closing the browser must not stop a running backend job.
- When the user logs in later, completed jobs should still allow preview/download.
- A user may only view their own jobs.
- Admin capabilities are intentionally lightweight unless the user explicitly asks for a larger admin system.
- Do not ask users to manually enter problem counts. The current billing UX is: precharge by uploaded file count, then settle after success using the final LaTeX problem boxes/title extraction.
- Keep credit ledger details tucked behind a low-emphasis user action; the visible user-facing account state is the balance.

## Authentication

Seeded accounts:

- `admin / admin-pass`
- `teacher2 / teacher2-pass`
- `teacher3 / teacher3-pass`

Current auth model:

- Cookie session
- Public registration at `GET/POST /register`
- Logged-in users can create jobs, inspect their own jobs, preview PDFs, and download PDFs
- `admin` is the admin account for queue/admin monitoring endpoints and manual credit recharge

Admin monitoring includes:

- current online sessions
- login/logout audit history
- queued/running job visibility
- per-account job summary
- user list and manual recharge
- global credit ledger

Billing model:

- User rows include `balance_credits`.
- Jobs include `estimated_cost`, `final_cost`, `billing_status`, and `title`.
- Credit movements are recorded in `credit_transactions`.
- Submission precharges by uploaded file count and mode multiplier.
- Failed/timed-out jobs refund the precharge.
- Successful jobs settle to worker-computed final cost.
- The worker derives problem count from final LaTeX, preferring `\begin{problembox}{第 n 题}` markers and falling back to `第 n 题`; if no multi-problem marker exists, it counts as 1.
- Speed mode uses `gpt-5.5` with `model_reasoning_effort="medium"`.
- Accuracy mode uses `gpt-5.5` with `model_reasoning_effort="xhigh"`.

## Worker Contract

Codex invocation constraints:

- Use Windows `codex.cmd` when available.
- Use `codex exec`.
- Must include `--json`.
- Must include `--cd <job_dir>`.
- Prompt must be piped through `stdin`.
- Default model is `gpt-5.5`.
- Default reasoning effort is `medium`.
- Admin settings may override model/reasoning for newly started jobs.
- Current preprocessing defaults: max side `1600`, JPEG quality `84`.

Output contract:

- Do not restore output schema dependencies.
- The only hard success contract for the website is `result/answer.pdf` inside the job directory.
- The website does not depend on structured JSON business output from the agent.
- The agent's final text is only treated as log/summary material.
- Preferred current agent output is a complete XeLaTeX-compatible `ctexart` document in Chinese.
- The worker writes the LaTeX to `answer.tex`, normalizes common symbols such as `①②③`, compiles locally, scans compile warnings, and retries once with a LaTeX-repair prompt only if compilation fails.
- The older JSON answer shape remains only as a compatibility fallback.
- For multi-problem submissions, the prompt requires separate `problembox` wrappers per problem. Do not remove this; billing settlement depends on the final LaTeX having reliable problem markers.
- Successful jobs update a human-readable `jobs.title` from the final LaTeX `题干` section so task lists are identifiable instead of hash-only.

## Important Debugging History

Do not reintroduce these previous failures:

1. Do not depend on bare `codex`.
   - On Windows the child process previously failed to start.
   - Preferred resolved path: `C:\Users\11\AppData\Roaming\npm\codex.cmd`.
2. Do not reintroduce `--output-schema`.
   - It previously caused schema validation errors.
3. Prompt must be piped through `stdin`.
   - Previous failure: `No prompt provided via stdin`.
4. Direct PNG handoff to Codex previously failed.
   - Real error seen: `unsupported image image/png`.
   - Current approach converts PNG/WebP to JPG inside the worker, then passes converted images to Codex.

## Progress / UX Expectations

The user explicitly wants visible progress for a solving job.

Current web progress mechanism:

- Page polls `/api/jobs`.
- Detail area polls `/jobs/{job_id}`.
- Progress text is driven by `job_events`.
- Stage UI is rendered as a fixed 5-step track:
  - `queued`
  - `preparing screenshots`
  - `starting model`
  - `solving problem`
  - `checking PDF`
- The final PDF-checking stage is reported as soon as `result/answer.pdf` appears on disk, even before the worker process fully exits.

PDF endpoints:

- Download: `GET /jobs/{job_id}/download`
- Preview: `GET /jobs/{job_id}/preview`
- ZIP download: `GET /jobs/{job_id}/download-zip`
- Upload preview: `GET /jobs/{job_id}/uploads/{stored_name}`
- Retry failed/timed-out job with original uploads: `POST /jobs/{job_id}/retry`
- Current user: `GET /api/me`
- User credit ledger: `GET /api/credits`
- Registration: `GET /register`, `POST /register`
- Admin page: `GET /admin`
- Admin users: `GET /admin/users`, `POST /admin/users`
- Admin recharge: `POST /admin/users/{user_id}/recharge`
- Admin global credit ledger: `GET /admin/credits`

Current web UX:

- New-task upload supports images and PDFs, shows image thumbnails before submission, and lets users delete or reorder uploads.
- Mobile shows a compact balance card on the new-task page.
- The task list uses `jobs.title` as the visible title, not the hash id.
- Job detail shows original uploaded image thumbnails alongside the generated PDF preview. Mobile does not embed PDFs; it offers open/download buttons.
- Polling is faster while queued/running jobs exist and slower when the page is idle.

## GUI Expectations

The GUI's target responsibility:

- start website
- stop website
- open website
- display running state, PID, and URL
- adjust solving model
- adjust reasoning effort
- monitor backend account/session usage
- monitor queue and running-job state

Do not introduce unless explicitly requested:

- boot auto-start
- Windows service registration
- NSSM
- Task Scheduler automation
- a large standalone admin web product replacing the lightweight GUI

## Testing Status

Existing tests live in `tests/`.

Coverage areas include:

- login and permissions
- job creation validation
- queue and recovery
- download and preview
- worker command arguments
- worker runtime failure handling
- PNG/WebP to JPG preprocessing
- readable progress text
- admin settings persistence
- login/logout audit recording
- active session visibility
- admin monitor endpoint payloads
- GUI controller basics, model controls, and monitor refresh
- registration, recharge, insufficient-credit blocking, refund/settlement, task title updates

Before claiming a change is done, rerun:

```powershell
cd C:\Users\11\Desktop\lan-math-solver
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Linux deployed verification command:

```bash
cd /opt/lan-math-solver
/opt/lan-math-solver/.venv/bin/python -m pytest -q
curl http://127.0.0.1:8090/health
```

Recommended manual flow:

1. Start the website or GUI.
2. Submit a real math screenshot set.
3. Confirm the job enters `running`.
4. Confirm `data/jobs/<job_id>/result/answer.pdf` exists.
5. Validate preview and download in the web UI.
6. Validate GUI model controls and monitoring refresh.

## Known Risks / Follow-up

- Real end-to-end validation with an actual Codex solving run should be rerun after prompt or billing/title extraction changes.
- Chinese text may look garbled in some PowerShell output; verify text in the browser and GUI where fidelity matters.
- Keep the GUI/admin layer lightweight.
- `Pillow` is part of dependencies and should remain installed.
- Be careful with duplicate server starts.
- The app uses `data/server.owner.pid` to prevent duplicate Uvicorn processes from corrupting recovery/scheduler ownership.
- On restart, non-terminal jobs that already have `result/answer.pdf` should reconcile to `succeeded`.

## 2026-05-12 Linux/WebUI Deployment Progress

Current deployment target:

- SSH: `hary@192.168.1.33`
- OS: Ubuntu 24.04
- App directory chosen for system deploy: `/opt/lan-math-solver`
- Service port: `127.0.0.1:8090`
- Existing Sub2API is already using Docker and host port `8080`; do not change or reuse `8080`.
- Existing Cloudflare Tunnel is running in Docker. Add a new public hostname for this app that forwards to `http://127.0.0.1:8090`.

Completed locally:

- Added environment-driven Linux configuration in `app/config.py`.
- Added admin account fields and migrations in SQLite: `is_admin`, `is_active`.
- Added admin user management APIs:
  - `GET /admin/users`
  - `POST /admin/users`
  - `POST /admin/users/{user_id}/password`
  - `POST /admin/users/{user_id}/disable`
  - `POST /admin/users/{user_id}/enable`
- Added `/admin` Web management page and `app/static/admin.js`.
- Added production cookie secure handling with `PUBLIC_HTTPS=true`.
- Added deploy examples:
  - `deploy/lan-math-solver.env.example`
  - `deploy/lan-math-solver.service`
  - `docs/linux-deploy.md`
- Local test result: `python -m pytest -q` passed with `70 passed`.

Completed on server:

- Codex CLI exists at `/usr/bin/codex`.
- `~/.codex/config.toml` uses custom provider `https://api.modelgate.website/v1`, model `gpt-5.5`.
- API key login was written via `codex login --with-api-key`; `~/.codex/auth.json` and config are `0600`.
- `codex login status` reports API-key login.
- `python3.12-venv` was installed with sudo.
- Current code snapshot was uploaded to `/opt/lan-math-solver`.
- Standard venv was created at `/opt/lan-math-solver/.venv`.
- Server dependency install completed successfully according to `/tmp/lms-pip.log`.

Current deployment status as of 2026-05-13:

- Active app directory: `/opt/lan-math-solver`
- Active service command used in this session:
  `/opt/lan-math-solver/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8090`
- Health check: `curl http://127.0.0.1:8090/health`
- Server logs: `/opt/lan-math-solver/data/server.log`
- Project-specific Codex home: `/opt/lan-math-solver/data/codex-home`
- Project-specific Codex config uses provider `xuegao` with base URL `https://code.ddsst.online/v1`.
- This isolates math-server Codex settings from `~/.codex` used by other projects.
- Current admin password was changed to `123456` during this work session.
- The existing `admin` user was granted 1000 credits for billing launch.
- Latest full local test result after billing/title/mobile updates: `98 passed, 1 skipped`.

Restart pattern used during active development:

```bash
pgrep -af 'uvicorn app.main:app|python -m uvicorn'
kill <pid>
setsid /opt/lan-math-solver/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8090 > /opt/lan-math-solver/data/server.log 2>&1 < /dev/null &
curl http://127.0.0.1:8090/health
```

## Agent Instructions

- Do not rewrite the solving core into a local OCR or symbolic math solver.
- Keep the solving core as the embedded Beijing high-school math prompt that produces full Chinese LaTeX first.
- Do not restore JSON schema output requirements.
- Do not reinterpret the concurrency rule as "at most 3 logged-in users".
- Do not add auto-start behavior unless explicitly asked.
- Preserve the current directory structure and HTTP interface shape unless asked for broader refactors.
- For any claim like "done", "fixed", or "completed", rerun tests or a real flow first.
- Keep the admin/GUI layer lightweight and practical.
