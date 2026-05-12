# AGENTS.md

## Project Summary

This project is a Windows single-machine, LAN-accessible high-school math solving website.

Project root:

- `C:\path\to\lan-math-solver`

Core goals:

- After login, a user uploads 1-5 screenshots belonging to the same math problem.
- The backend stores the job in SQLite and pushes it into a FIFO queue.
- At most 3 solving jobs run concurrently.
- The backend invokes local Codex through `codex exec`, using the existing `beijing-high-school-math-pdf` skill workflow.
- The fixed final artifact is `result/answer.pdf`.
- Users can track job progress in the web UI, preview the PDF, and download the PDF.
- A local desktop GUI starts, stops, opens, and monitors the website.

## Open-Source Hygiene

- Treat this repository as public by default.
- Do not commit real hostnames, public domains, private IPs, usernames, provider endpoints, access tokens, SSH targets, tunnel IDs, live job IDs, or machine-specific paths.
- Keep instance-specific deployment notes in ignored local files such as `local/`, `local-notes/`, `*.local.env`, or `*.local.md`.
- Public docs, tests, and examples must use generic placeholders and sample ports only.
- Avoid embedding personal GitHub account names or personal email addresses in tracked documentation.
- Use a repo-local non-personal Git identity for public commits unless the user explicitly asks for another public identity.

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

- `app/main.py`: FastAPI routes, scheduler loop, job launch entrypoint, admin monitor, model-setting endpoints
- `app/worker.py`: `codex exec` invocation, image preprocessing, model/reasoning selection, PDF success check
- `app/admin_settings.py`: persistence for GUI/admin-configurable model and reasoning settings
- `app/db.py`: users, jobs, files, job events, auth audit history, active sessions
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

## Authentication

Seeded accounts:

- `admin / admin-pass`
- `teacher2 / teacher2-pass`
- `teacher3 / teacher3-pass`

Current auth model:

- Cookie session
- Logged-in users can create jobs, inspect their own jobs, preview PDFs, and download PDFs
- `admin` is the admin account for queue/admin monitoring endpoints

Admin monitoring includes:

- current online sessions
- login/logout audit history
- queued/running job visibility
- per-account job summary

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

## Important Debugging History

Do not reintroduce these previous failures:

1. Do not depend on bare `codex`.
   - On Windows the child process previously failed to start.
   - Preferred resolved path pattern: `%APPDATA%\npm\codex.cmd`.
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

Before claiming a change is done, rerun:

```powershell
cd C:\path\to\lan-math-solver
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
```

Recommended manual flow:

1. Start the website or GUI.
2. Submit a real math screenshot set.
3. Confirm the job enters `running`.
4. Confirm `data/jobs/<job_id>/result/answer.pdf` exists.
5. Validate preview and download in the web UI.
6. Validate GUI model controls and monitoring refresh.

## Known Risks / Follow-up

- Real end-to-end validation with an actual Codex solving run may still need to be rerun.
- Chinese text may look garbled in some PowerShell output; verify text in the browser and GUI where fidelity matters.
- Keep the GUI/admin layer lightweight.
- `Pillow` is part of dependencies and should remain installed.
- Be careful with duplicate server starts.
- The app uses `data/server.owner.pid` to prevent duplicate Uvicorn processes from corrupting recovery/scheduler ownership.
- On restart, non-terminal jobs that already have `result/answer.pdf` should reconcile to `succeeded`.

## 2026-05-12 Linux/WebUI Deployment Progress

Public-repo hygiene rules for this section:

- Do not commit real hostnames, public domains, private IPs, usernames, provider endpoints, tunnel IDs, access tokens, or live job IDs.
- Keep instance-specific deployment notes in local untracked notes only.
- Public docs may describe one validated deployment pattern, but must use generic sample values.

Validated local work:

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
- Updated GUI/startup helpers so Windows defaults still use `8080`, while Linux deployment can override host/port through environment.
- Added Linux-friendly test coverage:
  - GUI tests skip automatically when `tkinter` is unavailable.
  - worker command tests now assert platform-appropriate Codex command resolution.
  - HTTPS/HSTS behavior is covered in API tests.
- Local test result: `python -m pytest -q` passed with `76 passed`.

Validated deployment pattern:

- One Ubuntu 24.04 deployment pattern was validated with:
  - systemd-managed Uvicorn service
  - loopback or host-accessible origin binding chosen to match the reverse-proxy/tunnel topology
  - Docker-hosted tunnel/proxy forwarding to the app origin
  - HSTS enabled for public HTTPS traffic
- The existing unrelated service on port `8080` must not be disturbed during deployment.
- When a tunnel container reaches the host through a Docker bridge address, the app must not be bound only to `127.0.0.1`.
- If strict public `http -> https` redirect is required, prefer edge-proxy settings over app-level redirect middleware unless the proxy headers have been revalidated carefully.

Recommended verification checklist:

```bash
systemctl status <service-name> --no-pager
curl http://127.0.0.1:<local-port>/health
curl http://<host-bridge-address>:<local-port>/health
curl https://<public-hostname>/health
docker logs --tail 40 <tunnel-container>
```

Recommended next steps:

1. Change any seeded default passwords before real external use.
2. Keep deployment-specific hostnames, ports, usernames, and provider settings out of tracked docs.
3. Submit at least one real screenshot set through the deployed public URL after any infrastructure change.
4. If desired later, add a safer deployment sync flow that does not risk deleting `.venv` during file copy.

## Agent Instructions

- Do not rewrite the solving core into a local OCR or symbolic math solver.
- Continue using the existing `beijing-high-school-math-pdf` skill workflow as the solving core.
- Do not restore JSON schema output requirements.
- Do not reinterpret the concurrency rule as "at most 3 logged-in users".
- Do not add auto-start behavior unless explicitly asked.
- Preserve the current directory structure and HTTP interface shape unless asked for broader refactors.
- For any claim like "done", "fixed", or "completed", rerun tests or a real flow first.
- Keep the admin/GUI layer lightweight and practical.
