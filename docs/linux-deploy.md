# Linux deployment

Target layout:

- App: `/opt/lan-math-solver`
- Runtime data: `/opt/lan-math-solver/data`
- Environment: `/etc/lan-math-solver.env`
- Service: `lan-math-solver.service`
- Local listener: `http://127.0.0.1:8090`

## Steps

1. Log in as the service user and configure Codex:

   ```bash
   codex login --with-api-key
   codex login status
   ```

2. Install the app:

   ```bash
   sudo git clone https://github.com/xonix2001/lan-math-solver.git /opt/lan-math-solver
   sudo chown -R hary:hary /opt/lan-math-solver
   cd /opt/lan-math-solver
   python3 -m venv .venv
   .venv/bin/python -m pip install --upgrade pip
   .venv/bin/python -m pip install -r requirements.txt
   ```

3. Create `/etc/lan-math-solver.env` from `deploy/lan-math-solver.env.example`.

   Important production values:

   ```env
   HOST=127.0.0.1
   PORT=8090
   PUBLIC_HTTPS=true
   DATA_DIR=/opt/lan-math-solver/data
   DATABASE_PATH=/opt/lan-math-solver/data/app.db
   CODEX_COMMAND=/usr/bin/codex
   CODEX_HOME=/opt/lan-math-solver/data/codex-home
   CODEX_MODEL=gpt-5.5
   CODEX_REASONING_EFFORT=medium
   INITIAL_ADMIN_USERNAME=admin
   INITIAL_ADMIN_PASSWORD=replace-with-a-strong-password
   INITIAL_USER_CREDITS=0
   CREDITS_PER_IMAGE=1
   HIGH_ACCURACY_MULTIPLIER=3
   ```

   `CODEX_HOME` is intentionally project-specific. Configure `/opt/lan-math-solver/data/codex-home/config.toml` for this app so math-server can use a different provider from the operator's default `~/.codex` setup.

4. Install and start systemd:

   ```bash
   sudo cp deploy/lan-math-solver.service /etc/systemd/system/lan-math-solver.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now lan-math-solver
   curl http://127.0.0.1:8090/health
   ```

5. Add a Cloudflare Tunnel public hostname that points to:

   ```text
   http://127.0.0.1:8090
   ```

The existing Sub2API service on port `8080` is intentionally left untouched.

## Operational notes

- Health check: `curl http://127.0.0.1:8090/health`
- Active development restart pattern:

  ```bash
  pgrep -af 'uvicorn app.main:app|python -m uvicorn'
  kill <pid>
  setsid /opt/lan-math-solver/.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8090 > /opt/lan-math-solver/data/server.log 2>&1 < /dev/null &
  ```

- Server logs: `/opt/lan-math-solver/data/server.log`
- Runtime database: `/opt/lan-math-solver/data/app.db`
- Credit balances and job billing are stored in SQLite. Admins can recharge users from `/admin`.
- Successful jobs settle credit cost from the generated LaTeX problem markers; failed and timed-out jobs refund their precharge.
