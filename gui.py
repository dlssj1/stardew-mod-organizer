#!/usr/bin/env python3
"""Desktop GUI for Stardew Valley Mod Auto-Classifier & Reorganizer (Windows Drag-and-Drop + Dry-Run + Safe Execute + Rollback)."""

from __future__ import annotations

import ctypes
import faulthandler
import json
import os
import sys
import threading
import tkinter as tk
import traceback
import webbrowser
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
SETTINGS_PATH = PROJECT_ROOT / ".sorter_cache" / "gui_settings.json"
DEFAULT_REPORT_PATH = PROJECT_ROOT / "output_preview" / "report.html"
CRASH_LOG_PATH = PROJECT_ROOT / "crash.log"

_CRASH_LOG_HANDLE = None
_CRASH_HOOKS_INSTALLED = False


def _enable_faulthandler() -> None:
    global _CRASH_LOG_HANDLE
    if _CRASH_LOG_HANDLE is not None:
        return
    try:
        _CRASH_LOG_HANDLE = open(CRASH_LOG_PATH, "a", encoding="utf-8", errors="replace")
        faulthandler.enable(file=_CRASH_LOG_HANDLE, all_threads=True)
    except Exception:
        _CRASH_LOG_HANDLE = None


def _append_crash_log(context: str, exc_type, exc_value, exc_tb) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tb_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    block = (
        f"\n{'=' * 72}\n"
        f"[{ts}] 未捕获异常 ({context})\n"
        f"Python: {sys.executable} ({sys.version.splitlines()[0]})\n"
        f"{tb_text}"
    )
    try:
        with open(CRASH_LOG_PATH, "a", encoding="utf-8", errors="replace") as f:
            f.write(block)
            f.flush()
    except Exception:
        pass
    return tb_text


def _show_crash_dialog(context: str, exc_value: BaseException) -> None:
    title = "星露谷 Mod 整理工具 - 程序发生异常"
    msg = (
        f"程序运行期间遇到未处理的异常（{context}）：\n\n"
        f"{type(exc_value).__name__}: {exc_value}\n\n"
        f"完整错误堆栈已写入：\n{CRASH_LOG_PATH}\n\n"
        f"如需排查，可双击运行同目录下的「调试启动_排错用.bat」查看控制台日志。"
    )
    if threading.current_thread() is threading.main_thread() and getattr(tk, "_default_root", None) is not None:
        try:
            messagebox.showerror(title, msg)
            return
        except Exception:
            pass
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.MessageBoxW(None, msg, title, 0x10)
            return
        except Exception:
            pass


def _handle_uncaught_exception(context: str, exc_type, exc_value, exc_tb) -> None:
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc_value, exc_tb)
        return
    _append_crash_log(context, exc_type, exc_value, exc_tb)
    try:
        sys.__excepthook__(exc_type, exc_value, exc_tb)
    except Exception:
        pass
    _show_crash_dialog(context, exc_value)


def _install_crash_handlers() -> None:
    global _CRASH_HOOKS_INSTALLED
    if _CRASH_HOOKS_INSTALLED:
        return
    _CRASH_HOOKS_INSTALLED = True
    _enable_faulthandler()

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        _handle_uncaught_exception("主线程全局异常", exc_type, exc_value, exc_tb)

    def _thread_hook(args) -> None:
        tname = getattr(args.thread, "name", "unknown")
        _handle_uncaught_exception(
            f"后台线程异常 ({tname})",
            args.exc_type,
            args.exc_value,
            args.exc_traceback,
        )

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


_install_crash_handlers()

try:
    from tkinterdnd2 import COPY as DND_COPY, DND_FILES, TkinterDnD

    _HAS_TKDND = True
except Exception:
    DND_COPY = "copy"
    DND_FILES = None
    TkinterDnD = None
    _HAS_TKDND = False

from stardew_sorter.classifier import ModClassifier
from stardew_sorter.executor import (
    QUARANTINE_DIR_NAME,
    execute_copy_plan,
    execute_source_dedup,
    plan_source_dedup,
    restore_from_dedup_manifest,
    rollback_from_manifest,
)
from stardew_sorter.models import Category, ScanReport
from stardew_sorter.report_html import write_html_report, write_plan_json


def _enable_windows_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def parse_dnd_paths(tk_root: tk.Misc, raw_data: object) -> list[Path]:
    """Parse tkinterdnd2 <<Drop>> event.data (Tcl list) into native Path objects."""
    if not raw_data:
        return []
    if isinstance(raw_data, (list, tuple)):
        raw_items = [str(x) for x in raw_data]
    else:
        text = str(raw_data).strip()
        if not text:
            return []
        try:
            raw_items = list(tk_root.tk.splitlist(text))
        except tk.TclError:
            cleaned = text.strip()
            if cleaned.startswith("{") and cleaned.endswith("}"):
                cleaned = cleaned[1:-1]
            raw_items = [cleaned] if cleaned else []

    out: list[Path] = []
    for item in raw_items:
        s = str(item).strip()
        if not s:
            continue
        out.append(Path(os.path.normpath(s)))
    return out


def _create_root() -> tuple[tk.Tk, bool]:
    if _HAS_TKDND and TkinterDnD is not None:
        try:
            return TkinterDnD.Tk(), True
        except Exception as exc:
            _append_crash_log("TkinterDnD 初始化降级", type(exc), exc, exc.__traceback__)
    return tk.Tk(), False


class ModSorterApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("星露谷物语美化 Mod 自动整理工具")
        self.root.geometry("920x740")
        self.root.minsize(800, 640)
        self.root.configure(bg="#f6f4ef")

        self.sources: list[Path] = []
        self.last_report: Optional[ScanReport] = None
        self.last_report_html: Path = DEFAULT_REPORT_PATH
        self.last_dedup_undo_manifest: Optional[Path] = None
        self.is_busy = False

        self.output_var = tk.StringVar()
        self.vanilla_var = tk.StringVar(value=str(PROJECT_ROOT / "vanilla") if (PROJECT_ROOT / "vanilla").is_dir() else "")
        self.game_mods_var = tk.StringVar()
        default_ovr = DEFAULT_REPORT_PATH.parent / "overrides.json"
        self.overrides_var = tk.StringVar(value=str(default_ovr) if default_ovr.is_file() else "")
        self.translate_var = tk.BooleanVar(value=True)
        self.skip_dup_var = tk.BooleanVar(value=True)
        self.thumbs_size_var = tk.StringVar(value="预览缓存 (thumbs): 计算中...")
        self.status_var = tk.StringVar(value="就绪：请先拖入或添加待整理的源文件夹，然后点击「第一步：预演扫描」")

        self._load_settings()
        self._build_ui()
        self._refresh_thumbs_size()
        self.dnd_enabled = False
        self._setup_dnd()

    def _setup_dnd(self) -> None:
        if not (_HAS_TKDND and DND_FILES is not None and hasattr(self.root, "drop_target_register")):
            self._log("未检测到 tkinterdnd2 拖拽组件，已平稳降级为手动选择模式（点击「➕ 添加源文件夹」即可使用）。")
            return
        try:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind("<<Drop>>", self._on_dnd_drop)
            self.dnd_enabled = True
            self._log("已启用 tkinterdnd2 拖拽支持：可直接把多个文件夹或文件从资源管理器拖进窗口！")
        except Exception as exc:
            _append_crash_log("tkinterdnd2 注册拖拽目标降级", type(exc), exc, exc.__traceback__)
            self.dnd_enabled = False
            self._log("拖拽组件初始化未成功，已平稳降级为手动选择模式（点击「➕ 添加源文件夹」即可使用）。")

    def _on_dnd_drop(self, event) -> str:
        raw_data = getattr(event, "data", "")
        if raw_data:
            self.root.after(0, lambda data=raw_data: self._handle_dnd_drop_mainthread(data))
        return DND_COPY

    def _handle_dnd_drop_mainthread(self, raw_data: object) -> None:
        if self.is_busy:
            return
        paths = parse_dnd_paths(self.root, raw_data)
        if paths:
            self._on_files_dropped(paths)

    # ------------------------------------------------------------------
    # Settings persistence
    # ------------------------------------------------------------------

    def _load_settings(self) -> None:
        if not SETTINGS_PATH.is_file():
            return
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if data.get("output_dir"):
                self.output_var.set(data["output_dir"])
            if data.get("vanilla_dir") and Path(data["vanilla_dir"]).is_dir():
                self.vanilla_var.set(data["vanilla_dir"])
            if data.get("game_mods_dir"):
                self.game_mods_var.set(data["game_mods_dir"])
            if "enable_translation" in data:
                self.translate_var.set(bool(data["enable_translation"]))
            if "skip_duplicates" in data:
                self.skip_dup_var.set(bool(data["skip_duplicates"]))
        except Exception:
            pass

    def _save_settings(self) -> None:
        try:
            SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "output_dir": self.output_var.get().strip(),
                "vanilla_dir": self.vanilla_var.get().strip(),
                "game_mods_dir": self.game_mods_var.get().strip(),
                "enable_translation": self.translate_var.get(),
                "skip_duplicates": self.skip_dup_var.get(),
            }
            SETTINGS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # UI Layout
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("vista")
        except Exception:
            pass

        # Header banner
        header = tk.Frame(self.root, bg="#2d5a3f", padx=18, pady=14)
        header.pack(fill="x")
        tk.Label(
            header,
            text="🌾 星露谷物语美化 Mod 自动分类与旧目录重组工具",
            font=("Microsoft YaHei UI", 15, "bold"),
            fg="#ffffff",
            bg="#2d5a3f",
        ).pack(anchor="w")
        tk.Label(
            header,
            text="安全保命机制：先预演看网页报告，确认后再执行复制；默认只复制到新目录，绝不修改或删除任何源文件。",
            font=("Microsoft YaHei UI", 9),
            fg="#d9f2e3",
            bg="#2d5a3f",
        ).pack(anchor="w", pady=(3, 0))

        main = tk.Frame(self.root, bg="#f6f4ef", padx=16, pady=12)
        main.pack(fill="both", expand=True)

        # 1. Source folders
        src_frame = tk.LabelFrame(
            main,
            text=" ① 待整理的源文件夹（支持直接从资源管理器拖入多个文件夹） ",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#ffffff",
            fg="#2c2823",
            padx=10,
            pady=8,
        )
        src_frame.pack(fill="x", pady=(0, 10))

        list_wrap = tk.Frame(src_frame, bg="#ffffff")
        list_wrap.pack(side="left", fill="both", expand=True)

        self.src_listbox = tk.Listbox(
            list_wrap,
            height=5,
            selectmode=tk.EXTENDED,
            font=("Microsoft YaHei UI", 10),
            bg="#fcfbf8",
            relief="solid",
            borderwidth=1,
        )
        self.src_listbox.pack(side="left", fill="both", expand=True)
        src_scroll = ttk.Scrollbar(list_wrap, orient="vertical", command=self.src_listbox.yview)
        src_scroll.pack(side="right", fill="y")
        self.src_listbox.config(yscrollcommand=src_scroll.set)

        btn_col = tk.Frame(src_frame, bg="#ffffff", padx=10)
        btn_col.pack(side="right", fill="y")
        ttk.Button(btn_col, text="➕ 添加源文件夹", width=16, command=self._add_source_dir).pack(pady=2)
        ttk.Button(btn_col, text="➖ 移除选中", width=16, command=self._remove_selected_sources).pack(pady=2)
        ttk.Button(btn_col, text="🗑️ 清空列表", width=16, command=self._clear_sources).pack(pady=2)
        if (PROJECT_ROOT / "samples").is_dir():
            ttk.Button(btn_col, text="🧪 载入 samples 样本", width=16, command=self._load_samples).pack(pady=(6, 2))

        # 2. Target & Optional Settings
        cfg_frame = tk.LabelFrame(
            main,
            text=" ② 输出目录与可选设置 ",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#ffffff",
            fg="#2c2823",
            padx=10,
            pady=8,
        )
        cfg_frame.pack(fill="x", pady=(0, 10))
        cfg_frame.columnconfigure(1, weight=1)

        # Output dir
        tk.Label(cfg_frame, text="目标输出目录（整理到这里）：", bg="#ffffff", font=("Microsoft YaHei UI", 10)).grid(
            row=0, column=0, sticky="w", pady=4
        )
        ttk.Entry(cfg_frame, textvariable=self.output_var, font=("Microsoft YaHei UI", 10)).grid(
            row=0, column=1, sticky="ew", padx=6, pady=4
        )
        out_btns = tk.Frame(cfg_frame, bg="#ffffff")
        out_btns.grid(row=0, column=2, sticky="e", pady=4)
        ttk.Button(out_btns, text="📂 选择...", width=9, command=self._pick_output_dir).pack(side="left", padx=(0, 4))
        ttk.Button(out_btns, text="打开", width=6, command=self._open_output_dir).pack(side="left")

        # Vanilla dir
        tk.Label(cfg_frame, text="原版素材库 vanilla/（推荐）：", bg="#ffffff", font=("Microsoft YaHei UI", 10)).grid(
            row=1, column=0, sticky="w", pady=4
        )
        ttk.Entry(cfg_frame, textvariable=self.vanilla_var, font=("Microsoft YaHei UI", 10)).grid(
            row=1, column=1, sticky="ew", padx=6, pady=4
        )
        ttk.Button(cfg_frame, text="📂 浏览...", width=16, command=self._pick_vanilla_dir).grid(
            row=1, column=2, sticky="e", pady=4
        )

        # Game Mods dir (optional custom NPC learning)
        tk.Label(
            cfg_frame, text="游戏 Mods/ 目录（可选，学自制NPC）：", bg="#ffffff", font=("Microsoft YaHei UI", 10)
        ).grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(cfg_frame, textvariable=self.game_mods_var, font=("Microsoft YaHei UI", 10)).grid(
            row=2, column=1, sticky="ew", padx=6, pady=4
        )
        ttk.Button(cfg_frame, text="📂 浏览...", width=16, command=self._pick_game_mods_dir).grid(
            row=2, column=2, sticky="e", pady=4
        )

        # Manual Overrides JSON (optional, exported from report.html)
        tk.Label(
            cfg_frame, text="人工修正清单 overrides.json（可选）：", bg="#ffffff", font=("Microsoft YaHei UI", 10)
        ).grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(cfg_frame, textvariable=self.overrides_var, font=("Microsoft YaHei UI", 10)).grid(
            row=3, column=1, sticky="ew", padx=6, pady=4
        )
        ovr_btns = tk.Frame(cfg_frame, bg="#ffffff")
        ovr_btns.grid(row=3, column=2, sticky="e", pady=4)
        ttk.Button(ovr_btns, text="📂 浏览...", width=9, command=self._pick_overrides_file).pack(side="left", padx=(0, 4))
        ttk.Button(ovr_btns, text="清除", width=6, command=lambda: self.overrides_var.set("")).pack(side="left")

        # Checkboxes
        chk_row = tk.Frame(cfg_frame, bg="#ffffff")
        chk_row.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 2))
        ttk.Checkbutton(
            chk_row,
            text="开启韩文 Mod 中文翻译备注（DeepSeek 批量打包 + 本地缓存省额度）",
            variable=self.translate_var,
        ).pack(side="left", padx=(0, 18))
        ttk.Checkbutton(
            chk_row,
            text="自动跳过重复副本（只复制每组主本，以 overrides.json 修正为准）",
            variable=self.skip_dup_var,
        ).pack(side="left")

        # 3. Action Buttons
        act_frame = tk.Frame(main, bg="#f6f4ef")
        act_frame.pack(fill="x", pady=(0, 8))

        self.btn_dryrun = tk.Button(
            act_frame,
            text="🔍 第一步：预演扫描并生成报告 (Dry-Run)",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#2f7a52",
            fg="#ffffff",
            activebackground="#256242",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=9,
            cursor="hand2",
            command=self._start_dry_run,
        )
        self.btn_dryrun.pack(side="left", padx=(0, 8))

        self.btn_open_report = tk.Button(
            act_frame,
            text="🌐 打开 HTML 报告",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#2563eb",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief="flat",
            padx=12,
            pady=9,
            cursor="hand2",
            state="normal" if DEFAULT_REPORT_PATH.is_file() else "disabled",
            command=self._open_report_html,
        )
        self.btn_open_report.pack(side="left", padx=(0, 8))

        self.btn_execute = tk.Button(
            act_frame,
            text="✅ 第二步：确认执行安全复制",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#d97706",
            fg="#ffffff",
            activebackground="#b45309",
            activeforeground="#ffffff",
            relief="flat",
            padx=14,
            pady=9,
            cursor="hand2",
            state="disabled",
            command=self._start_execute,
        )
        self.btn_execute.pack(side="left", padx=(0, 8))

        self.btn_rollback = tk.Button(
            act_frame,
            text="↩️ 按撤销清单回滚",
            font=("Microsoft YaHei UI", 10),
            bg="#64748b",
            fg="#ffffff",
            activebackground="#475569",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=9,
            cursor="hand2",
            command=self._start_rollback,
        )
        self.btn_rollback.pack(side="right")

        # 3b. Independent Safe Source Deduplication Tool Strip
        dedup_frame = tk.Frame(main, bg="#fffbeb", highlightbackground="#fcd34d", highlightthickness=1, padx=10, pady=6)
        dedup_frame.pack(fill="x", pady=(0, 8))
        tk.Label(
            dedup_frame,
            text="🧹 原盘去重工具（独立于复制，绝不永久删除）：",
            bg="#fffbeb",
            fg="#92400e",
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left", padx=(0, 8))

        self.btn_dedup_clean = tk.Button(
            dedup_frame,
            text="🧹 清理原盘重复副本（移入隔离区，可撤销）",
            font=("Microsoft YaHei UI", 9, "bold"),
            bg="#b45309",
            fg="#ffffff",
            activebackground="#92400e",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=5,
            cursor="hand2",
            state="disabled",
            command=self._start_dedup_cleanup,
        )
        self.btn_dedup_clean.pack(side="left", padx=(0, 8))

        self.btn_dedup_restore = tk.Button(
            dedup_frame,
            text="↩️ 一键还原上次清理的重复文件",
            font=("Microsoft YaHei UI", 9),
            bg="#0f766e",
            fg="#ffffff",
            activebackground="#115e59",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=5,
            cursor="hand2",
            command=self._start_dedup_restore,
        )
        self.btn_dedup_restore.pack(side="right")

        # 3c. Preview Cache (thumbs/) Management Strip
        cache_frame = tk.Frame(main, bg="#f0f9ff", highlightbackground="#bae6fd", highlightthickness=1, padx=10, pady=5)
        cache_frame.pack(fill="x", pady=(0, 8))
        tk.Label(
            cache_frame,
            textvariable=self.thumbs_size_var,
            bg="#f0f9ff",
            fg="#0369a1",
            font=("Microsoft YaHei UI", 9, "bold"),
        ).pack(side="left", padx=(0, 10))
        self.btn_clean_thumbs = tk.Button(
            cache_frame,
            text="🧹 清理预览缓存 (thumbs)",
            font=("Microsoft YaHei UI", 9),
            bg="#0284c7",
            fg="#ffffff",
            activebackground="#0369a1",
            activeforeground="#ffffff",
            relief="flat",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._clean_thumbs_cache,
        )
        self.btn_clean_thumbs.pack(side="right")

        # 4. Progress + Log
        prog_frame = tk.Frame(main, bg="#f6f4ef")
        prog_frame.pack(fill="x", pady=(0, 6))
        self.progress = ttk.Progressbar(prog_frame, mode="indeterminate")
        self.progress.pack(fill="x")
        tk.Label(
            prog_frame,
            textvariable=self.status_var,
            bg="#f6f4ef",
            fg="#4b5563",
            font=("Microsoft YaHei UI", 9),
            anchor="w",
        ).pack(fill="x", pady=(3, 0))

        log_frame = tk.LabelFrame(
            main,
            text=" ③ 运行日志 ",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#ffffff",
            fg="#2c2823",
            padx=8,
            pady=6,
        )
        log_frame.pack(fill="both", expand=True)

        self.log_box = scrolledtext.ScrolledText(
            log_frame,
            height=11,
            font=("Consolas", 10),
            bg="#1e2420",
            fg="#e5f2e8",
            insertbackground="#ffffff",
            state="disabled",
            wrap="word",
        )
        self.log_box.pack(fill="both", expand=True)

    # ------------------------------------------------------------------
    # Source & Path Management
    # ------------------------------------------------------------------

    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}\n"

        def _append():
            self.log_box.configure(state="normal")
            self.log_box.insert("end", line)
            self.log_box.see("end")
            self.log_box.configure(state="disabled")

        self.root.after(0, _append)

    def _refresh_source_listbox(self) -> None:
        self.src_listbox.delete(0, "end")
        for p in self.sources:
            self.src_listbox.insert("end", str(p))

    def _add_paths(self, paths: list[Path]) -> None:
        added = 0
        for p in paths:
            rp = p.resolve()
            if rp.exists() and rp not in self.sources:
                self.sources.append(rp)
                added += 1
        if added:
            self._refresh_source_listbox()
            self.last_report = None
            self.btn_execute.configure(state="disabled")
            self._log(f"已添加 {added} 个源路径（当前共 {len(self.sources)} 个）。")

    def _on_files_dropped(self, paths: list[Path]) -> None:
        if self.is_busy:
            return
        self._add_paths(paths)

    def _add_source_dir(self) -> None:
        d = filedialog.askdirectory(title="选择待整理的 Mod 源文件夹")
        if d:
            self._add_paths([Path(d)])

    def _remove_selected_sources(self) -> None:
        sel = list(self.src_listbox.curselection())
        if not sel:
            return
        for idx in reversed(sel):
            self.sources.pop(idx)
        self._refresh_source_listbox()
        self.last_report = None
        self.btn_execute.configure(state="disabled")

    def _clear_sources(self) -> None:
        self.sources.clear()
        self._refresh_source_listbox()
        self.last_report = None
        self.btn_execute.configure(state="disabled")

    def _load_samples(self) -> None:
        cand = [PROJECT_ROOT / "samples" / "new_mods", PROJECT_ROOT / "samples" / "old_sorted"]
        self._add_paths([p for p in cand if p.is_dir()])

    def _pick_output_dir(self) -> None:
        d = filedialog.askdirectory(title="选择新的目标输出文件夹（整理结果将复制到这里）")
        if d:
            self.output_var.set(d)
            self._save_settings()

    def _open_output_dir(self) -> None:
        p = self.output_var.get().strip()
        if p and Path(p).exists():
            os.startfile(p)
        else:
            messagebox.showinfo("提示", "输出目录尚未创建或未选择。")

    def _pick_vanilla_dir(self) -> None:
        d = filedialog.askdirectory(title="选择已解包的 vanilla 原版素材目录")
        if d:
            self.vanilla_var.set(d)
            self._save_settings()

    def _pick_game_mods_dir(self) -> None:
        d = filedialog.askdirectory(title="选择你游戏里的 Mods 文件夹（用于自动学习冷门自制 NPC）")
        if d:
            self.game_mods_var.set(d)
            self._save_settings()

    def _pick_overrides_file(self) -> None:
        f = filedialog.askopenfilename(
            title="选择从 report.html 导出的人工修正清单 (overrides.json)",
            initialdir=str(DEFAULT_REPORT_PATH.parent if DEFAULT_REPORT_PATH.parent.is_dir() else PROJECT_ROOT),
            filetypes=[("人工修正清单 JSON", "*.json")],
        )
        if f:
            self.overrides_var.set(f)

    def _open_report_html(self) -> None:
        if self.last_report_html.is_file():
            webbrowser.open(self.last_report_html.resolve().as_uri())
        else:
            messagebox.showinfo("提示", "还没有生成报告，请先点击「第一步：预演扫描」。")

    # ------------------------------------------------------------------
    # Busy State Helpers
    # ------------------------------------------------------------------

    def _set_busy(self, busy: bool, status_text: str = "", determinate: bool = False) -> None:
        self.is_busy = busy
        state_val = "disabled" if busy else "normal"
        self.btn_dryrun.configure(state=state_val)
        self.btn_rollback.configure(state=state_val)
        self.btn_dedup_restore.configure(state=state_val)
        self.btn_clean_thumbs.configure(state=state_val)
        if busy:
            self.btn_execute.configure(state="disabled")
            self.btn_dedup_clean.configure(state="disabled")
            self.btn_open_report.configure(state="disabled")
            self.progress.configure(mode="determinate" if determinate else "indeterminate", value=0)
            if not determinate:
                self.progress.start(12)
        else:
            self.progress.stop()
            self.progress.configure(mode="determinate", value=100)
            self.btn_open_report.configure(state="normal" if self.last_report_html.is_file() else "disabled")
            self.btn_execute.configure(state="normal" if self.last_report is not None else "disabled")
            self.btn_dedup_clean.configure(state="normal" if self.last_report is not None else "disabled")
        if status_text:
            self.status_var.set(status_text)

    # ------------------------------------------------------------------
    # Step 1: Dry-Run Scan
    # ------------------------------------------------------------------

    def _start_dry_run(self) -> None:
        if not self.sources:
            messagebox.showwarning("请先添加源文件夹", "请把要整理的文件夹拖进窗口，或点击「➕ 添加源文件夹」。")
            return

        self._save_settings()
        self._set_busy(True, "正在预演扫描、解压压缩包、离线解包 XNB 并生成报告...")
        self._log("====== 开始预演扫描 (Dry-Run，绝不修改源文件) ======")

        sources = list(self.sources)
        vanilla = Path(self.vanilla_var.get().strip()) if self.vanilla_var.get().strip() else None
        game_mods = Path(self.game_mods_var.get().strip()) if self.game_mods_var.get().strip() else None
        enable_trans = self.translate_var.get()

        def worker() -> None:
            try:
                classifier = ModClassifier(
                    vanilla_dir=vanilla,
                    game_mods_dir=game_mods,
                    enable_translation=enable_trans,
                )
                if classifier.learned_custom_npcs_count > 0:
                    self._log(f"已从游戏 Mods 目录自动学习 {classifier.learned_custom_npcs_count} 位自制 NPC！")

                report_path = DEFAULT_REPORT_PATH
                thumb_dir = report_path.parent / "thumbs"
                plan_path = report_path.parent / "plan.json"

                report = classifier.scan(sources=sources, thumb_dir=thumb_dir)
                write_plan_json(report, plan_path)
                write_html_report(report, report_path)

                self.last_report = report
                self.last_report_html = report_path

                self._log(f"扫描完成！共识别 {len(report.items)} 条：")
                for cat in Category.ALL_ORDER:
                    cnt = report.stats_by_category.get(cat, 0)
                    if cnt > 0:
                        self._log(f"  - {cat}: {cnt}")
                self._log(
                    f"纯数字盲盒: {report.unknown_number_count} ｜ 重复副本: {report.duplicate_count} ｜ "
                    f"乱码还原: {report.mojibake_fixed_count} ｜ XNB解包: {report.xnb_unpacked_count}"
                )
                self._log(f"可视化报告已生成：{report_path}")

                def done_ui():
                    self._refresh_thumbs_size()
                    self._set_busy(
                        False,
                        f"预演完成（共 {len(report.items)} 条，待确认 {report.stats_by_category.get(Category.NEEDS_REVIEW, 0)} 条）。请先打开报告验货！",
                    )
                    if messagebox.askyesno(
                        "预演完成",
                        f"已识别 {len(report.items)} 个条目（99_待人工确认：{report.stats_by_category.get(Category.NEEDS_REVIEW, 0)} 条，重复副本：{report.duplicate_count} 条）。\n\n是否立即在浏览器打开 HTML 可视化报告验货？",
                    ):
                        self._open_report_html()

                self.root.after(0, done_ui)
            except Exception as exc:
                self._log(f"[错误] 预演扫描失败：{exc}")
                self.root.after(0, lambda: self._set_busy(False, f"预演失败：{exc}"))
                self.root.after(0, lambda e=exc: messagebox.showerror("扫描出错", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Step 2: Safe Execute Copy
    # ------------------------------------------------------------------

    def _start_execute(self) -> None:
        if self.last_report is None:
            messagebox.showwarning("请先预演", "请先运行「第一步：预演扫描」并检查报告。")
            return

        out_str = self.output_var.get().strip()
        if not out_str:
            self._pick_output_dir()
            out_str = self.output_var.get().strip()
            if not out_str:
                return

        target_dir = Path(out_str).resolve()
        for s in self.last_report.sources:
            if target_dir == Path(s).resolve():
                messagebox.showerror("安全拦截", "目标输出目录不能与源目录相同，请选择一个新的空目录！")
                return

        skip_dup = self.skip_dup_var.get()
        ovr_str = self.overrides_var.get().strip()
        if not ovr_str and (self.last_report_html.parent / "overrides.json").is_file():
            ovr_str = str(self.last_report_html.parent / "overrides.json")
            self.overrides_var.set(ovr_str)
        overrides_path = Path(ovr_str).resolve() if ovr_str and Path(ovr_str).is_file() else None

        total = len(self.last_report.items)
        dups = self.last_report.duplicate_count
        will_copy = total - dups if skip_dup else total

        confirm_msg = (
            f"即将执行【安全复制】（只复制，绝不删改任何源文件）：\n\n"
            f"• 拟复制条目数：{will_copy} 条（总识别 {total} 条）\n"
            f"• 重复副本策略：{'跳过 ' + str(dups) + ' 个完全一致的重复副本' if skip_dup else '全部保留（自动防撞名）'}\n"
            f"• 人工修正清单：{overrides_path.name if overrides_path else '未使用'}\n"
            f"• 输出目标目录：{target_dir}\n\n"
            f"执行后会自动生成 JSON/CSV 撤销清单，随时可一键回滚。\n确认开始复制吗？"
        )
        if not messagebox.askyesno("确认执行安全复制", confirm_msg):
            return

        self._save_settings()
        self._set_busy(True, "正在安全复制文件到目标目录...", determinate=True)
        self._log(f"====== 开始安全复制到：{target_dir} ======")
        if overrides_path:
            self._log(f"已加载人工修正清单：{overrides_path}")

        report = self.last_report

        def on_prog(cur: int, tot: int, text: str) -> None:
            pct = (cur / max(1, tot)) * 100.0
            self.root.after(0, lambda: (self.progress.configure(value=pct), self.status_var.set(text)))

        def worker() -> None:
            try:
                summary = execute_copy_plan(
                    report=report,
                    target_dir=target_dir,
                    skip_duplicates=skip_dup,
                    overrides_path=overrides_path,
                    on_progress=on_prog,
                )
                self._log(
                    f"复制完成！文件 {summary.copied_files} 个，完整模组 {summary.copied_dirs} 个，"
                    f"跳过重复 {summary.skipped_duplicates} 个，人工忽略 {summary.skipped_ignored} 个，"
                    f"应用人工修正 {summary.applied_overrides} 条，出错 {summary.errors} 个。"
                )
                self._log(f"撤销清单 (JSON): {summary.manifest_json}")
                self._log(f"撤销清单 (CSV):  {summary.manifest_csv}")

                def done_ui():
                    self._refresh_thumbs_size()
                    self._set_busy(
                        False,
                        f"复制完成！已复制到 {summary.target_dir}（撤销清单已保存至 _sorter_logs/）",
                    )
                    if messagebox.askyesno(
                        "整理完成",
                        f"安全复制已完成！\n\n"
                        f"• 复制散装文件：{summary.copied_files} 个\n"
                        f"• 复制完整模组：{summary.copied_dirs} 个\n"
                        f"• 跳过重复副本：{summary.skipped_duplicates} 个\n"
                        f"• 人工忽略跳过：{summary.skipped_ignored} 个\n"
                        f"• 应用人工修正：{summary.applied_overrides} 条\n"
                        f"• 出错条目：{summary.errors} 个\n\n"
                        f"撤销清单已保存在目标目录的 _sorter_logs 文件夹内。\n是否现在打开整理好的目标文件夹？",
                    ):
                        os.startfile(str(summary.target_dir))

                self.root.after(0, done_ui)
            except Exception as exc:
                self._log(f"[错误] 复制过程异常：{exc}")
                self.root.after(0, lambda: self._set_busy(False, f"复制失败：{exc}"))
                self.root.after(0, lambda e=exc: messagebox.showerror("复制出错", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Rollback
    # ------------------------------------------------------------------

    def _start_rollback(self) -> None:
        init_dir = ""
        out_str = self.output_var.get().strip()
        if out_str and (Path(out_str) / "_sorter_logs").is_dir():
            init_dir = str(Path(out_str) / "_sorter_logs")

        mfile = filedialog.askopenfilename(
            title="选择撤销清单文件 (run_*_manifest.json)",
            initialdir=init_dir or str(PROJECT_ROOT),
            filetypes=[("撤销清单 JSON", "*_manifest.json"), ("JSON 文件", "*.json")],
        )
        if not mfile:
            return

        if not messagebox.askyesno(
            "确认回滚",
            f"将根据以下撤销清单，撤回该次复制到目标目录的文件与模组（绝不影响源文件）：\n\n{mfile}\n\n确认执行回滚吗？",
        ):
            return

        self._set_busy(True, "正在按撤销清单回滚...")
        self._log(f"====== 开始按撤销清单回滚：{mfile} ======")

        def worker() -> None:
            try:
                summary = rollback_from_manifest(Path(mfile))
                self._log(
                    f"回滚完成！撤回文件 {summary.removed_files} 个，撤回完整模组 {summary.removed_dirs} 个，"
                    f"已不存在跳过 {summary.missing_already} 个，错误 {len(summary.errors)} 个。"
                )
                for err in summary.errors:
                    self._log(f"  [警告] {err}")

                def done_ui():
                    self._refresh_thumbs_size()
                    self._set_busy(False, "回滚完成！源文件未受任何影响。")
                    messagebox.showinfo(
                        "回滚完成",
                        f"已撤回文件 {summary.removed_files} 个、完整模组 {summary.removed_dirs} 个。\n"
                        f"（源文件完好无损）",
                    )

                self.root.after(0, done_ui)
            except Exception as exc:
                self._log(f"[错误] 回滚失败：{exc}")
                self.root.after(0, lambda: self._set_busy(False, f"回滚失败：{exc}"))
                self.root.after(0, lambda e=exc: messagebox.showerror("回滚出错", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Preview Cache (thumbs/) Inspection & One-Click Clean
    # ------------------------------------------------------------------

    def _get_thumbs_dir(self) -> Path:
        return self.last_report_html.parent / "thumbs"

    def _calc_thumbs_stats(self) -> tuple[int, int]:
        tdir = self._get_thumbs_dir()
        if not tdir.is_dir():
            return 0, 0
        cnt = 0
        total = 0
        for f in tdir.iterdir():
            if f.is_file():
                try:
                    total += f.stat().st_size
                    cnt += 1
                except OSError:
                    pass
        return cnt, total

    def _refresh_thumbs_size(self) -> None:
        cnt, total = self._calc_thumbs_stats()
        mb = total / (1024 * 1024)
        self.thumbs_size_var.set(f"🖼️ 预览缓存 (thumbs): {cnt} 个文件，占用 {mb:.2f} MB（已启用内容哈希去重与 WebP 瘦身）")

    def _clean_thumbs_cache(self) -> None:
        tdir = self._get_thumbs_dir()
        cnt, total = self._calc_thumbs_stats()
        if cnt == 0:
            messagebox.showinfo("预览缓存已空", f"当前 {tdir} 内没有缓存图片。")
            self._refresh_thumbs_size()
            return
        mb = total / (1024 * 1024)
        if not messagebox.askyesno(
            "确认清理预览缓存",
            f"即将清空网页预览缩略图缓存：\n\n目录：{tdir}\n文件数：{cnt} 个\n占用空间：{mb:.2f} MB\n\n"
            f"• 绝不影响任何 Mod 源文件，也不会清空韩文翻译缓存\n"
            f"• 清理后若需再次看图，重新预演扫描即可自动重建\n\n确认清空吗？",
        ):
            return
        removed = 0
        for f in tdir.iterdir():
            if f.is_file():
                try:
                    f.unlink()
                    removed += 1
                except OSError:
                    pass
        self._refresh_thumbs_size()
        self._log(f"已清空预览缓存 {tdir}：删除 {removed} 个预览图，释放 {mb:.2f} MB。")
        messagebox.showinfo("清理完成", f"已清理 {removed} 个预览缓存文件，释放 {mb:.2f} MB 硬盘空间。")

    # ------------------------------------------------------------------
    # Independent Safe Source Deduplication & 1-Click Restore
    # ------------------------------------------------------------------

    @staticmethod
    def _fmt_bytes(n: int) -> str:
        if n < 1024:
            return f"{n} B"
        if n < 1024 * 1024:
            return f"{n / 1024:.1f} KB"
        if n < 1024 * 1024 * 1024:
            return f"{n / (1024 * 1024):.2f} MB"
        return f"{n / (1024 * 1024 * 1024):.2f} GB"

    def _start_dedup_cleanup(self) -> None:
        if self.last_report is None:
            messagebox.showwarning("请先预演", "请先运行「第一步：预演扫描」检测重复文件。")
            return

        ovr_str = self.overrides_var.get().strip()
        if not ovr_str and (self.last_report_html.parent / "overrides.json").is_file():
            ovr_str = str(self.last_report_html.parent / "overrides.json")
            self.overrides_var.set(ovr_str)
        overrides_path = Path(ovr_str).resolve() if ovr_str and Path(ovr_str).is_file() else None

        plan = plan_source_dedup(self.last_report, overrides_path=overrides_path)
        if not plan.eligible and not plan.skipped:
            messagebox.showinfo("无需清理", "本次扫描结果中没有发现内容完全一致的重复副本！")
            return

        # Open clear preview & confirmation modal
        dlg = tk.Toplevel(self.root)
        dlg.title("清理原盘重复副本 — 安全预览与二次确认")
        dlg.geometry("780x540")
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.configure(bg="#f6f4ef")

        hdr = tk.Frame(dlg, bg="#fffbeb", padx=14, pady=10, highlightbackground="#fcd34d", highlightthickness=1)
        hdr.pack(fill="x", padx=12, pady=(12, 8))
        tk.Label(
            hdr,
            text=(
                f"可安全移走的重复副本：{len(plan.eligible)} 项 ｜ 预计释放空间：{self._fmt_bytes(plan.total_reclaim_bytes)}\n"
                f"因位于多文件压缩包或路径重叠而安全跳过：{len(plan.skipped)} 项（绝不删除压缩包、绝不永久删除文件）"
            ),
            bg="#fffbeb",
            fg="#78350f",
            justify="left",
            font=("Microsoft YaHei UI", 10, "bold"),
        ).pack(anchor="w")

        preview_box = scrolledtext.ScrolledText(dlg, height=16, font=("Consolas", 9), bg="#ffffff", fg="#1f2937")
        preview_box.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        preview_box.insert("end", f"=== 将安全移走的重复副本（共 {len(plan.eligible)} 项，移动前将再次实时核验主本存在且哈希 100% 一致）===\n")
        for idx, c in enumerate(plan.eligible, start=1):
            preview_box.insert(
                "end",
                f"{idx:02d}. [{c.item_kind}] {c.display_name} ({self._fmt_bytes(c.size_bytes)})\n"
                f"    移走副本: {c.source_path}\n"
                f"    保留主本: {c.primary_source_path}\n",
            )
        if plan.skipped:
            preview_box.insert("end", f"\n=== 安全跳过（绝不破坏多文件压缩包，共 {len(plan.skipped)} 项）===\n")
            for idx, s in enumerate(plan.skipped, start=1):
                preview_box.insert(
                    "end",
                    f"{idx:02d}. [{s.item_kind}] {s.display_name} — {s.skip_reason}\n"
                    f"    所在路径: {s.source_path} ({s.archive_origin})\n",
                )
        preview_box.configure(state="disabled")

        mode_var = tk.StringVar(value="quarantine")
        mode_frame = tk.Frame(dlg, bg="#f6f4ef", padx=12)
        mode_frame.pack(fill="x", pady=(0, 8))
        ttk.Radiobutton(
            mode_frame,
            text=f"移入安全隔离区（源目录/{QUARANTINE_DIR_NAME}/<时间戳>/，推荐，支持一键还原）",
            variable=mode_var,
            value="quarantine",
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_frame,
            text="直接移入 Windows 回收站（可从系统回收站手动恢复）",
            variable=mode_var,
            value="recycle_bin",
        ).pack(anchor="w", pady=(2, 0))

        btn_row = tk.Frame(dlg, bg="#f6f4ef", padx=12, pady=8)
        btn_row.pack(fill="x")

        def on_confirm() -> None:
            if not plan.eligible:
                messagebox.showinfo("提示", "没有可移走的独立重复副本（其余均已安全跳过）。", parent=dlg)
                dlg.destroy()
                return
            chosen_mode = mode_var.get()
            mode_label = "安全隔离区（可一键还原）" if chosen_mode == "quarantine" else "Windows 回收站"
            if not messagebox.askyesno(
                "二次确认安全清理",
                f"即将把 {len(plan.eligible)} 项重复副本（约 {self._fmt_bytes(plan.total_reclaim_bytes)}）移入【{mode_label}】。\n\n"
                f"• 移走前将实时重新核验每组主本存在且 SHA-256 哈希 100% 一致\n"
                f"• 绝不做永久删除，并自动生成 dedup_undo 撤销清单\n\n确认执行吗？",
                parent=dlg,
            ):
                return
            dlg.destroy()
            self._run_dedup_worker(plan, chosen_mode)

        tk.Button(
            btn_row,
            text="✅ 确认安全清理（绝不永久删除）",
            font=("Microsoft YaHei UI", 10, "bold"),
            bg="#b45309",
            fg="#ffffff",
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
            state="normal" if plan.eligible else "disabled",
            command=on_confirm,
        ).pack(side="left")
        tk.Button(
            btn_row,
            text="取消",
            font=("Microsoft YaHei UI", 10),
            bg="#e5e7eb",
            fg="#374151",
            relief="flat",
            padx=14,
            pady=7,
            cursor="hand2",
            command=dlg.destroy,
        ).pack(side="right")

    def _run_dedup_worker(self, plan, mode: str) -> None:
        self._set_busy(True, "正在实时核验哈希并安全移走重复副本...", determinate=True)
        self._log(f"====== 开始安全清理原盘重复副本（模式：{mode}）======")
        for s in plan.skipped:
            self._log(f"  [安全跳过] {s.display_name} — {s.skip_reason}")

        def worker() -> None:
            try:
                def on_prog(i: int, tot: int, msg: str) -> None:
                    pct = (i / max(1, tot)) * 100
                    self.root.after(0, lambda p=pct, m=msg: (self.progress.configure(value=p), self.status_var.set(m)))

                summary = execute_source_dedup(plan, mode=mode, on_progress=on_prog)
                if summary.undo_manifest:
                    self.last_dedup_undo_manifest = summary.undo_manifest

                self._log(
                    f"清理完成！成功移走 {summary.moved_count} 项（释放 {self._fmt_bytes(summary.reclaimed_bytes)}），"
                    f"安全跳过 {summary.skipped_count + len(plan.skipped)} 项，错误 {len(summary.errors)} 个。"
                )
                if summary.quarantine_dir:
                    self._log(f"重复隔离区目录：{summary.quarantine_dir}")
                if summary.undo_manifest:
                    self._log(f"一键撤销清单：{summary.undo_manifest}")
                for err in summary.errors:
                    self._log(f"  [警告] {err}")

                def done_ui() -> None:
                    self._set_busy(False, f"原盘去重完成：移走 {summary.moved_count} 项，释放 {self._fmt_bytes(summary.reclaimed_bytes)}。")
                    messagebox.showinfo(
                        "安全清理完成",
                        f"已安全移走重复副本：{summary.moved_count} 项（约 {self._fmt_bytes(summary.reclaimed_bytes)}）\n"
                        f"安全跳过：{summary.skipped_count + len(plan.skipped)} 项\n"
                        f"撤销清单：{summary.undo_manifest}\n\n"
                        f"如需反悔，点击「↩️ 一键还原上次清理的重复文件」即可全部放回原位。",
                    )

                self.root.after(0, done_ui)
            except Exception as exc:
                self._log(f"[错误] 清理重复副本失败：{exc}")
                self.root.after(0, lambda: self._set_busy(False, f"清理失败：{exc}"))
                self.root.after(0, lambda e=exc: messagebox.showerror("清理出错", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _start_dedup_restore(self) -> None:
        manifest_path: Optional[Path] = self.last_dedup_undo_manifest
        if not manifest_path or not manifest_path.is_file():
            # Auto-search latest dedup_undo_*.json in current sources' quarantine dirs
            candidates: list[Path] = []
            for s in self.sources:
                qdir = s / QUARANTINE_DIR_NAME
                if qdir.is_dir():
                    candidates.extend(sorted(qdir.glob("dedup_undo_*.json"), reverse=True))
            if candidates:
                manifest_path = candidates[0]

        if manifest_path and manifest_path.is_file():
            if not messagebox.askyesno(
                "一键还原重复文件",
                f"检测到最近一次清理的撤销清单：\n\n{manifest_path}\n\n是否直接将隔离区内的所有文件一键放回原位？\n（选“否”可手动选择其他撤销清单）",
            ):
                manifest_path = None

        if not manifest_path or not manifest_path.is_file():
            init_dir = str(self.sources[0] / QUARANTINE_DIR_NAME) if self.sources and (self.sources[0] / QUARANTINE_DIR_NAME).is_dir() else str(PROJECT_ROOT)
            picked = filedialog.askopenfilename(
                title="选择重复清理撤销清单 (dedup_undo_*.json)",
                initialdir=init_dir,
                filetypes=[("重复清理撤销清单", "dedup_undo_*.json"), ("JSON 文件", "*.json")],
            )
            if not picked:
                return
            manifest_path = Path(picked)

        self._set_busy(True, "正在从隔离区还原重复文件...")
        self._log(f"====== 开始还原重复隔离区文件：{manifest_path} ======")

        def worker() -> None:
            try:
                summary = restore_from_dedup_manifest(manifest_path)
                self._log(
                    f"还原完成！成功放回原位 {summary.restored_count} 项，"
                    f"原位已存在跳过 {summary.already_exists_count} 项，"
                    f"隔离区缺失 {summary.missing_in_quarantine} 项，错误 {len(summary.errors)} 个。"
                )
                for err in summary.errors:
                    self._log(f"  [警告] {err}")

                def done_ui() -> None:
                    self._set_busy(False, f"还原完成：已放回原位 {summary.restored_count} 项。")
                    messagebox.showinfo(
                        "一键还原完成",
                        f"已从隔离区放回原位：{summary.restored_count} 项\n"
                        f"原位已存在跳过：{summary.already_exists_count} 项\n"
                        f"错误：{len(summary.errors)} 个",
                    )

                self.root.after(0, done_ui)
            except Exception as exc:
                self._log(f"[错误] 还原失败：{exc}")
                self.root.after(0, lambda: self._set_busy(False, f"还原失败：{exc}"))
                self.root.after(0, lambda e=exc: messagebox.showerror("还原出错", str(e)))

        threading.Thread(target=worker, daemon=True).start()


def main() -> int:
    _install_crash_handlers()
    _enable_windows_dpi_awareness()
    root, _dnd_ready = _create_root()

    def _tk_exception_handler(exc_type, exc_value, exc_tb) -> None:
        _handle_uncaught_exception("Tkinter 界面回调异常", exc_type, exc_value, exc_tb)

    root.report_callback_exception = _tk_exception_handler
    ModSorterApp(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
