from __future__ import annotations

import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import ttk

import httpx

from app.config import Settings
from app.control import ControllerSnapshot, WebsiteController
from app.tailscale import TailscaleServeController, TailscaleServeStatus


SERVER_BIND_HOST = "0.0.0.0"
LOCAL_ACCESS_HOST = "127.0.0.1"


def server_port() -> int:
    return Settings().PORT


def build_controller(project_root: Path) -> WebsiteController:
    python_executable = project_root / ".venv" / "Scripts" / "python.exe"
    return WebsiteController(
        project_root=project_root,
        python_executable=python_executable,
        data_dir=project_root / "data",
        host=SERVER_BIND_HOST,
        port=server_port(),
        access_host=LOCAL_ACCESS_HOST,
    )


def build_tailscale_controller(project_root: Path) -> TailscaleServeController:
    return TailscaleServeController(data_dir=project_root / "data")


class GuiApiError(RuntimeError):
    def __init__(self, message: str, kind: str = "request_failed") -> None:
        super().__init__(message)
        self.kind = kind


class AdminApiClient:
    def __init__(self, base_url: str, session: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = session or httpx.Client(base_url=self.base_url, follow_redirects=False, timeout=6.0)

    def is_logged_in(self) -> bool:
        return "session_token" in self._session.cookies

    def close(self) -> None:
        self._session.close()

    def fetch_health(self) -> dict:
        response = self._session.get("/health")
        response.raise_for_status()
        return response.json()

    def login(self, username: str, password: str) -> tuple[bool, str]:
        response = self._session.post("/login", data={"username": username, "password": password})
        if response.status_code == 303 and response.headers.get("location") == "/jobs" and self.is_logged_in():
            return True, "管理员登录成功。"
        if response.status_code == 401:
            return False, "管理员账号或密码错误。"
        raise GuiApiError(f"登录失败（{response.status_code}）。")

    def monitor(self) -> dict:
        response = self._session.get("/admin/monitor")
        if response.status_code == 200:
            return response.json()
        if response.status_code == 303:
            raise GuiApiError("请先登录管理员账号。", kind="login_required")
        if response.status_code == 403:
            raise GuiApiError("当前账号没有管理员权限。", kind="forbidden")
        raise GuiApiError(f"监控加载失败（{response.status_code}）。")

    def update_model_settings(self, model: str, reasoning_effort: str) -> dict:
        response = self._session.post(
            "/admin/settings/model",
            json={"codex_model": model, "codex_reasoning_effort": reasoning_effort},
        )
        if response.status_code == 200:
            return response.json()
        if response.status_code == 303:
            raise GuiApiError("请先登录管理员账号。", kind="login_required")
        if response.status_code == 403:
            raise GuiApiError("当前账号没有管理员权限。", kind="forbidden")
        raise GuiApiError(f"模型设置保存失败（{response.status_code}）。")


def split_task_rows(payload: dict) -> tuple[list[dict], list[dict]]:
    task_summary = payload.get("task_summary", {})
    return list(task_summary.get("running_jobs", [])), list(task_summary.get("queued_jobs", []))


def format_task_step(job: dict) -> str:
    progress = job.get("progress", {})
    step = str(progress.get("current_step", "")).strip() or "-"
    if len(step) > 72:
        return f"{step[:69]}..."
    return step


def format_snapshot_message(snapshot: ControllerSnapshot) -> str:
    if snapshot.state == "running":
        return "网站正在运行，可以直接打开。"
    if snapshot.state == "starting":
        return "网站进程已启动，正在等待服务就绪。"
    return "网站当前未运行。"


def format_tailscale_message(status: TailscaleServeStatus) -> str:
    if status.state == "serving":
        return f"Tailscale Serve is active: {status.url or 'URL pending'}"
    if status.state == "missing":
        return "Tailscale is not installed. Install and sign in to Tailscale first."
    if status.state == "logged_out":
        return "Tailscale is installed but not logged in. Sign in, then start remote access."
    if status.state == "stopped":
        return "Tailscale is logged in, but private remote access is not active."
    return status.message


def local_access_url() -> str:
    return f"http://{LOCAL_ACCESS_HOST}:{server_port()}"


class ControlPanel:
    MODEL_OPTIONS = ("gpt-5.4", "gpt-5.5", "gpt-5.4-mini", "gpt-5.3-codex", "gpt-5.2")
    REASONING_OPTIONS = ("minimal", "low", "medium", "high", "xhigh")

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("局域网数学解题网站控制台")
        self.root.geometry("1280x900")
        self.root.minsize(1120, 800)
        self.root.configure(bg="#f4eee5")

        project_root = Path(__file__).resolve().parent
        self.controller = build_controller(project_root)
        self.tailscale_controller = build_tailscale_controller(project_root)
        self.admin_client = AdminApiClient(local_access_url())

        self.status_var = tk.StringVar(value="状态：加载中")
        self.pid_var = tk.StringVar(value="PID：-")
        self.url_var = tk.StringVar(value=f"本机管理地址：{local_access_url()}")
        self.lan_var = tk.StringVar(value=f"局域网监听地址：{self.controller.url}")
        self.message_var = tk.StringVar(value="请先启动网站，再登录管理员账号查看监控。")
        self.tailscale_state_var = tk.StringVar(value="Tailscale: loading")
        self.tailscale_url_var = tk.StringVar(value="Remote URL: -")
        self.tailscale_message_var = tk.StringVar(value="Start the website, then enable Tailscale Serve for private remote access.")
        self.admin_state_var = tk.StringVar(value="管理员状态：未登录")

        self.admin_username_var = tk.StringVar(value="admin")
        self.admin_password_var = tk.StringVar(value="admin-pass")
        self.model_var = tk.StringVar(value="gpt-5.5")
        self.reasoning_var = tk.StringVar(value="medium")

        self.monitor_refresh_job: str | None = None
        self.account_tree: ttk.Treeview | None = None
        self.task_tree: ttk.Treeview | None = None
        self.online_tree: ttk.Treeview | None = None
        self.apply_button: ttk.Button | None = None
        self.monitor_button: ttk.Button | None = None
        self.scroll_canvas: tk.Canvas | None = None
        self.scroll_frame: ttk.Frame | None = None

        self._configure_styles()
        self._build()
        self.refresh()
        self._load_public_settings()
        self._sync_admin_controls()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", font=("Microsoft YaHei UI", 10))
        style.configure("Main.TFrame", background="#f4eee5")
        style.configure("Card.TFrame", background="#fffaf4")
        style.configure("CardTitle.TLabel", background="#fffaf4", foreground="#2f2723", font=("Microsoft YaHei UI", 13, "bold"))
        style.configure("HeroTitle.TLabel", background="#a14934", foreground="#fff8f1", font=("Microsoft YaHei UI", 18, "bold"))
        style.configure("HeroBody.TLabel", background="#a14934", foreground="#fde8dd", font=("Microsoft YaHei UI", 10))
        style.configure("Body.TLabel", background="#fffaf4", foreground="#4b3d36")
        style.configure("Muted.TLabel", background="#fffaf4", foreground="#7a685d")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"), padding=(12, 7))
        style.configure("Secondary.TButton", padding=(10, 7))
        style.configure("Panel.TLabelframe", background="#fffaf4", bordercolor="#dbcfc3", relief="solid")
        style.configure("Panel.TLabelframe.Label", background="#fffaf4", foreground="#2f2723", font=("Microsoft YaHei UI", 11, "bold"))
        style.configure("Treeview", background="#fffdf9", fieldbackground="#fffdf9", rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10, "bold"), padding=(8, 6))

    def _build(self) -> None:
        outer = ttk.Frame(self.root, style="Main.TFrame")
        outer.pack(fill="both", expand=True)

        self.scroll_canvas = tk.Canvas(outer, bg="#f4eee5", highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(outer, orient="vertical", command=self.scroll_canvas.yview)
        self.scroll_canvas.configure(yscrollcommand=scrollbar.set)
        self.scroll_canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        shell = ttk.Frame(self.scroll_canvas, style="Main.TFrame", padding=18)
        self.scroll_frame = shell
        canvas_window = self.scroll_canvas.create_window((0, 0), window=shell, anchor="nw")

        def sync_scroll_region(_event=None) -> None:
            if self.scroll_canvas is None or self.scroll_frame is None:
                return
            self.scroll_canvas.configure(scrollregion=self.scroll_canvas.bbox("all"))

        def resize_inner_frame(event) -> None:
            if self.scroll_canvas is None:
                return
            self.scroll_canvas.itemconfigure(canvas_window, width=event.width)

        shell.bind("<Configure>", sync_scroll_region)
        self.scroll_canvas.bind("<Configure>", resize_inner_frame)
        self.scroll_canvas.bind_all("<MouseWheel>", self._on_mousewheel)

        hero = ttk.Frame(shell, style="Card.TFrame")
        hero.pack(fill="x")
        hero_inner = tk.Frame(hero, bg="#a14934", padx=22, pady=18)
        hero_inner.pack(fill="x")
        ttk.Label(hero_inner, text="局域网数学解题网站控制台", style="HeroTitle.TLabel").pack(anchor="w")
        ttk.Label(
            hero_inner,
            text="统一处理网站启停、管理员登录、模型设置和后台任务监控。",
            style="HeroBody.TLabel",
        ).pack(anchor="w", pady=(6, 0))

        top_grid = ttk.Frame(shell, style="Main.TFrame", padding=(0, 14, 0, 0))
        top_grid.pack(fill="x")
        top_grid.columnconfigure(0, weight=1)
        top_grid.columnconfigure(1, weight=1)
        self._build_status_card(top_grid).grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._build_admin_card(top_grid).grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        tailscale_card = self._build_tailscale_card(shell)
        tailscale_card.pack(fill="x", pady=(14, 0))

        mid_grid = ttk.Frame(shell, style="Main.TFrame", padding=(0, 14, 0, 0))
        mid_grid.pack(fill="x")
        mid_grid.columnconfigure(0, weight=1)
        mid_grid.columnconfigure(1, weight=1)
        self._build_settings_card(mid_grid).grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self._build_online_card(mid_grid).grid(row=0, column=1, sticky="nsew", padx=(8, 0))

        monitor_card = self._build_monitor_card(shell)
        monitor_card.pack(fill="both", expand=True, pady=(14, 0))

    def _on_mousewheel(self, event) -> None:
        if self.scroll_canvas is None:
            return
        delta = int(-1 * (event.delta / 120))
        self.scroll_canvas.yview_scroll(delta, "units")

    def _card(self, parent: ttk.Frame, title: str) -> ttk.Frame:
        card = ttk.Frame(parent, style="Card.TFrame", padding=18)
        ttk.Label(card, text=title, style="CardTitle.TLabel").pack(anchor="w", pady=(0, 12))
        return card

    def _build_status_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "网站状态")
        ttk.Label(card, textvariable=self.status_var, style="Body.TLabel").pack(anchor="w")
        ttk.Label(card, textvariable=self.pid_var, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        ttk.Label(card, textvariable=self.url_var, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(card, textvariable=self.lan_var, style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(card, textvariable=self.message_var, style="Muted.TLabel", wraplength=470, justify="left").pack(
            anchor="w", pady=(10, 0)
        )

        buttons = ttk.Frame(card, style="Card.TFrame", padding=(0, 14, 0, 0))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="启动网站", style="Primary.TButton", command=self.start_server).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="停止网站", style="Secondary.TButton", command=self.stop_server).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="打开网站", style="Secondary.TButton", command=self.open_site).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text="刷新状态", style="Secondary.TButton", command=self.refresh).pack(side="left")
        return card

    def _build_tailscale_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "Tailscale 私有远程访问")
        ttk.Label(card, textvariable=self.tailscale_state_var, style="Body.TLabel").pack(anchor="w")
        ttk.Label(card, textvariable=self.tailscale_url_var, style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        ttk.Label(
            card,
            textvariable=self.tailscale_message_var,
            style="Muted.TLabel",
            wraplength=980,
            justify="left",
        ).pack(anchor="w", pady=(8, 0))

        buttons = ttk.Frame(card, style="Card.TFrame", padding=(0, 14, 0, 0))
        buttons.pack(fill="x")
        ttk.Button(buttons, text="启动 Tailscale Serve", style="Primary.TButton", command=self.start_tailscale).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(buttons, text="停止 Tailscale Serve", style="Secondary.TButton", command=self.stop_tailscale).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(buttons, text="打开远程地址", style="Secondary.TButton", command=self.open_tailscale_url).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(buttons, text="刷新 Tailscale", style="Secondary.TButton", command=self.refresh_tailscale).pack(
            side="left"
        )
        return card

    def _build_admin_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "管理员登录")
        ttk.Label(card, textvariable=self.admin_state_var, style="Body.TLabel").pack(anchor="w")
        ttk.Label(
            card,
            text="只有管理员 admin 可以查看后台监控并修改解题模型。",
            style="Muted.TLabel",
            wraplength=470,
            justify="left",
        ).pack(anchor="w", pady=(6, 12))

        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x")
        form.columnconfigure(0, weight=1)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="用户名", style="Body.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(form, text="密码", style="Body.TLabel").grid(row=0, column=1, sticky="w", padx=(12, 0))
        ttk.Entry(form, textvariable=self.admin_username_var, width=18).grid(row=1, column=0, sticky="ew", pady=(4, 10))
        ttk.Entry(form, textvariable=self.admin_password_var, width=22, show="*").grid(
            row=1, column=1, sticky="ew", padx=(12, 0), pady=(4, 10)
        )

        buttons = ttk.Frame(card, style="Card.TFrame")
        buttons.pack(fill="x")
        ttk.Button(buttons, text="管理员登录", style="Primary.TButton", command=self.admin_login).pack(side="left")
        self.monitor_button = ttk.Button(buttons, text="刷新监控", style="Secondary.TButton", command=self.refresh_monitor)
        self.monitor_button.pack(side="left", padx=(8, 0))
        return card

    def _build_settings_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "解题模型设置")
        ttk.Label(
            card,
            text="修改后仅影响新启动的解题任务，已运行中的任务不会中途切换。",
            style="Muted.TLabel",
            wraplength=470,
            justify="left",
        ).pack(anchor="w", pady=(0, 12))

        form = ttk.Frame(card, style="Card.TFrame")
        form.pack(fill="x")
        ttk.Label(form, text="模型", style="Body.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Combobox(form, textvariable=self.model_var, values=self.MODEL_OPTIONS, state="readonly", width=18).grid(
            row=1, column=0, sticky="w", pady=(4, 0)
        )
        ttk.Label(form, text="推理强度", style="Body.TLabel").grid(row=0, column=1, sticky="w", padx=(14, 0))
        ttk.Combobox(
            form,
            textvariable=self.reasoning_var,
            values=self.REASONING_OPTIONS,
            state="readonly",
            width=14,
        ).grid(row=1, column=1, sticky="w", padx=(14, 0), pady=(4, 0))

        self.apply_button = ttk.Button(card, text="保存模型设置", style="Primary.TButton", command=self.apply_model_settings)
        self.apply_button.pack(anchor="w", pady=(14, 0))
        return card

    def _build_online_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "在线会话")
        tree_frame = ttk.Frame(card, style="Card.TFrame")
        tree_frame.pack(fill="both", expand=True)
        self.online_tree = ttk.Treeview(tree_frame, columns=("username", "updated_at"), show="headings", height=6)
        self.online_tree.heading("username", text="账号")
        self.online_tree.heading("updated_at", text="最近活跃")
        self.online_tree.column("username", width=120, anchor="w")
        self.online_tree.column("updated_at", width=260, anchor="w")
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.online_tree.yview)
        self.online_tree.configure(yscrollcommand=scroll.set)
        self.online_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        return card

    def _build_monitor_card(self, parent: ttk.Frame) -> ttk.Frame:
        card = self._card(parent, "后台监控")

        pane = ttk.Panedwindow(card, orient="vertical")
        pane.pack(fill="both", expand=True)

        summary_frame = ttk.LabelFrame(card, text="账号汇总", style="Panel.TLabelframe", padding=10)
        summary_tree_frame = ttk.Frame(summary_frame, style="Card.TFrame")
        summary_tree_frame.pack(fill="both", expand=True)
        self.account_tree = ttk.Treeview(
            summary_tree_frame,
            columns=("username", "total", "running", "queued", "succeeded", "failed", "timed_out"),
            show="headings",
            height=6,
        )
        for key, text, width in (
            ("username", "账号", 120),
            ("total", "总计", 80),
            ("running", "运行中", 80),
            ("queued", "排队中", 80),
            ("succeeded", "已完成", 80),
            ("failed", "失败", 80),
            ("timed_out", "超时", 80),
        ):
            self.account_tree.heading(key, text=text)
            self.account_tree.column(key, width=width, anchor="center" if key != "username" else "w")
        account_scroll = ttk.Scrollbar(summary_tree_frame, orient="vertical", command=self.account_tree.yview)
        self.account_tree.configure(yscrollcommand=account_scroll.set)
        self.account_tree.pack(side="left", fill="both", expand=True)
        account_scroll.pack(side="right", fill="y")

        detail_frame = ttk.LabelFrame(card, text="任务明细", style="Panel.TLabelframe", padding=10)
        detail_tree_frame = ttk.Frame(detail_frame, style="Card.TFrame")
        detail_tree_frame.pack(fill="both", expand=True)
        self.task_tree = ttk.Treeview(
            detail_tree_frame,
            columns=("username", "job_id", "status", "percent", "step"),
            show="headings",
            height=14,
        )
        for key, text, width in (
            ("username", "账号", 120),
            ("job_id", "任务 ID", 120),
            ("status", "状态", 90),
            ("percent", "进度", 80),
            ("step", "当前步骤", 720),
        ):
            self.task_tree.heading(key, text=text)
            self.task_tree.column(key, width=width, anchor="center" if key in {"status", "percent"} else "w")
        task_scroll_y = ttk.Scrollbar(detail_tree_frame, orient="vertical", command=self.task_tree.yview)
        task_scroll_x = ttk.Scrollbar(detail_tree_frame, orient="horizontal", command=self.task_tree.xview)
        self.task_tree.configure(yscrollcommand=task_scroll_y.set, xscrollcommand=task_scroll_x.set)
        self.task_tree.grid(row=0, column=0, sticky="nsew")
        task_scroll_y.grid(row=0, column=1, sticky="ns")
        task_scroll_x.grid(row=1, column=0, sticky="ew")
        detail_tree_frame.rowconfigure(0, weight=1)
        detail_tree_frame.columnconfigure(0, weight=1)

        pane.add(summary_frame, weight=1)
        pane.add(detail_frame, weight=3)
        return card

    def _set_tree_rows(self, tree: ttk.Treeview | None, rows: list[tuple]) -> None:
        if tree is None:
            return
        for item in tree.get_children():
            tree.delete(item)
        for row in rows:
            tree.insert("", "end", values=row)

    def _sync_admin_controls(self) -> None:
        logged_in = self.admin_client.is_logged_in()
        self.admin_state_var.set("管理员状态：已登录" if logged_in else "管理员状态：未登录")
        state = "normal" if logged_in else "disabled"
        if self.apply_button is not None:
            self.apply_button.configure(state=state)
        if self.monitor_button is not None:
            self.monitor_button.configure(state=state)

    def _load_public_settings(self) -> None:
        try:
            payload = self.admin_client.fetch_health()
        except httpx.HTTPError:
            return
        self.model_var.set(payload.get("codex_model", self.model_var.get()))
        self.reasoning_var.set(payload.get("codex_reasoning_effort", self.reasoning_var.get()))

    def _schedule_monitor_refresh(self) -> None:
        if self.monitor_refresh_job is not None:
            self.root.after_cancel(self.monitor_refresh_job)
        if self.admin_client.is_logged_in():
            self.monitor_refresh_job = self.root.after(5000, self._background_refresh_monitor)

    def _background_refresh_monitor(self) -> None:
        self.monitor_refresh_job = None
        self.refresh_monitor(silent=True)

    def refresh(self) -> None:
        snapshot = self.controller.snapshot()
        state_map = {"running": "运行中", "starting": "启动中", "stopped": "未运行"}
        self.status_var.set(f"状态：{state_map.get(snapshot.state, snapshot.state)}")
        self.pid_var.set(f"PID：{snapshot.pid}" if snapshot.pid else "PID：-")
        self.url_var.set(f"本机管理地址：{local_access_url()}")
        self.lan_var.set(f"局域网监听地址：{self.controller.url}")
        self.message_var.set(format_snapshot_message(snapshot))
        self.refresh_tailscale(silent=True)

    def refresh_tailscale(self, silent: bool = False) -> None:
        status = self.tailscale_controller.status()
        state_map = {
            "serving": "serving",
            "stopped": "stopped",
            "missing": "not installed",
            "logged_out": "not logged in",
            "error": "error",
        }
        self.tailscale_state_var.set(f"Tailscale: {state_map.get(status.state, status.state)}")
        self.tailscale_url_var.set(f"Remote URL: {status.url or '-'}")
        self.tailscale_message_var.set(format_tailscale_message(status))
        if not silent and status.state in {"missing", "logged_out", "error"}:
            self.message_var.set(format_tailscale_message(status))

    def start_server(self) -> None:
        snapshot = self.controller.start()
        self.refresh()
        if snapshot.state == "running":
            self.message_var.set("网站已启动，可以登录管理员账号继续操作。")
        else:
            self.message_var.set("网站启动命令已发出，正在等待服务就绪。")
        self._load_public_settings()

    def stop_server(self) -> None:
        self.controller.stop()
        self.refresh()
        self.message_var.set("网站已停止。")

    def start_tailscale(self) -> None:
        site_snapshot = self.controller.snapshot()
        if site_snapshot.state != "running":
            self.message_var.set("请先启动网站，再启动 Tailscale Serve。")
            return
        status = self.tailscale_controller.start(local_port=server_port())
        self.refresh_tailscale(silent=True)
        self.message_var.set(format_tailscale_message(status))

    def stop_tailscale(self) -> None:
        status = self.tailscale_controller.stop()
        self.refresh_tailscale(silent=True)
        self.message_var.set(format_tailscale_message(status))

    def open_tailscale_url(self) -> None:
        status = self.tailscale_controller.status()
        self.refresh_tailscale(silent=True)
        if status.url:
            webbrowser.open(status.url)
            self.message_var.set("已在浏览器中打开 Tailscale 私有地址。")
            return
        self.message_var.set(format_tailscale_message(status))

    def open_site(self) -> None:
        snapshot = self.controller.open_browser()
        self.refresh()
        if snapshot.state == "running":
            self.message_var.set("已尝试在浏览器中打开网站。")
        elif snapshot.state == "starting":
            self.message_var.set("网站正在启动中，请稍后再打开。")
        else:
            self.message_var.set("网站当前未运行，请先点击“启动网站”。")

    def admin_login(self) -> None:
        try:
            ok, message = self.admin_client.login(self.admin_username_var.get().strip(), self.admin_password_var.get())
        except httpx.HTTPError:
            self.message_var.set("无法连接到网站，请先确认网站已启动。")
            return
        except GuiApiError as exc:
            self.message_var.set(str(exc))
            return
        self._sync_admin_controls()
        self.message_var.set(message)
        if ok:
            self.refresh_monitor()

    def apply_model_settings(self) -> None:
        try:
            values = self.admin_client.update_model_settings(self.model_var.get(), self.reasoning_var.get())
        except httpx.HTTPError:
            self.message_var.set("无法连接到网站，请先确认网站已启动。")
            return
        except GuiApiError as exc:
            self.message_var.set(str(exc))
            self._sync_admin_controls()
            return
        self.model_var.set(values.get("codex_model", self.model_var.get()))
        self.reasoning_var.set(values.get("codex_reasoning_effort", self.reasoning_var.get()))
        self.message_var.set("模型设置已保存，新任务会按新配置启动。")
        self._schedule_monitor_refresh()

    def refresh_monitor(self, silent: bool = False) -> None:
        try:
            payload = self.admin_client.monitor()
        except httpx.HTTPError:
            if not silent:
                self.message_var.set("无法连接到网站，请先确认网站已启动。")
            return
        except GuiApiError as exc:
            self._sync_admin_controls()
            if not silent:
                self.message_var.set(str(exc))
            return

        self._sync_admin_controls()
        model_settings = payload.get("model_settings", {})
        self.model_var.set(model_settings.get("codex_model", self.model_var.get()))
        self.reasoning_var.set(model_settings.get("codex_reasoning_effort", self.reasoning_var.get()))

        self._set_tree_rows(
            self.account_tree,
            [
                (
                    item.get("username", "-"),
                    item.get("total", 0),
                    item.get("running", 0),
                    item.get("queued", 0),
                    item.get("succeeded", 0),
                    item.get("failed", 0),
                    item.get("timed_out", 0),
                )
                for item in payload.get("account_summary", [])
            ],
        )

        running_jobs, queued_jobs = split_task_rows(payload)
        task_rows = []
        for job in running_jobs + queued_jobs:
            progress = job.get("progress", {})
            task_rows.append(
                (
                    job.get("username", "-"),
                    str(job.get("id", "-"))[:8],
                    job.get("status", "-"),
                    f'{progress.get("percent", 0)}%',
                    format_task_step(job),
                )
            )
        self._set_tree_rows(self.task_tree, task_rows)

        self._set_tree_rows(
            self.online_tree,
            [(item.get("username", "-"), item.get("last_seen_at", item.get("updated_at", "-"))) for item in payload.get("online_users", [])],
        )

        if not silent:
            self.message_var.set("后台监控已刷新。")
        self._schedule_monitor_refresh()

    def _on_close(self) -> None:
        if self.monitor_refresh_job is not None:
            self.root.after_cancel(self.monitor_refresh_job)
        if self.scroll_canvas is not None:
            self.scroll_canvas.unbind_all("<MouseWheel>")
        self.admin_client.close()
        self.root.destroy()


def main() -> int:
    root = tk.Tk()
    ControlPanel(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
