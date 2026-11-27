"""图形界面（Tkinter，无第三方依赖）。

界面分三块：
* 顶部标题栏
* 左侧待转换文件列表 + 右侧转换设置
* 底部进度条与转换日志（双击日志可打开生成的文件）
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import __version__, formats, runner
from . import account as account_mod
from .registry import Options
from .util import human_size, replace_ext

BG = "#F3F5F7"
CARD = "#FFFFFF"
ACCENT = "#0B66D9"
ACCENT_DARK = "#0952AD"
TEXT = "#1F2328"
MUTED = "#6B7480"
OK = "#1A7F37"
WARN = "#B7791F"
ERR = "#C62828"
BORDER = "#DCE0E5"

UI_FONT = "Microsoft YaHei UI"
MONO_FONT = "Consolas"

FILE_COLUMNS = ("name", "format", "size", "status")


@dataclass
class FileItem:
    path: Path
    ext: str
    size: int
    status: str = "等待"
    result: runner.Result | None = None


@dataclass
class Job:
    items: list[FileItem]
    target: str
    outdir: Path | None
    options: Options
    out_file: Path | None = None


class App(tk.Tk):
    def __init__(self, initial_files: Sequence[Path] = ()) -> None:
        super().__init__()
        self.title(f"YiStarLine 文件格式转换器 v{__version__}")
        self.geometry("1120x760")
        self.minsize(940, 620)
        self.configure(bg=BG)
        icon = _resource_path("app.ico")
        if icon is not None:
            try:
                self.iconbitmap(default=str(icon))
            except Exception:
                pass

        self.files: list[FileItem] = []
        self._queue: "queue.Queue[tuple]" = queue.Queue()
        self._running = False
        self._cancel = False
        self._last_outdir: Path | None = None
        self._out_paths: dict[str, Path] = {}
        self.account = account_mod.load_account(force_health=True)
        self._session_ok = 0

        self._setup_style()
        self._build_menu()
        self._build_ui()
        self._apply_preferences()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if initial_files:
            self.after(120, lambda: self.add_files(initial_files))
        self.after(60, self._poll)
        self._log(f"就绪。已注册 {len(runner.registry.direct_pairs())} 条转换路径，"
                  f"支持 {len(formats.all_exts())} 种格式。", "muted")
        if self.account.is_guest:
            self._log("未检测到 YiStarLine Account 配置，已进入游客模式。"
                      "点右上角头像可查看如何接入账号。", "warn")
        else:
            self._log(f"已接入 YiStarLine Account：{self.account.summary()}　"
                      f"配置来源：{self.account.source}", "ok")
        self._log("提示：也可以把文件直接拖到 exe / 启动转换器.bat 图标上打开。", "muted")

    # ------------------------------------------------------------------
    # 界面构建
    # ------------------------------------------------------------------
    def _setup_style(self) -> None:
        style = ttk.Style(self)
        for theme in ("vista", "clam", "default"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break
        style.configure(".", font=(UI_FONT, 10), background=BG, foreground=TEXT)
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD, relief="flat")
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("Title.TLabel", font=(UI_FONT, 17, "bold"))
        style.configure("Sub.TLabel", font=(UI_FONT, 9))
        style.configure("Small.TLabel", font=(UI_FONT, 9), foreground=MUTED)
        style.configure("Section.TLabel", font=(UI_FONT, 10, "bold"))
        style.configure(
            "Accent.TButton",
            font=(UI_FONT, 11, "bold"),
            padding=(18, 9),
            background=ACCENT,
            foreground="#FFFFFF",
            borderwidth=0,
        )
        style.map(
            "Accent.TButton",
            background=[("active", ACCENT_DARK), ("disabled", "#A9B7C6")],
            foreground=[("disabled", "#F2F4F6")],
        )
        style.configure("TButton", padding=(12, 6))
        style.configure(
            "Treeview",
            rowheight=28,
            background=CARD,
            fieldbackground=CARD,
            borderwidth=0,
            font=(UI_FONT, 10),
        )
        style.configure("Treeview.Heading", font=(UI_FONT, 10, "bold"), padding=(6, 6))
        style.map("Treeview", background=[("selected", "#DCEAFB")], foreground=[("selected", TEXT)])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(16, 8), font=(UI_FONT, 10))
        style.configure("TCombobox", padding=(6, 4))
        style.configure("TEntry", padding=(6, 4))
        style.configure("TCheckbutton", background=CARD)
        style.configure("TSpinbox", padding=(4, 3))
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#E4E8EC",
                        borderwidth=0, thickness=8)

    def _build_menu(self) -> None:
        menubar = tk.Menu(self)
        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label="添加文件…", accelerator="Ctrl+O", command=self.choose_files)
        file_menu.add_command(label="添加文件夹…", command=self.choose_folder)
        file_menu.add_separator()
        file_menu.add_command(label="退出", command=self._on_close)
        menubar.add_cascade(label="文件", menu=file_menu)

        tools = tk.Menu(menubar, tearoff=0)
        tools.add_command(label="YiStarLine 账号与配额…", accelerator="Ctrl+Y",
                          command=self.show_account)
        tools.add_separator()
        tools.add_command(label="查看支持的格式…", command=self.show_formats)
        tools.add_command(label="查看转换方案…", command=self.show_plan)
        tools.add_command(label="打开输出目录", command=self.open_outdir)
        menubar.add_cascade(label="工具", menu=tools)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label="使用说明", command=self.show_help)
        help_menu.add_command(label="关于", command=self.show_about)
        menubar.add_cascade(label="帮助", menu=help_menu)
        self.config(menu=menubar)
        self.bind("<Control-o>", lambda _e: self.choose_files())
        self.bind("<Control-O>", lambda _e: self.choose_files())
        self.bind("<Control-y>", lambda _e: self.show_account())
        self.bind("<Control-Y>", lambda _e: self.show_account())
        self.bind("<Control-Return>", lambda _e: self.start_convert())
        self.bind("<Delete>", lambda _e: self.remove_selected())

    def _build_ui(self) -> None:
        self._build_header()
        self._build_status_bar()
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=16, pady=(12, 8))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0, minsize=330)
        body.rowconfigure(0, weight=5)
        body.rowconfigure(1, weight=4)

        self._build_file_panel(body)
        self._build_settings_panel(body)
        self._build_log_panel(body)
        self._refresh_hint()

    # -- 顶部：标题 + 账号 ------------------------------------------------
    def _build_header(self) -> None:
        header = tk.Frame(self, bg=ACCENT, height=86)
        header.pack(fill="x")
        header.pack_propagate(False)
        inner = tk.Frame(header, bg=ACCENT)
        inner.pack(fill="both", expand=True, padx=22, pady=12)

        left = tk.Frame(inner, bg=ACCENT)
        left.pack(side="left", fill="y")
        tk.Label(left, text="YiStarLine 文件格式转换器", bg=ACCENT, fg="#FFFFFF",
                 font=(UI_FONT, 19, "bold")).pack(anchor="w")
        tk.Label(left, text="文档 · 表格 · 图片 · 数据 · 源码 · 安装包　　一站式格式互转",
                 bg=ACCENT, fg="#D7E7FB", font=(UI_FONT, 9)).pack(anchor="w", pady=(3, 0))

        self.account_chip = tk.Frame(inner, bg=ACCENT_DARK, cursor="hand2",
                                     highlightthickness=0)
        self.account_chip.pack(side="right", pady=(2, 2))
        self.avatar_canvas = tk.Canvas(self.account_chip, width=36, height=36, bg=ACCENT_DARK,
                                       highlightthickness=0, cursor="hand2")
        self.avatar_canvas.pack(side="left", padx=(10, 8), pady=6)
        text_box = tk.Frame(self.account_chip, bg=ACCENT_DARK, cursor="hand2")
        text_box.pack(side="left", padx=(0, 6))
        self.account_name_label = tk.Label(text_box, text="游客", bg=ACCENT_DARK, fg="#FFFFFF",
                                           font=(UI_FONT, 10, "bold"), cursor="hand2")
        self.account_name_label.pack(anchor="w")
        self.account_plan_label = tk.Label(text_box, text="未接入账号", bg=ACCENT_DARK,
                                           fg="#CFE3FA", font=(UI_FONT, 8), cursor="hand2")
        self.account_plan_label.pack(anchor="w")
        arrow = tk.Label(self.account_chip, text="›", bg=ACCENT_DARK, fg="#CFE3FA",
                         font=(UI_FONT, 14), cursor="hand2")
        arrow.pack(side="left", padx=(0, 10))

        for widget in (self.account_chip, self.avatar_canvas, text_box,
                       self.account_name_label, self.account_plan_label, arrow):
            widget.bind("<Button-1>", lambda _e: self.show_account())
        self._refresh_account_ui()

    # -- 底部状态栏 -------------------------------------------------------
    def _build_status_bar(self) -> None:
        bar = tk.Frame(self, bg=CARD, height=30, highlightbackground=BORDER, highlightthickness=1)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self.status_dot = tk.Canvas(bar, width=14, height=14, bg=CARD, highlightthickness=0)
        self.status_dot.pack(side="left", padx=(12, 4))
        self.status_label = tk.Label(bar, text="", bg=CARD, fg=MUTED, font=(UI_FONT, 9))
        self.status_label.pack(side="left")
        tk.Label(bar, text=f"v{__version__}", bg=CARD, fg=MUTED,
                 font=(UI_FONT, 9)).pack(side="right", padx=12)
        tk.Frame(bar, bg=BORDER, width=1, height=14).pack(side="right", padx=6)
        self.quota_label = tk.Label(bar, text="", bg=CARD, fg=MUTED, font=(UI_FONT, 9))
        self.quota_label.pack(side="right", padx=(0, 4))
        self._refresh_status_bar()

    def _card(self, parent) -> tk.Frame:
        frame = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        return frame

    # ------------------------------------------------------------------
    # 账号（YiStarLine Account）
    # ------------------------------------------------------------------
    def _refresh_account_ui(self) -> None:
        acc = self.account
        self.avatar_canvas.delete("all")
        self.avatar_canvas.create_oval(2, 2, 34, 34, fill="#FFFFFF", outline="")
        self.avatar_canvas.create_text(18, 19, text=acc.initial, fill=acc.plan_color,
                                       font=(UI_FONT, 13, "bold"))
        self.account_name_label.configure(text=acc.name if acc.logged_in else "未登录")
        if acc.logged_in:
            detail = f"@{acc.username} · 剩 {acc.days_left} 天" if acc.username else f"剩 {acc.days_left} 天"
        elif acc.service_ok:
            detail = "点此登录 YiStarLine Account"
        else:
            detail = "服务未连接 · 点此查看"
        self.account_plan_label.configure(text=detail)

    def _refresh_status_bar(self) -> None:
        acc = self.account
        if acc.logged_in:
            color, text = "#1A7F37", acc.summary()
        elif acc.service_ok:
            color, text = "#B7791F", "未登录 · YiStarLine Account 服务已就绪"
        else:
            color, text = "#C62828", "未登录 · 未检测到 YiStarLine Account 服务"
        self.status_dot.delete("all")
        self.status_dot.create_oval(3, 3, 11, 11, fill=color, outline="")
        self.status_label.configure(text=text)
        self.quota_label.configure(text=f"服务 · {acc.base_url or '未连接'}")

    def _apply_preferences(self) -> None:
        prefs = self.account.preferences or {}
        if not isinstance(prefs, dict) or not prefs:
            return
        out_dir = str(prefs.get("output_dir") or "").strip()
        if out_dir:
            self.outdir_var.set(out_dir)
        target = str(prefs.get("target") or "").strip().lower()
        if target and formats.get(target):
            self.target_var.set(target.upper())
        for key, var in (("quality", self.quality_var), ("font_size", self.fontsize_var)):
            try:
                value = int(float(prefs.get(key)))
            except (TypeError, ValueError):
                continue
            if value:
                var.set(value)
                if key == "quality":
                    self.quality_scale.set(value)
        page_size = str(prefs.get("page_size") or "").strip()
        if page_size:
            self.pagesize_var.set(page_size.upper())
        if prefs.get("overwrite") is not None:
            self.overwrite_var.set(bool(prefs.get("overwrite")))

    def _save_preferences(self) -> None:
        if self.account.is_guest:
            return
        prefs = dict(self.account.preferences or {})
        prefs.update({
            "output_dir": self.outdir_var.get().strip(),
            "target": self.target_var.get().lower(),
            "quality": int(self.quality_var.get()),
            "page_size": self.pagesize_var.get().lower(),
            "overwrite": bool(self.overwrite_var.get()),
        })
        self.account.preferences = prefs
        self.account.save()

    def _reload_account(self) -> None:
        self.account = account_mod.load_account()
        self._refresh_account_ui()
        self._refresh_status_bar()
        self._apply_preferences()
        if self.account.logged_in:
            self._log(f"已接入 YiStarLine Account：{self.account.summary()}", "ok")
        elif self.account.service_ok:
            self._log("YiStarLine Account 服务已就绪，但还没有登录。", "warn")
        else:
            self._log("未检测到 YiStarLine Account 服务，按未登录状态继续运行。", "warn")

    def show_account(self) -> None:
        acc = self.account
        win = tk.Toplevel(self)
        win.title("YiStarLine Account")
        win.geometry("640x700")
        win.minsize(600, 620)
        win.configure(bg=CARD)
        win.transient(self)
        win.grab_set()

        head = tk.Frame(win, bg=CARD)
        head.pack(fill="x", padx=22, pady=(18, 6))
        canvas = tk.Canvas(head, width=60, height=60, bg=CARD, highlightthickness=0)
        canvas.pack(side="left")
        canvas.create_oval(2, 2, 58, 58, fill=acc.plan_color, outline="")
        canvas.create_text(30, 31, text=acc.initial, fill="#FFFFFF", font=(UI_FONT, 22, "bold"))
        info = tk.Frame(head, bg=CARD)
        info.pack(side="left", padx=(14, 0), fill="x", expand=True)
        tk.Label(info, text=acc.name if acc.logged_in else "未登录", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 15, "bold")).pack(anchor="w")
        tk.Label(info, text="正在连接 YiStarLine Account…" if not acc.service_ok else
                 (f"@{acc.username}" if acc.username else acc.plan_label),
                 bg=CARD, fg=MUTED, font=(UI_FONT, 9)).pack(anchor="w", pady=(3, 0))
        badge_color = "#1A7F37" if acc.logged_in else ("#B7791F" if acc.service_ok else "#6B7480")
        badge_text = "已登录" if acc.logged_in else ("服务就绪 · 待登录" if acc.service_ok else "服务未连接")
        tk.Label(info, text=f"  {badge_text}  ", bg=badge_color, fg="#FFFFFF",
                 font=(UI_FONT, 8, "bold")).pack(anchor="w", pady=(5, 0))

        rows = [
            ("用户名", acc.username or "—"),
            ("邮箱", acc.email or "—"),
            ("本应用", f"{acc.app_name}（{acc.app_id or '未登记'}）"),
            ("令牌到期", time.strftime("%Y-%m-%d", time.localtime(acc.expires_at)) if acc.expires_at else "—"),
            ("服务地址", acc.base_url or "未连接"),
            ("安装目录", str(acc.install) if acc.install else "未找到"),
        ]
        table = tk.Frame(win, bg=CARD)
        table.pack(fill="x", padx=22, pady=(10, 4))
        table.columnconfigure(1, weight=1)
        for index, (key, value) in enumerate(rows):
            tk.Label(table, text=key, bg=CARD, fg=MUTED, font=(UI_FONT, 9)).grid(
                row=index, column=0, sticky="w", pady=2)
            tk.Label(table, text=value, bg=CARD, fg=TEXT, font=(UI_FONT, 9), anchor="w",
                     wraplength=420, justify="left").grid(
                row=index, column=1, sticky="w", padx=(12, 0), pady=2)

        status_var = tk.StringVar(value=acc.error or "")
        status_label = tk.Label(win, textvariable=status_var, bg=CARD, fg=ERR,
                                font=(UI_FONT, 8), wraplength=580, justify="left")
        status_label.pack(anchor="w", padx=22, pady=(4, 0))

        if not acc.logged_in:
            form_box = tk.Frame(win, bg="#FAFBFC", highlightbackground=BORDER, highlightthickness=1)
            form_box.pack(fill="x", padx=22, pady=(10, 0))
            tk.Label(form_box, text="登录", bg="#FAFBFC", fg=TEXT,
                     font=(UI_FONT, 10, "bold")).grid(row=0, column=0, columnspan=2,
                                                      sticky="w", padx=12, pady=(8, 4))
            app_id_var = tk.StringVar(value=acc.app_id)
            app_secret_var = tk.StringVar(value=acc.app_secret)
            user_var = tk.StringVar(value=acc.username)
            pass_var = tk.StringVar()

            def field(row: int, label: str, var: tk.StringVar, show: str = "",
                      parent=None):
                box = parent or form_box
                tk.Label(box, text=label, bg="#FAFBFC", fg=MUTED, font=(UI_FONT, 9)).grid(
                    row=row, column=0, sticky="w", padx=(12, 8), pady=3)
                entry = ttk.Entry(box, textvariable=var, width=34, show=show)
                entry.grid(row=row, column=1, sticky="we", padx=(0, 12), pady=3)
                return entry

            field(1, "用户名", user_var)
            password_entry = field(2, "密码", pass_var, show="•")
            form_box.columnconfigure(1, weight=1)

            # 应用凭证已内置，放在「高级」里，面向自建/轮换场景
            advanced_open = tk.BooleanVar(value=False)
            advanced = tk.Frame(form_box, bg="#FAFBFC")
            field(0, "应用 ID", app_id_var, parent=advanced)
            field(1, "应用密钥", app_secret_var, show="•", parent=advanced)
            advanced.columnconfigure(1, weight=1)

            hint = tk.Label(
                form_box,
                text=("应用凭证已内置，直接用你的 YiStarLine Account 账号登录即可。"
                      "想换成自己创建的应用，展开下面的「应用凭证」。"),
                bg="#FAFBFC", fg=MUTED, font=(UI_FONT, 8), wraplength=520, justify="left",
            )
            hint.grid(row=3, column=0, columnspan=2, sticky="w", padx=12, pady=(2, 4))

            def toggle_advanced(_event=None) -> None:
                advanced_open.set(not advanced_open.get())
                if advanced_open.get():
                    advanced.grid(row=4, column=0, columnspan=2, sticky="we")
                    toggle_label.configure(text="▾ 应用凭证（已内置，一般不用改）")
                else:
                    advanced.grid_remove()
                    toggle_label.configure(text="▸ 应用凭证（已内置，一般不用改）")

            toggle_label = tk.Label(
                form_box, text="▸ 应用凭证（已内置，一般不用改）", bg="#FAFBFC", fg=ACCENT,
                font=(UI_FONT, 8), cursor="hand2",
            )
            toggle_label.grid(row=5, column=0, columnspan=2, sticky="w", padx=12, pady=(0, 6))
            toggle_label.bind("<Button-1>", toggle_advanced)

            def do_login() -> None:
                login_btn.configure(state="disabled")
                status_var.set("正在登录…")
                status_label.configure(fg=MUTED)
                win.update_idletasks()
                try:
                    account_mod.login(
                        self.account, user_var.get().strip(), pass_var.get(),
                        app_id=app_id_var.get(), app_secret=app_secret_var.get(),
                    )
                except account_mod.AccountError as exc:
                    status_var.set(exc.message + (f"　{exc.hint}" if exc.hint else ""))
                    status_label.configure(fg=ERR)
                    login_btn.configure(state="normal")
                    return
                except Exception as exc:  # pragma: no cover - 兜底
                    status_var.set(f"登录失败：{exc}")
                    status_label.configure(fg=ERR)
                    login_btn.configure(state="normal")
                    return
                self._reload_account()
                self._log(f"已登录 YiStarLine Account：{self.account.summary()}", "ok")
                win.destroy()

            login_btn = tk.Button(
                form_box, text="登录", command=do_login, bg=ACCENT, fg="#FFFFFF",
                activebackground=ACCENT_DARK, activeforeground="#FFFFFF",
                font=(UI_FONT, 10, "bold"), relief="flat", bd=0, cursor="hand2",
                padx=22, pady=6,
            )
            login_btn.grid(row=6, column=1, sticky="e", padx=(0, 12), pady=(0, 10))
            password_entry.bind("<Return>", lambda _e: do_login())

            outcome: dict = {}

            def do_browser_login() -> None:
                login_btn.configure(state="disabled")
                browser_btn.configure(state="disabled")
                status_label.configure(fg=MUTED)
                status_var.set("正在打开浏览器，请在浏览器里完成授权（最多等 3 分钟）…")

                def worker() -> None:
                    try:
                        session = account_mod.BrowserLoginSession(self.account, timeout=180)
                        session.start()
                        session.open_browser()
                        outcome["url"] = session.url
                        session.wait()
                        outcome["ok"] = True
                    except account_mod.AccountError as exc:
                        outcome["error"] = exc
                    except Exception as exc:  # pragma: no cover
                        outcome["error"] = exc
                    finally:
                        outcome["done"] = True

                threading.Thread(target=worker, daemon=True).start()

                def poll() -> None:
                    if not outcome.get("done"):
                        win.after(400, poll)
                        return
                    if outcome.get("ok"):
                        self._reload_account()
                        self._log(f"已通过浏览器登录：{self.account.summary()}", "ok")
                        win.destroy()
                        return
                    error = outcome.get("error")
                    message = getattr(error, "message", str(error))
                    hint = getattr(error, "hint", "")
                    status_var.set(f"{message}　{hint}".strip())
                    status_label.configure(fg=ERR)
                    login_btn.configure(state="normal")
                    browser_btn.configure(state="normal")

                win.after(400, poll)

            browser_btn = ttk.Button(form_box, text="用浏览器登录", command=do_browser_login)
            browser_btn.grid(row=6, column=0, sticky="w", padx=12, pady=(0, 10))
            win.after(120, lambda: app_id_var.get() and password_entry.focus_set())

        actions = tk.Frame(win, bg=CARD)
        actions.pack(fill="x", padx=22, pady=12)

        def open_developer() -> None:
            webbrowser.open(account_mod.developer_url(self.account))

        def open_account_home() -> None:
            webbrowser.open(account_mod.home_url(self.account))

        def do_logout() -> None:
            if not messagebox.askyesno("退出登录", "确定要退出 YiStarLine Account 吗？", parent=win):
                return
            account_mod.logout(self.account)
            self._reload_account()
            self._log("已退出 YiStarLine Account。", "muted")
            win.destroy()

        def do_start_service() -> None:
            if account_mod.start_service(self.account):
                status_var.set("已尝试启动服务，稍等几秒后点「刷新状态」。")
                status_label.configure(fg=MUTED)
            else:
                status_var.set("没有找到启动脚本，请手动打开 YiStarLine Account 程序。")
                status_label.configure(fg=ERR)

        def do_refresh() -> None:
            self._reload_account()
            win.destroy()

        if acc.logged_in:
            ttk.Button(actions, text="退出登录", command=do_logout).pack(side="right")
            ttk.Button(actions, text="刷新", command=do_refresh).pack(side="right", padx=(0, 8))
        else:
            ttk.Button(actions, text="刷新状态", command=do_refresh).pack(side="right")
        ttk.Button(actions, text="打开账户中心", command=open_account_home).pack(side="left")
        ttk.Button(actions, text="开发者页面", command=open_developer).pack(side="left", padx=(8, 0))
        if not acc.service_ok:
            ttk.Button(actions, text="启动服务", command=do_start_service).pack(side="left", padx=(8, 0))

    def _build_file_panel(self, parent) -> None:
        card = self._card(parent)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        card.rowconfigure(1, weight=1)
        card.columnconfigure(0, weight=1)

        top = tk.Frame(card, bg=CARD)
        top.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 6))
        tk.Label(top, text="待转换文件", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 11, "bold")).pack(side="left")
        self.count_label = tk.Label(top, text="0 个文件", bg=CARD, fg=MUTED, font=(UI_FONT, 9))
        self.count_label.pack(side="left", padx=(10, 0))
        self.convert_btn_top = ttk.Button(top, text="开始转换", command=self.start_convert)
        self.convert_btn_top.pack(side="right")
        self._toolbar_button(top, "清空", self.clear_files)
        self._toolbar_button(top, "移除", self.remove_selected)
        self._toolbar_button(top, "文件夹", self.choose_folder)
        self._toolbar_button(top, "添加文件", self.choose_files, primary=True)

        tree_wrap = tk.Frame(card, bg=CARD)
        tree_wrap.grid(row=1, column=0, sticky="nsew", padx=14, pady=(0, 12))
        tree_wrap.rowconfigure(0, weight=1)
        tree_wrap.columnconfigure(0, weight=1)

        self.tree = ttk.Treeview(
            tree_wrap, columns=FILE_COLUMNS, show="headings", selectmode="extended"
        )
        self.tree.heading("name", text="文件名", anchor="w")
        self.tree.heading("format", text="格式", anchor="center")
        self.tree.heading("size", text="大小", anchor="e")
        self.tree.heading("status", text="状态", anchor="w")
        self.tree.column("name", width=320, anchor="w")
        self.tree.column("format", width=82, anchor="center", stretch=False)
        self.tree.column("size", width=88, anchor="e", stretch=False)
        self.tree.column("status", width=118, anchor="w", stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(tree_wrap, orient="vertical", command=self.tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.tree.bind("<Double-1>", self._on_row_double_click)
        self.tree.tag_configure("ok", foreground=OK)
        self.tree.tag_configure("fail", foreground=ERR)

        self.tree.bind("<Button-3>", self._show_row_menu)
        self._row_menu = tk.Menu(self, tearoff=0)
        self._row_menu.add_command(label="打开文件所在位置", command=self.open_selected_location)
        self._row_menu.add_command(label="移除", command=self.remove_selected)
        self._row_menu.add_command(label="清空列表", command=self.clear_files)

        self._build_empty_state(tree_wrap)

    def _build_empty_state(self, parent) -> None:
        """文件列表为空时显示的引导区，带常用转换快捷入口。"""
        panel = tk.Frame(parent, bg=CARD)

        tk.Label(panel, text="＋", bg=CARD, fg="#C3CEDA",
                 font=(UI_FONT, 34)).pack()
        tk.Label(panel, text="还没有添加文件", bg=CARD, fg="#39434E",
                 font=(UI_FONT, 13, "bold")).pack(pady=(4, 3))
        tk.Label(panel, text="点上方的「添加文件」，或把文件拖到程序图标上",
                 bg=CARD, fg=MUTED, font=(UI_FONT, 9)).pack()

        tk.Label(panel, text="常用转换，一点即走", bg=CARD, fg="#7A8794",
                 font=(UI_FONT, 8, "bold")).pack(pady=(16, 6))

        row = tk.Frame(panel, bg=CARD)
        row.pack()
        presets = (
            ("Word → PDF", ("docx",), "pdf"),
            ("图片 → PDF", ("png", "jpg", "webp"), "pdf"),
            ("表格 → Excel", ("csv", "tsv"), "xlsx"),
            ("PPT → 放映 EXE", ("pptx",), "exe"),
        ("网页 → EXE", ("html", "md"), "exe"),
        )
        for label, exts, target in presets:
            button = tk.Button(
                row, text=label, font=(UI_FONT, 9), bg="#F1F5F9", fg="#2A3441",
                activebackground="#E2EAF3", activeforeground="#2A3441",
                relief="flat", bd=0, padx=12, pady=6, cursor="hand2",
                command=lambda e=exts, t=target: self._quick_start(e, t),
            )
            button.pack(side="left", padx=4)

        self.empty_state = panel
        self._update_empty_state()

    def _update_empty_state(self) -> None:
        panel = getattr(self, "empty_state", None)
        if panel is None:
            return
        if self.files:
            panel.place_forget()
        else:
            panel.place(relx=0.5, rely=0.46, anchor="center")

    def _quick_start(self, exts: Sequence[str], target: str) -> None:
        pattern = " ".join(f"*.{ext}" for ext in exts)
        paths = filedialog.askopenfilenames(
            title=f"选择文件（→ .{target}）",
            filetypes=[("匹配的文件", pattern), ("所有文件", "*.*")],
        )
        if not paths:
            return
        self.target_var.set(target.upper())
        self.add_files([Path(item) for item in paths])
        self.tree.selection_set(self.tree.get_children())
        self._log(f"已选好目标格式 .{target}，点「开始转换」即可。", "muted")

    def _toolbar_button(self, parent, text: str, command, primary: bool = False) -> None:
        ttk.Button(parent, text=text, command=command).pack(side="right", padx=(0, 8))

    def _build_settings_panel(self, parent) -> None:
        card = self._card(parent)
        card.grid(row=0, column=1, sticky="nsew")
        card.columnconfigure(0, weight=1)

        pad = {"padx": 16, "pady": (14, 6)}
        tk.Label(card, text="转换设置", bg=CARD, fg=TEXT, font=(UI_FONT, 11, "bold")).grid(
            row=0, column=0, sticky="w", **pad
        )

        form = tk.Frame(card, bg=CARD)
        form.grid(row=1, column=0, sticky="ew", padx=16)
        form.columnconfigure(1, weight=1)

        self.target_var = tk.StringVar(value="pdf")
        self.outdir_var = tk.StringVar(value=str(Path.home() / "Desktop" / "格式转换结果"))
        self.quality_var = tk.IntVar(value=85)
        self.pagesize_var = tk.StringVar(value="A4")
        self.fontsize_var = tk.DoubleVar(value=11.0)
        self.overwrite_var = tk.BooleanVar(value=False)

        row = 0
        tk.Label(form, text="目标格式", bg=CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=5)
        self.target_box = ttk.Combobox(form, textvariable=self.target_var, state="readonly", width=16)
        self.target_box.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        self.target_box.bind("<<ComboboxSelected>>", lambda _e: self._refresh_hint())
        row += 1

        self.hint_label = tk.Label(
            form, text="", bg=CARD, fg=MUTED, font=(UI_FONT, 8), justify="left", wraplength=286,
            anchor="w",
        )
        self.hint_label.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        row += 1

        tk.Label(form, text="输出目录", bg=CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=5)
        outdir_row = tk.Frame(form, bg=CARD)
        outdir_row.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        outdir_row.columnconfigure(0, weight=1)
        self.outdir_entry = ttk.Entry(outdir_row, textvariable=self.outdir_var, width=12)
        self.outdir_entry.grid(row=0, column=0, sticky="ew")
        ttk.Button(outdir_row, text="…", width=3, command=self.choose_outdir).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(outdir_row, text="打开", width=4, command=self.open_outdir).grid(
            row=0, column=2, padx=(4, 0)
        )
        row += 1

        tk.Label(form, text="图片质量", bg=CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=5)
        quality_row = tk.Frame(form, bg=CARD)
        quality_row.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        quality_row.columnconfigure(0, weight=1)
        self.quality_scale = ttk.Scale(
            quality_row, from_=30, to=100, orient="horizontal",
            command=lambda v: self.quality_var.set(int(float(v))),
        )
        self.quality_scale.set(85)
        self.quality_scale.grid(row=0, column=0, sticky="ew")
        self.quality_label = tk.Label(quality_row, text="85", bg=CARD, fg=MUTED, width=3)
        self.quality_label.grid(row=0, column=1)
        self.quality_var.trace_add("write", lambda *_: self.quality_label.configure(
            text=str(self.quality_var.get())
        ))
        row += 1

        tk.Label(form, text="纸张尺寸", bg=CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=5)
        ttk.Combobox(
            form, textvariable=self.pagesize_var, state="readonly", width=14,
            values=("A4", "A3", "A5", "B5", "Letter", "Legal"),
        ).grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        row += 1

        tk.Label(form, text="正文字号", bg=CARD, fg=TEXT).grid(row=row, column=0, sticky="w", pady=5)
        size_row = tk.Frame(form, bg=CARD)
        size_row.grid(row=row, column=1, sticky="ew", padx=(10, 0), pady=5)
        ttk.Spinbox(size_row, from_=7, to=20, increment=0.5, width=6,
                    textvariable=self.fontsize_var).pack(side="left")
        tk.Label(size_row, text="pt", bg=CARD, fg=MUTED).pack(side="left", padx=(4, 0))
        row += 1

        ttk.Checkbutton(
            card, text="同名文件直接覆盖（否则自动改名）", variable=self.overwrite_var
        ).grid(row=2, column=0, sticky="w", padx=16, pady=(4, 0))

        actions = tk.Frame(card, bg=CARD)
        actions.grid(row=3, column=0, sticky="ew", padx=16, pady=(12, 6))
        actions.columnconfigure(0, weight=1)
        self.convert_btn = tk.Button(
            actions,
            text="开始转换",
            command=self.start_convert,
            bg=ACCENT,
            fg="#FFFFFF",
            activebackground=ACCENT_DARK,
            activeforeground="#FFFFFF",
            disabledforeground="#EDF1F5",
            font=(UI_FONT, 12, "bold"),
            relief="flat",
            bd=0,
            cursor="hand2",
            pady=10,
        )
        self.convert_btn.grid(row=0, column=0, sticky="ew")

        # 底部留白，让设置区始终顶对齐
        card.rowconfigure(4, weight=1)
        tk.Frame(card, bg=CARD).grid(row=4, column=0, sticky="nsew")

    def _build_log_panel(self, parent) -> None:
        card = self._card(parent)
        card.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(12, 0))
        card.rowconfigure(2, weight=1)
        card.columnconfigure(0, weight=1)

        bar = tk.Frame(card, bg=CARD)
        bar.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 0))
        bar.columnconfigure(0, weight=1)
        self.progress = ttk.Progressbar(bar, mode="determinate", maximum=100)
        self.progress.grid(row=0, column=0, sticky="ew")
        self.progress_label = tk.Label(bar, text="就绪", bg=CARD, fg=MUTED, font=(UI_FONT, 9),
                                       width=14, anchor="e")
        self.progress_label.grid(row=0, column=1, padx=(10, 0))

        head = tk.Frame(card, bg=CARD)
        head.grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 2))
        tk.Label(head, text="转换日志", bg=CARD, fg=TEXT, font=(UI_FONT, 10, "bold")).pack(side="left")
        tk.Label(head, text="（双击日志行可打开生成的文件）", bg=CARD, fg=MUTED,
                 font=(UI_FONT, 8)).pack(side="left", padx=(8, 0))
        ttk.Button(head, text="复制日志", command=self.copy_log).pack(side="right")
        ttk.Button(head, text="清空日志", command=self.clear_log).pack(side="right", padx=(0, 8))

        text_wrap = tk.Frame(card, bg=CARD)
        text_wrap.grid(row=2, column=0, sticky="nsew", padx=14, pady=(0, 12))
        text_wrap.rowconfigure(0, weight=1)
        text_wrap.columnconfigure(0, weight=1)
        self.log = tk.Text(
            text_wrap, height=8, wrap="word", relief="flat", bg="#FAFBFC", fg=TEXT,
            font=(MONO_FONT, 9), padx=10, pady=8, state="disabled", cursor="arrow",
            highlightthickness=1, highlightbackground=BORDER,
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        log_scroll = ttk.Scrollbar(text_wrap, orient="vertical", command=self.log.yview)
        log_scroll.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=log_scroll.set)
        self.log.tag_configure("ok", foreground=OK)
        self.log.tag_configure("err", foreground=ERR)
        self.log.tag_configure("muted", foreground=MUTED)
        self.log.tag_configure("warn", foreground=WARN)
        self.log.tag_configure("bold", font=(MONO_FONT, 9, "bold"))
        self.log.bind("<Double-1>", self._on_log_double_click)

    # ------------------------------------------------------------------
    # 文件管理
    # ------------------------------------------------------------------
    def choose_files(self) -> None:
        patterns = self._file_patterns()
        paths = filedialog.askopenfilenames(
            title="选择要转换的文件",
            filetypes=[("所有支持的文件", patterns), ("所有文件", "*.*")],
        )
        if paths:
            self.add_files([Path(p) for p in paths])

    def choose_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择包含待转换文件的文件夹")
        if not folder:
            return
        root = Path(folder)
        known = set(formats.all_exts())
        found = [
            p for p in sorted(root.iterdir())
            if p.is_file() and formats.ext_of(p) in known and not p.name.startswith("~$")
        ]
        if not found:
            messagebox.showinfo("提示", "这个文件夹里没有可识别的文件。")
            return
        self.add_files(found)

    def _file_patterns(self) -> str:
        exts = sorted(set(formats.all_exts()))
        return " ".join(f"*.{ext}" for ext in exts)

    def add_files(self, paths: Iterable[Path]) -> None:
        added = 0
        skipped = 0
        for path in paths:
            path = Path(path)
            if not path.is_file():
                skipped += 1
                continue
            if any(item.path == path for item in self.files):
                continue
            try:
                ext = runner.detect(path)
            except Exception:
                skipped += 1
                continue
            size = path.stat().st_size
            item = FileItem(path=path, ext=ext, size=size)
            self.files.append(item)
            self.tree.insert(
                "", "end", iid=str(len(self.files) - 1),
                values=(path.name, ext.upper(), human_size(size), item.status),
            )
            added += 1
        self._update_count()
        self._update_empty_state()
        self._refresh_targets()
        if added:
            self._log(f"已添加 {added} 个文件" + (f"，跳过 {skipped} 个（无法识别或重复）" if skipped else ""),
                      "muted")

    def remove_selected(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        indexes = sorted((int(iid) for iid in selection), reverse=True)
        for index in indexes:
            if 0 <= index < len(self.files):
                self.files.pop(index)
        self._rebuild_tree()
        self._refresh_targets()

    def clear_files(self) -> None:
        self.files.clear()
        self._rebuild_tree()
        self._refresh_targets()

    def _rebuild_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for index, item in enumerate(self.files):
            self.tree.insert(
                "", "end", iid=str(index),
                values=(item.path.name, item.ext.upper(), human_size(item.size), item.status),
                tags=("ok" if item.status == "成功" else "fail" if item.status == "失败" else ()),
            )
        self._update_count()
        self._update_empty_state()

    def _update_count(self) -> None:
        self.count_label.configure(text=f"{len(self.files)} 个文件")

    def _on_row_double_click(self, _event) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        item = self.files[int(selection[0])]
        if item.result and item.result.ok and item.result.target and item.result.target.exists():
            _open_path(item.result.target)
        else:
            _open_path(item.path.parent)

    def _show_row_menu(self, event) -> None:
        row = self.tree.identify_row(event.y)
        if row and row not in self.tree.selection():
            self.tree.selection_set(row)
        if self.tree.selection():
            self._row_menu.tk_popup(event.x_root, event.y_root)

    def open_selected_location(self) -> None:
        selection = self.tree.selection()
        if not selection:
            return
        item = self.files[int(selection[0])]
        target = item.result.target if item.result and item.result.target else item.path
        _open_path(target.parent)

    # ------------------------------------------------------------------
    # 目标格式
    # ------------------------------------------------------------------
    def _selected_items(self) -> list[FileItem]:
        selection = self.tree.selection()
        if selection:
            return [self.files[int(iid)] for iid in selection if int(iid) < len(self.files)]
        return list(self.files)

    def _refresh_targets(self) -> None:
        items = self._selected_items()
        exts = []
        for item in items:
            if item.ext not in exts:
                exts.append(item.ext)
        targets: list[str] = []
        if exts:
            common: set[str] | None = None
            union: set[str] = set()
            for ext in exts[:6]:
                supported = set(runner.supported_targets(ext))
                union |= supported
                common = supported if common is None else (common & supported)
            targets = sorted(common or union, key=lambda e: (formats.family_of(e), e))
        if not targets:
            targets = [ext for ext in formats.all_exts() if ext not in ("gifv",)]
        self.target_box.configure(values=[t.upper() for t in targets])
        current = self.target_var.get().lower()
        if current not in targets:
            self.target_var.set(targets[0].upper() if targets else "")
        self._refresh_hint()

    def _refresh_hint(self) -> None:
        target = self.target_var.get().lower()
        items = self._selected_items()
        if not target or not items:
            self.hint_label.configure(text="添加文件后，这里会显示可转换的格式与路径")
            return
        ext = items[0].ext
        targets = runner.supported_targets(ext)
        try:
            route = runner.plan(ext, target)
            route_text = " → ".join(
                f".{edge.src}" if not edge.src.startswith("@") else {
                    "@doc": "文档模型", "@dataset": "表格模型",
                    "@data": "数据对象", "@image": "图片对象",
                }.get(edge.src, edge.src)
                for edge in route
            ) + (f" → .{target}" if route else "")
            first = f"路径：{route_text or '无需转换'}"
        except Exception:
            first = f"⚠ .{ext} 不支持转换为 .{target}"
        families: dict[str, list[str]] = {}
        for item_ext in targets:
            families.setdefault(formats.family_of(item_ext), []).append(item_ext)
        summary = "　".join(
            f"{formats.FAMILY_NAMES.get(k, k)} {'/'.join(v[:5])}"
            for k, v in list(families.items())[:3]
        )
        self.hint_label.configure(text=f"{first}\n.{ext} 共可转 {len(targets)} 种：{summary}…")

    def choose_outdir(self) -> None:
        folder = filedialog.askdirectory(title="选择输出目录", initialdir=self.outdir_var.get() or ".")
        if folder:
            self.outdir_var.set(folder)

    def _on_select(self, _event) -> None:
        self._refresh_targets()

    # ------------------------------------------------------------------
    # 转换
    # ------------------------------------------------------------------
    def start_convert(self) -> None:
        if self._running:
            self._cancel = True
            self._log("正在取消……当前文件完成后停止。", "warn")
            return
        items = self._selected_items()
        if not items:
            messagebox.showinfo("还没有文件", "请先添加要转换的文件。")
            return
        target = self.target_var.get().lower()
        if not target:
            messagebox.showwarning("缺少目标格式", "请先选择目标格式。")
            return
        for item in items:
            if not runner.registry.can_convert(item.ext, target):
                messagebox.showerror(
                    "无法转换",
                    f"文件「{item.path.name}」的格式 .{item.ext} 不能转换为 .{target}。\n"
                    f"请换一个目标格式，或先把它转换成中间格式。",
                )
                return

        outdir_text = self.outdir_var.get().strip()
        outdir = Path(outdir_text).expanduser() if outdir_text else None
        if outdir is not None:
            try:
                outdir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror("输出目录不可用", f"无法创建输出目录：\n{exc}")
                return

        options = Options(
            quality=int(self.quality_var.get()),
            page_size=self.pagesize_var.get().lower(),
            font_size=float(self.fontsize_var.get()),
            overwrite=bool(self.overwrite_var.get()),
        )
        job = Job(items=items, target=target, outdir=outdir, options=options)
        self._running = True
        self._cancel = False
        self._set_running_ui(True)
        self.progress.configure(value=0, maximum=len(items))
        self.progress_label.configure(text=f"0 / {len(items)}")
        for item in items:
            item.status = "等待"
            item.result = None
        self._rebuild_tree()
        self._log(f"开始转换 {len(items)} 个文件 → .{target}", "bold")
        thread = threading.Thread(target=self._worker, args=(job,), daemon=True)
        thread.start()

    def _set_running_ui(self, running: bool) -> None:
        """转换中把两个入口按钮切成「停止转换」。"""
        text = "停止转换" if running else "开始转换"
        self.convert_btn.configure(text=text,
                                   bg="#C62828" if running else ACCENT,
                                   activebackground="#A81F1F" if running else ACCENT_DARK)
        try:
            self.convert_btn_top.configure(text=text)
        except (AttributeError, tk.TclError):
            pass

    def _worker(self, job: Job) -> None:
        total = len(job.items)
        for index, item in enumerate(job.items, start=1):
            if self._cancel:
                self._queue.put(("cancelled", item, None))
                continue
            target_path = None
            if job.outdir is not None:
                target_path = job.outdir / replace_ext(item.path, job.target).name
            self._queue.put(("start", item, index))
            result = runner.safe_convert(
                item.path, target=target_path, to=job.target, options=job.options
            )
            self._queue.put(("done", item, result))
        self._queue.put(("finished", total, job))

    def _poll(self) -> None:
        try:
            while True:
                kind, *payload = self._queue.get_nowait()
                if kind == "start":
                    item, index = payload
                    self._set_status(item, "转换中…", "warn")
                    self._log(f"[{index}] {item.path.name} …", "muted")
                elif kind == "done":
                    item, result = payload
                    item.result = result
                    if result.ok:
                        self._set_status(item, "成功", "ok")
                        self._log(
                            f"    ✓ {item.path.name} → {result.target.name}"
                            f"（{human_size(result.target_size)}，{result.elapsed:.2f}s）",
                            "ok",
                        )
                        self._out_paths[result.target.name] = result.target
                        self._last_outdir = result.target.parent
                    else:
                        self._set_status(item, "失败", "fail")
                        self._log(f"    ✗ {item.path.name}: {result.error}", "err")
                        if result.hint:
                            self._log(f"      提示：{result.hint}", "warn")
                    self.progress.step(1)
                    self.progress_label.configure(
                        text=f"{int(self.progress['value'])} / {int(self.progress['maximum'])}"
                    )
                elif kind == "cancelled":
                    item = payload[0]
                    self._set_status(item, "已取消", "fail")
                elif kind == "finished":
                    total, job = payload
                    self._finish(total, job)
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def _set_status(self, item: FileItem, status: str, tag: str) -> None:
        item.status = status
        try:
            index = self.files.index(item)
        except ValueError:
            return
        iid = str(index)
        if self.tree.exists(iid):
            self.tree.set(iid, "status", status)
            self.tree.item(iid, tags=(tag,) if tag in ("ok", "fail") else ())

    def _finish(self, total: int, job: Job) -> None:
        self._running = False
        self._set_running_ui(False)
        ok = sum(1 for item in job.items if item.status == "成功")
        failed = total - ok
        self.progress_label.configure(text=f"{ok} / {total} 成功")
        self._session_ok += ok
        if ok and self.account.logged_in:
            self.account.save()
        if self._cancel:
            self._log("已停止。", "warn")
        elif failed == 0:
            self._log(f"全部完成：{ok} 个文件转换成功。", "ok")
            if job.outdir:
                self._log(f"输出目录：{job.outdir}", "muted")
        else:
            self._log(f"完成：成功 {ok} 个，失败 {failed} 个。", "warn")
        self._cancel = False

    # ------------------------------------------------------------------
    # 日志与对话框
    # ------------------------------------------------------------------
    def _log(self, text: str, tag: str = "") -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", (tag,) if tag else ())
        self.log.see("end")
        self.log.configure(state="disabled")

    def clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def copy_log(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.log.get("1.0", "end").strip())
        self._log("日志已复制到剪贴板。", "muted")

    def _on_log_double_click(self, _event) -> None:
        try:
            line = self.log.get("insert linestring start", "insert linestring end")
        except tk.TclError:
            return
        for name, path in self._out_paths.items():
            if name in line and path.exists():
                _open_path(path)
                return

    def open_outdir(self) -> None:
        folder = None
        if self._last_outdir and self._last_outdir.exists():
            folder = self._last_outdir
        elif self.outdir_var.get().strip():
            candidate = Path(self.outdir_var.get().strip()).expanduser()
            if candidate.exists():
                folder = candidate
        if folder:
            _open_path(folder)
        else:
            messagebox.showinfo("输出目录", "还没有生成过文件，输出目录也不存在。")

    def show_formats(self) -> None:
        window = tk.Toplevel(self)
        window.title("支持的格式")
        window.geometry("640x560")
        window.configure(bg=CARD)
        text = tk.Text(window, wrap="word", relief="flat", bg=CARD, fg=TEXT,
                       font=(UI_FONT, 9), padx=14, pady=12)
        text.pack(fill="both", expand=True)
        lines = [f"YiStarLine 文件格式转换器 v{__version__}",
                 f"共 {len(formats.all_exts())} 种格式，{len(runner.registry.direct_pairs())} 条转换路径\n"]
        for family, items in runner.formats_by_family().items():
            lines.append(f"【{formats.FAMILY_NAMES.get(family, family)}】")
            for fmt in items:
                lines.append(f"  .{fmt.ext:<8} {fmt.name:<16} {fmt.note}")
            lines.append("")
        missing = runner.dependency_report()
        if missing:
            lines.append("未启用的模块：")
            lines.extend(f"  - {k}: {v}" for k, v in missing.items())
        text.insert("1.0", "\n".join(lines))
        text.configure(state="disabled")
        ttk.Button(window, text="关闭", command=window.destroy).pack(pady=8)

    def show_plan(self) -> None:
        items = self._selected_items()
        target = self.target_var.get().lower()
        if not items or not target:
            messagebox.showinfo("转换方案", "请先选择文件并设置目标格式。")
            return
        lines = []
        for item in items:
            try:
                route = runner.plan(item.ext, target)
                steps = " → ".join(edge.describe() for edge in route) or "无需转换"
                lines.append(f"{item.path.name}\n    .{item.ext} → .{target}：{steps}")
            except Exception as exc:
                lines.append(f"{item.path.name}\n    不支持：{exc}")
        messagebox.showinfo("转换方案", "\n\n".join(lines[:12]))

    def show_help(self) -> None:
        messagebox.showinfo(
            "使用说明",
            "1. 点「添加文件」或「添加文件夹」把文件加进列表；\n"
            "2. 在右侧选择目标格式（下拉里只列出当前文件支持的格式）；\n"
            "3. 选择输出目录，点「开始转换」。\n\n"
            "小技巧：\n"
            "· 可多选文件批量转换；\n"
            "· 双击列表里的文件可打开文件或结果；\n"
            "· 双击日志行可直接打开生成的文件；\n"
            "· 把文件拖到「启动转换器.bat」上也能打开本程序。\n\n"
            "命令行用法见 README.md。",
        )

    def show_about(self) -> None:
        messagebox.showinfo(
            "关于",
            f"YiStarLine 文件格式转换器\n版本 {__version__}\n\n"
            "纯 Python 实现，支持文档、表格、图片、数据、压缩包等格式互转。\n"
            f"当前环境已启用 {len(formats.all_exts())} 种格式。",
        )

    def _on_close(self) -> None:
        if self._running:
            if not messagebox.askyesno("正在转换", "还有文件在转换，确定要退出吗？"):
                return
            self._cancel = True
        try:
            self._save_preferences()
        except Exception:
            pass
        self.destroy()


def _open_path(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys_platform_is_mac():
            import subprocess

            subprocess.Popen(["open", str(path)])
        else:
            import subprocess

            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


def sys_platform_is_mac() -> bool:
    import sys

    return sys.platform == "darwin"


def _resource_path(name: str) -> Path | None:
    """打包成 exe 后资源在 sys._MEIPASS 里，开发时在项目根目录的 assets 下。"""
    bases = []
    meipass = getattr(sys, "_MEIPASS", "")
    if meipass:
        bases.append(Path(meipass))
    bases.append(Path(__file__).resolve().parents[1])
    for base in bases:
        candidate = base / "assets" / name
        if candidate.exists():
            return candidate
    return None


def _hide_console_window() -> None:
    """打包成 exe 后从资源管理器双击会带一个黑色控制台，GUI 模式下把它藏起来。"""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        handle = ctypes.windll.kernel32.GetConsoleWindow()
        if handle:
            ctypes.windll.user32.ShowWindow(handle, 0)
    except Exception:
        pass


def _close_splash() -> None:
    """关掉启动画面（可能在 main.py 里已经关过，重复调用要安全）。"""
    try:
        import pyi_splash  # type: ignore

        pyi_splash.close()
    except Exception:
        return
    try:
        pyi_splash.update_text("")  # 某些版本关闭后仍会残留文字
    except Exception:
        pass


def launch(files: Sequence[Path] = ()) -> int:
    _hide_console_window()
    try:
        app = App(files)
    except tk.TclError as exc:
        _close_splash()
        print(f"无法启动图形界面：{exc}", flush=True)
        return 1
    _close_splash()
    app.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(launch())
