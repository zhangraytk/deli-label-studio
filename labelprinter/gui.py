"""Minimalist, Apple-style native GUI for Deli FunLabel (得力趣贴贴 Q1A-SS) label printer.

Design philosophy:
- macOS modern liquid-glass / unified titlebar aesthetic (fullsizecontentview).
- Minimalist, restrained, and uncluttered (极简克制风).
- Full Dark Mode (深色模式) and Light Mode (浅色模式) with automatic macOS theme detection.
- Floating physical thermal label stage with realistic multi-layer ambient drop shadow.
- Custom paper types & dimensions (间隙纸、连续纸、黑标纸、自定义宽度与长度).
- Fully editable template contents with interactive layer navigator pills.
- Non-intrusive FD 01 media event handling (compatible third-party paper without modal warnings).
- Apple-style segmented navigation (Text, Stickers, Borders, Templates).
- One-click date generation & expiration date tools.
- Curated official sticker palette + local image import.
- Real-time 1-bit thermal print raster preview.
- Direct 1-click printing without confirmation modal/checkbox.
- Collapsible communication log drawer.
"""
from __future__ import annotations

import sys
from pathlib import Path

# Add project root to sys.path so 'labelprinter' is always importable
ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import importlib
import io
import math
import queue
import re
import subprocess
import threading
import tkinter as tk
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, simpledialog, ttk
from typing import Any, Callable

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageTk
except ImportError:
    Image = ImageDraw = ImageFilter = ImageOps = ImageTk = None  # type: ignore[assignment]

try:
    from labelprinter.canvas_model import (
        CANVAS_HEIGHT,
        CANVAS_WIDTH,
        CanvasModel,
        Element,
        FONT_PRESETS,
        ImageElement,
        ShapeElement,
        StickerElement,
        TextElement,
    )
except ImportError:
    from canvas_model import (  # type: ignore
        CANVAS_HEIGHT,
        CANVAS_WIDTH,
        CanvasModel,
        Element,
        FONT_PRESETS,
        ImageElement,
        ShapeElement,
        StickerElement,
        TextElement,
    )

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
STICKERS_DIR = ASSETS_DIR / "stickers"
# X11 Tk rejects the macOS-only pointinghand cursor.
HAND_CURSOR = "pointinghand" if sys.platform == "darwin" else "hand2"


@dataclass
class Theme:
    name: str  # "light" or "dark"
    bg_window: str
    bg_sidebar: str
    bg_card: str
    bg_card_hover: str
    bg_pill: str
    bg_pill_active: str
    text_main: str
    text_muted: str
    text_light: str
    border: str
    border_light: str
    accent: str
    accent_hover: str
    accent_bg: str
    success: str
    success_bg: str
    warn: str
    warn_bg: str
    danger: str
    danger_bg: str
    canvas_bg: str
    entry_bg: str
    entry_fg: str
    btn_bg: str
    btn_hover: str


# Refined Apple macOS System Palettes
THEME_LIGHT = Theme(
    name="light",
    bg_window="#F5F5F7",
    bg_sidebar="#FFFFFF",
    bg_card="#F8F8FA",
    bg_card_hover="#EFEFF4",
    bg_pill="#EBEBED",
    bg_pill_active="#FFFFFF",
    text_main="#1D1D1F",
    text_muted="#86868B",
    text_light="#A1A1A6",
    border="#E5E5EA",
    border_light="#F2F2F7",
    accent="#0071E3",
    accent_hover="#0077ED",
    accent_bg="#EBF5FF",
    success="#34C759",
    success_bg="#E8F8EE",
    warn="#FF9500",
    warn_bg="#FFF4E5",
    danger="#FF3B30",
    danger_bg="#FFEBEA",
    canvas_bg="#ECECF0",
    entry_bg="#FFFFFF",
    entry_fg="#1D1D1F",
    btn_bg="#F2F2F7",
    btn_hover="#E5E5EA",
)

THEME_DARK = Theme(
    name="dark",
    bg_window="#1C1C1E",
    bg_sidebar="#252528",
    bg_card="#2E2E32",
    bg_card_hover="#38383D",
    bg_pill="#38383D",
    bg_pill_active="#4A4A50",
    text_main="#F5F5F7",
    text_muted="#98989D",
    text_light="#636366",
    border="#3C3C40",
    border_light="#2C2C2E",
    accent="#2997FF",
    accent_hover="#409CFF",
    accent_bg="#173451",
    success="#30D158",
    success_bg="#173822",
    warn="#FF9F0A",
    warn_bg="#3D290F",
    danger="#FF453A",
    danger_bg="#3D1715",
    canvas_bg="#121214",
    entry_bg="#2C2C2E",
    entry_fg="#F5F5F7",
    btn_bg="#333337",
    btn_hover="#424248",
)

# Compatibility aliases
C_SUCCESS = THEME_LIGHT.success
C_DANGER = THEME_LIGHT.danger
C_WARN = THEME_LIGHT.warn

COMMON_SYMBOLS = [
    ("❤️", "爱心"),
    ("⭐", "五角星"),
    ("☕", "咖啡"),
    ("🌸", "花朵"),
    ("🌿", "绿叶"),
    ("🐱", "猫咪"),
    ("🐶", "小狗"),
    ("🏷️", "标签"),
    ("✂️", "剪刀"),
    ("🛒", "购物车"),
    ("📦", "收纳"),
    ("⚠️", "警告"),
    ("✔️", "对勾"),
    ("❌", "叉号"),
    ("❄️", "冷冻"),
    ("🏠", "家居"),
    ("📅", "日历"),
    ("💡", "灵感"),
    ("🔔", "提醒"),
    ("💊", "药品"),
]

PAPER_PRESETS = [
    ("15 × 30 mm (标准间隙纸, 224×96 px)", "15 × 30 mm", 224, 96, 30.0, 15.0, "gap"),
    ("15 × 40 mm (长款间隙纸, 298×96 px)", "15 × 40 mm", 298, 96, 40.0, 15.0, "gap"),
    ("15 × 25 mm (短款间隙纸, 186×96 px)", "15 × 25 mm", 186, 96, 25.0, 15.0, "gap"),
    ("15 × 50 mm (加大间隙纸, 372×96 px)", "15 × 50 mm", 372, 96, 50.0, 15.0, "gap"),
    ("14 × 30 mm (14mm间隙纸, 224×90 px)", "14 × 30 mm", 224, 90, 30.0, 14.0, "gap"),
    ("12 × 30 mm (12mm窄间隙纸, 224×76 px)", "12 × 30 mm", 224, 76, 30.0, 12.0, "gap"),
    ("15 mm 连续纸 (无缝连续出纸, 298×96 px)", "15 mm 连续纸", 298, 96, 40.0, 15.0, "continuous"),
]


def is_macos_dark_mode() -> bool:
    """Detect whether macOS system appearance is set to Dark Mode."""
    try:
        res = subprocess.run(
            ["defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True,
            text=True,
            timeout=1,
        )
        return "dark" in res.stdout.lower()
    except Exception:
        return False


class ModernButton(tk.Label):
    """Clean, flat, borderless Apple-style interactive button without ugly Tk Aqua bevel borders."""

    def __init__(
        self,
        parent: tk.Widget,
        text: str = "",
        command: Callable[[], None] | None = None,
        bg: str = "#F2F2F7",
        fg: str = "#1D1D1F",
        hover_bg: str | None = None,
        active_bg: str | None = None,
        font: tuple[str, int, str] | tuple[str, int] = (".AppleSystemUIFont", 11),
        padx: int = 10,
        pady: int = 5,
        cursor: str = HAND_CURSOR,
        state: str = "normal",
        anchor: str = "center",
        **kwargs,
    ) -> None:
        self._command = command
        self._default_bg = bg
        self._default_fg = fg
        self._hover_bg = hover_bg or bg
        self._active_bg = active_bg or hover_bg or bg
        self._state = state

        super().__init__(
            parent,
            text=text,
            bg=bg,
            fg=fg,
            font=font,
            padx=padx,
            pady=pady,
            cursor=cursor if state != "disabled" else "arrow",
            anchor=anchor,
            relief="flat",
            bd=0,
            highlightthickness=0,
            state=state,
            **kwargs,
        )

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)

    def _on_enter(self, _event: tk.Event) -> None:
        if self._state == "normal":
            super().configure(bg=self._hover_bg)

    def _on_leave(self, _event: tk.Event) -> None:
        if self._state == "normal":
            super().configure(bg=self._default_bg)

    def _on_press(self, _event: tk.Event) -> None:
        if self._state == "normal" and self._command:
            self._command()

    def set_colors(self, bg: str, fg: str, hover_bg: str | None = None) -> None:
        self._default_bg = bg
        self._default_fg = fg
        self._hover_bg = hover_bg or bg
        if self._state == "normal":
            super().configure(bg=bg, fg=fg)

    def set_state(self, state: str, text: str | None = None, bg: str | None = None, fg: str | None = None) -> None:
        self._state = state
        opts: dict[str, Any] = {
            "state": state,
            "cursor": HAND_CURSOR if state == "normal" else "arrow",
        }
        if text is not None:
            opts["text"] = text
        if bg is not None:
            self._default_bg = bg
            opts["bg"] = bg
        if fg is not None:
            self._default_fg = fg
            opts["fg"] = fg
        super().configure(**opts)

    def configure(self, cnf=None, **kwargs):
        if "state" in kwargs:
            self._state = kwargs["state"]
            if "cursor" not in kwargs:
                kwargs["cursor"] = HAND_CURSOR if self._state == "normal" else "arrow"
        elif cnf and isinstance(cnf, dict) and "state" in cnf:
            self._state = cnf["state"]
            if "cursor" not in cnf:
                cnf["cursor"] = HAND_CURSOR if self._state == "normal" else "arrow"
        return super().configure(cnf, **kwargs)

    config = configure

    def __setitem__(self, key: str, value: Any) -> None:
        if key == "state":
            self._state = value
            super().configure(state=value, cursor=HAND_CURSOR if value == "normal" else "arrow")
        else:
            super().__setitem__(key, value)

    def __getitem__(self, key: str) -> Any:
        if key == "state":
            return self._state
        return super().__getitem__(key)

    def cget(self, key: str) -> Any:
        if key == "state":
            return self._state
        return super().cget(key)


class ModernPrinterGUI:
    """Minimalist, restrained macOS-native GUI with Dark Mode and customizable paper types."""

    def __init__(self, root: tk.Tk, *, cli: Any | None = None, core: Any | None = None) -> None:
        self.root = root
        self.root.title("得力趣贴贴 Deli FunLabel")
        self.root.geometry("1160x820")
        self.root.minsize(1000, 700)

        # Detect and set initial macOS theme
        self.theme: Theme = THEME_DARK if is_macos_dark_mode() else THEME_LIGHT

        # Apply macOS unified window styling
        try:
            self.root.wm_attributes(
                "-stylemask",
                ("titled", "closable", "miniaturizable", "resizable", "fullsizecontentview"),
            )
        except Exception:
            pass

        self.root.configure(bg=self.theme.bg_window)

        self.cli = cli or self._load_module("labelprinter.mac_cli", "mac_cli")
        self.core = core or self._load_module("labelprinter.core", "core")

        self._events: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._busy = False
        self._scanning = False
        self._show_log = False

        # Model and Canvas state
        self.model = CanvasModel(width=CANVAS_WIDTH, height=CANVAS_HEIGHT)
        self.scale = 2.5
        self.preview_mode = "design"
        self._preview_photo: Any | None = None
        self._cached_shadow: Any | None = None
        self._cached_shadow_size: tuple[int, int] = (0, 0)
        self._cached_shadow_theme: str = ""
        self._sticker_photos: dict[str, Any] = {}

        # Dragging & Resizing tracking
        self._drag_data: dict[str, Any] = {
            "mode": None,
            "start_x": 0.0,
            "start_y": 0.0,
            "elem_orig_x": 0.0,
            "elem_orig_y": 0.0,
            "elem_orig_w": 0.0,
            "elem_orig_h": 0.0,
        }

        # Connection variables
        self.address = tk.StringVar()
        self.channel = tk.StringVar(value="1")
        self.wait_seconds = tk.StringVar(value="5")
        self.status_text = tk.StringVar(value="就绪")
        self.media_info = tk.StringVar(value="未读取")
        self.scanned_devices: list[dict[str, Any]] = []

        # Inspector variables
        self.prop_text = tk.StringVar(value="")
        self.prop_font_family = tk.StringVar(value="默认黑体")
        self.prop_font_size = tk.IntVar(value=20)
        self.prop_bold = tk.BooleanVar(value=False)
        self.prop_italic = tk.BooleanVar(value=False)
        self.prop_underline = tk.BooleanVar(value=False)
        self.prop_align = tk.StringVar(value="left")
        self.prop_vertical = tk.BooleanVar(value=False)
        self.prop_invert = tk.BooleanVar(value=False)

        # Sticker/Image props
        self.prop_sticker_size = tk.IntVar(value=48)
        self.prop_threshold = tk.IntVar(value=180)
        self.prop_image_dither = tk.BooleanVar(value=False)
        self._element_clipboard: dict[str, Any] | None = None

        # Active Sidebar Tab ("text", "sticker", "shape", "template")
        self.active_tab = "text"

        # Model change listener
        self.model.on_changed.append(self.refresh_canvas)
        self.model.on_changed.append(self._refresh_layer_nav)

        self._configure_styles()
        self._build_ui()
        self._bind_shortcuts()
        self._poll_events()

        # Apply default template and focus text editor
        self.model.apply_template("姓名贴", STICKERS_DIR)
        self.switch_tab("text")

        # Kick off background Bluetooth scan
        self.root.after(300, self.scan_bluetooth)

    @staticmethod
    def _load_module(*names: str) -> Any | None:
        for name in names:
            try:
                return importlib.import_module(name)
            except Exception:
                continue
        return None

    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        t = self.theme
        style.configure("TCombobox", fieldbackground=t.entry_bg, background=t.bg_card, foreground=t.entry_fg)
        style.configure("TScale", background=t.bg_sidebar, troughcolor=t.border, sliderrelief="flat")
        style.configure("TCheckbutton", background=t.bg_sidebar, foreground=t.text_main, font=(".AppleSystemUIFont", 11))
        style.configure("TRadiobutton", background=t.bg_sidebar, foreground=t.text_main, font=(".AppleSystemUIFont", 11))

    # --- UI Construction ---

    def _build_ui(self) -> None:
        t = self.theme
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)

        # --- 1. Top Navigation & Connection Bar ---
        self.top_bar = tk.Frame(self.root, bg=t.bg_window, height=48, padx=16, pady=10)
        self.top_bar.grid(row=0, column=0, sticky="ew")
        self.top_bar.columnconfigure(1, weight=1)

        # Left Branding & Paper Type Badge
        brand_frame = tk.Frame(self.top_bar, bg=t.bg_window)
        brand_frame.grid(row=0, column=0, sticky="w")

        self.lbl_title = tk.Label(
            brand_frame,
            text="得力趣贴贴",
            font=(".AppleSystemUIFont", 13, "bold"),
            fg=t.text_main,
            bg=t.bg_window,
        )
        self.lbl_title.pack(side="left")

        # Clickable Custom Paper Type Badge Button
        self.paper_btn = ModernButton(
            brand_frame,
            text="📄 15×30mm · 间隙纸 ▾",
            font=(".AppleSystemUIFont", 10, "bold"),
            bg=t.bg_pill,
            fg=t.text_muted,
            hover_bg=t.border,
            padx=8,
            pady=3,
            command=self.open_paper_dialog,
        )
        self.paper_btn.pack(side="left", padx=10)

        # Middle Connection Tools
        self.conn_frame = tk.Frame(self.top_bar, bg=t.bg_window)
        self.conn_frame.grid(row=0, column=1, sticky="w", padx=(12, 0))

        self.device_combo = ttk.Combobox(self.conn_frame, textvariable=self.address, width=28)
        self.device_combo.pack(side="left", padx=(0, 6))
        self.device_combo.bind("<<ComboboxSelected>>", self._on_device_selected)

        self.scan_btn = ModernButton(
            self.conn_frame,
            text="🔍 扫描",
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            padx=8,
            pady=3,
            command=self.scan_bluetooth,
        )
        self.scan_btn.pack(side="left", padx=2)

        self.test_conn_btn = ModernButton(
            self.conn_frame,
            text="⚡ 测试连接",
            font=(".AppleSystemUIFont", 11, "bold"),
            bg=t.accent_bg,
            fg=t.accent,
            hover_bg=t.accent,
            padx=8,
            pady=3,
            command=self.test_connection,
        )
        self.test_conn_btn.pack(side="left", padx=2)

        self.status_btn = ModernButton(
            self.conn_frame,
            text="🏷️ 读取耗材",
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            padx=8,
            pady=3,
            command=self.check_status,
        )
        self.status_btn.pack(side="left", padx=2)

        self.media_badge = tk.Label(
            self.conn_frame,
            textvariable=self.media_info,
            font=(".AppleSystemUIFont", 10),
            fg=t.text_muted,
            bg=t.bg_window,
            padx=6,
        )
        self.media_badge.pack(side="left")

        # Right Actions: Status Pill, Theme Toggle, Log Toggle
        self.top_right = tk.Frame(self.top_bar, bg=t.bg_window)
        self.top_right.grid(row=0, column=2, sticky="e")

        self.conn_pill = tk.Label(
            self.top_right,
            text="● 待连接",
            font=(".AppleSystemUIFont", 11, "bold"),
            fg=t.text_muted,
            bg=t.bg_pill,
            padx=10,
            pady=3,
        )
        self.conn_pill.pack(side="left", padx=6)

        # Theme Switch Button (☀️ 浅色 / 🌙 深色)
        theme_icon = "☀️ 浅色" if t.name == "dark" else "🌙 深色"
        self.theme_btn = ModernButton(
            self.top_right,
            text=theme_icon,
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            padx=8,
            pady=3,
            command=self.toggle_theme,
        )
        self.theme_btn.pack(side="left", padx=3)

        self.log_toggle_btn = ModernButton(
            self.top_right,
            text="📋 日志",
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_muted,
            hover_bg=t.btn_hover,
            padx=8,
            pady=3,
            command=self.toggle_log_drawer,
        )
        self.log_toggle_btn.pack(side="left")

        # --- 2. Main Workspace Split View ---
        self.body = tk.Frame(self.root, bg=t.bg_window)
        self.body.grid(row=1, column=0, sticky="nsew", padx=16, pady=(4, 12))
        self.body.columnconfigure(1, weight=1)
        self.body.rowconfigure(0, weight=1)

        # Left Sidebar (Width ~ 360)
        self.sidebar = tk.Frame(self.body, bg=t.bg_sidebar, width=360, highlightthickness=1, highlightbackground=t.border)
        self.sidebar.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.sidebar.columnconfigure(0, weight=1)
        self.sidebar.rowconfigure(1, weight=1)
        self.sidebar.pack_propagate(False)

        # Right Stage
        self.stage = tk.Frame(self.body, bg=t.bg_window)
        self.stage.grid(row=0, column=1, sticky="nsew")
        self.stage.columnconfigure(0, weight=1)
        self.stage.rowconfigure(2, weight=1)

        self._build_sidebar_content()
        self._build_stage_content()

    def _build_sidebar_content(self) -> None:
        t = self.theme
        # 1. Segmented Control Pill Container
        self.seg_container = tk.Frame(self.sidebar, bg=t.bg_pill, padx=3, pady=3)
        self.seg_container.grid(row=0, column=0, sticky="ew", padx=14, pady=12)
        self.seg_container.columnconfigure((0, 1, 2, 3), weight=1)

        self.tab_buttons: dict[str, tk.Label] = {}
        tabs = [("text", "📝 文本"), ("sticker", "😊 贴纸"), ("shape", "🔲 边框"), ("template", "🎨 模板")]

        for idx, (key, title) in enumerate(tabs):
            btn = tk.Label(
                self.seg_container,
                text=title,
                font=(".AppleSystemUIFont", 11, "bold" if key == "text" else "normal"),
                bg=t.bg_pill_active if key == "text" else t.bg_pill,
                fg=t.text_main if key == "text" else t.text_muted,
                padx=6,
                pady=5,
                cursor=HAND_CURSOR,
            )
            btn.grid(row=0, column=idx, sticky="ew", padx=1)
            btn.bind("<Button-1>", lambda _e, k=key: self.switch_tab(k))
            self.tab_buttons[key] = btn

        # 2. Dynamic Content Area
        self.tab_panel_container = tk.Frame(self.sidebar, bg=t.bg_sidebar)
        self.tab_panel_container.grid(row=1, column=0, sticky="nsew", padx=14, pady=0)
        self.tab_panel_container.columnconfigure(0, weight=1)
        self.tab_panel_container.rowconfigure(0, weight=1)

        self.tab_frames: dict[str, tk.Frame] = {
            "text": tk.Frame(self.tab_panel_container, bg=t.bg_sidebar),
            "sticker": tk.Frame(self.tab_panel_container, bg=t.bg_sidebar),
            "shape": tk.Frame(self.tab_panel_container, bg=t.bg_sidebar),
            "template": tk.Frame(self.tab_panel_container, bg=t.bg_sidebar),
        }

        self._build_panel_text(self.tab_frames["text"])
        self._build_panel_sticker(self.tab_frames["sticker"])
        self._build_panel_shape(self.tab_frames["shape"])
        self._build_panel_template(self.tab_frames["template"])

        self.switch_tab("text")

        # 3. Bottom Action Area: Prominent Print Button
        self.bottom_box = tk.Frame(self.sidebar, bg=t.bg_sidebar, pady=12)
        self.bottom_box.grid(row=2, column=0, sticky="ew", padx=14)
        self.bottom_box.columnconfigure((0, 1), weight=1)

        self.print_button = ModernButton(
            self.bottom_box,
            text="🖨️ 打印标签",
            font=(".AppleSystemUIFont", 13, "bold"),
            bg=t.accent,
            fg="#FFFFFF",
            hover_bg=t.accent_hover,
            pady=10,
            command=self.print_label,
        )
        self.print_button.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        self.batch_print_button = ModernButton(
            self.bottom_box, text="📚 批量打印…", command=self.batch_print,
            bg=t.btn_bg, fg=t.text_main, hover_bg=t.btn_hover,
        )
        self.batch_print_button.grid(row=1, column=0, columnspan=2, sticky="ew")

        self.btn_export = ModernButton(
            self.bottom_box,
            text="💾 导出图片",
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=5,
            command=self.save_preview_image,
        )
        self.btn_export.grid(row=2, column=0, sticky="ew", padx=(0, 4))

        self.btn_clear = ModernButton(
            self.bottom_box,
            text="🧹 清空",
            font=(".AppleSystemUIFont", 11),
            bg=t.btn_bg,
            fg=t.text_muted,
            hover_bg=t.btn_hover,
            pady=5,
            command=self.clear_canvas,
        )
        self.btn_clear.grid(row=2, column=1, sticky="ew", padx=(4, 0))

    def switch_tab(self, key: str) -> None:
        self.active_tab = key
        t = self.theme
        for k, btn in self.tab_buttons.items():
            if k == key:
                btn.configure(bg=t.bg_pill_active, fg=t.text_main, font=(".AppleSystemUIFont", 11, "bold"))
            else:
                btn.configure(bg=t.bg_pill, fg=t.text_muted, font=(".AppleSystemUIFont", 11, "normal"))

        for k, frame in self.tab_frames.items():
            if k == key:
                frame.grid(row=0, column=0, sticky="nsew")
            else:
                frame.grid_forget()

    # --- Sidebar Tab 1: Typography & One-Click Dates ---

    def _build_panel_text(self, parent: tk.Frame) -> None:
        t = self.theme
        parent.columnconfigure(0, weight=1)

        btn_add = ModernButton(
            parent,
            text="➕ 添加新文字",
            font=(".AppleSystemUIFont", 11, "bold"),
            bg=t.accent_bg,
            fg=t.accent,
            hover_bg=t.accent,
            pady=6,
            command=self.add_text_element,
        )
        btn_add.pack(fill="x", pady=(0, 8))

        # Date Generation Card
        date_card = tk.Frame(parent, bg=t.bg_card, padx=8, pady=8, highlightthickness=1, highlightbackground=t.border_light)
        date_card.pack(fill="x", pady=(0, 10))
        date_card.columnconfigure((0, 1), weight=1)

        lbl_date_header = tk.Label(
            date_card,
            text="📅 一键插入当前日期",
            font=(".AppleSystemUIFont", 11, "bold"),
            fg=t.text_main,
            bg=t.bg_card,
        )
        lbl_date_header.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))

        btn_today = ModernButton(
            date_card,
            text="📅 今天日期",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("today"),
        )
        btn_today.grid(row=1, column=0, sticky="ew", padx=(0, 3), pady=2)

        btn_time = ModernButton(
            date_card,
            text="🕒 当前时间",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("datetime"),
        )
        btn_time.grid(row=1, column=1, sticky="ew", padx=(3, 0), pady=2)

        btn_open = ModernButton(
            date_card,
            text="开封日期",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("opened"),
        )
        btn_open.grid(row=2, column=0, sticky="ew", padx=(0, 3), pady=2)

        btn_cn = ModernButton(
            date_card,
            text="中文日期",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("chinese"),
        )
        btn_cn.grid(row=2, column=1, sticky="ew", padx=(3, 0), pady=2)

        btn_exp7 = ModernButton(
            date_card,
            text="保质 +7天",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("exp7"),
        )
        btn_exp7.grid(row=3, column=0, sticky="ew", padx=(0, 3), pady=2)

        btn_exp30 = ModernButton(
            date_card,
            text="保质 +30天",
            font=(".AppleSystemUIFont", 10),
            bg=t.btn_bg,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=4,
            command=lambda: self.insert_date("exp30"),
        )
        btn_exp30.grid(row=3, column=1, sticky="ew", padx=(3, 0), pady=2)

        # Text input area
        lbl_content = tk.Label(parent, text="文字内容 (直接编辑):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar)
        lbl_content.pack(anchor="w", pady=(2, 4))

        self.text_editor = tk.Text(
            parent,
            height=3,
            wrap="word",
            font=(".AppleSystemUIFont", 12),
            bg=t.entry_bg,
            fg=t.entry_fg,
            insertbackground=t.text_main,
            highlightthickness=1,
            highlightbackground=t.border,
            highlightcolor=t.accent,
            bd=0,
            padx=8,
            pady=6,
            undo=True,
        )
        self.text_editor.pack(fill="x", pady=(0, 8))
        self.text_editor.bind("<KeyRelease>", self._on_text_content_change)

        # Font Family Row
        row_font = tk.Frame(parent, bg=t.bg_sidebar)
        row_font.pack(fill="x", pady=4)
        tk.Label(row_font, text="字体", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        font_box = ttk.Combobox(
            row_font,
            textvariable=self.prop_font_family,
            values=list(FONT_PRESETS.keys()),
            state="readonly",
            width=15,
        )
        font_box.pack(side="right")
        font_box.bind("<<ComboboxSelected>>", lambda _e: self._update_selected_text())

        # Font Size Slider Row
        row_size = tk.Frame(parent, bg=t.bg_sidebar)
        row_size.pack(fill="x", pady=4)
        tk.Label(row_size, text="字号", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        lbl_size_val = tk.Label(row_size, textvariable=self.prop_font_size, font=(".AppleSystemUIFont", 10), fg=t.text_muted, bg=t.bg_sidebar, width=3)
        lbl_size_val.pack(side="right")
        slider = ttk.Scale(
            row_size,
            from_=8,
            to=44,
            variable=self.prop_font_size,
            command=lambda _v: self._update_selected_text(),
        )
        slider.pack(side="right", fill="x", expand=True, padx=6)

        # Formatting Pill Bar
        row_toggles = tk.Frame(parent, bg=t.bg_sidebar)
        row_toggles.pack(fill="x", pady=6)
        ttk.Checkbutton(row_toggles, text="加粗", variable=self.prop_bold, command=self._update_selected_text).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(row_toggles, text="下划线", variable=self.prop_underline, command=self._update_selected_text).pack(side="left", padx=8)
        ttk.Checkbutton(row_toggles, text="反色底条", variable=self.prop_invert, command=self._update_selected_text).pack(side="left", padx=8)

        # Alignment & Orientation
        row_align = tk.Frame(parent, bg=t.bg_sidebar)
        row_align.pack(fill="x", pady=4)
        tk.Label(row_align, text="对齐", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        ttk.Radiobutton(row_align, text="左", value="left", variable=self.prop_align, command=self._update_selected_text).pack(side="left", padx=(10, 4))
        ttk.Radiobutton(row_align, text="中", value="center", variable=self.prop_align, command=self._update_selected_text).pack(side="left", padx=4)
        ttk.Radiobutton(row_align, text="右", value="right", variable=self.prop_align, command=self._update_selected_text).pack(side="left", padx=4)

        ttk.Checkbutton(row_align, text="竖排", variable=self.prop_vertical, command=self._update_selected_text).pack(side="right")

    # --- Sidebar Tab 2: Stickers & Custom Images ---

    def _build_panel_sticker(self, parent: tk.Frame) -> None:
        t = self.theme
        parent.columnconfigure(0, weight=1)

        btn_import = ModernButton(
            parent,
            text="📁 导入本地图片/贴纸...",
            font=(".AppleSystemUIFont", 11, "bold"),
            bg=t.accent_bg,
            fg=t.accent,
            hover_bg=t.accent,
            pady=6,
            command=self.import_custom_image,
        )
        btn_import.pack(fill="x", pady=(0, 8))

        row_size = tk.Frame(parent, bg=t.bg_sidebar)
        row_size.pack(fill="x", pady=3)
        tk.Label(row_size, text="尺寸", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        ttk.Scale(row_size, from_=16, to=80, variable=self.prop_sticker_size, command=lambda _v: self._update_selected_sticker()).pack(side="right", fill="x", expand=True, padx=6)

        row_thresh = tk.Frame(parent, bg=t.bg_sidebar)
        row_thresh.pack(fill="x", pady=3)
        tk.Label(row_thresh, text="黑白阈值", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        ttk.Scale(row_thresh, from_=50, to=230, variable=self.prop_threshold, command=lambda _v: self._update_selected_sticker()).pack(side="right", fill="x", expand=True, padx=6)
        tk.Checkbutton(
            parent, text="图片抖动处理（关闭=纯阈值黑白）", variable=self.prop_image_dither,
            command=self._update_selected_sticker, bg=t.bg_sidebar, fg=t.text_main,
            activebackground=t.bg_sidebar, selectcolor=t.bg_card, anchor="w",
        ).pack(fill="x", pady=(3, 6))

        tk.Label(parent, text="官方表情包 (点击插入):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", pady=(10, 4))

        sticker_frame = tk.Frame(parent, bg=t.bg_sidebar)
        sticker_frame.pack(fill="x", pady=2)

        col = 0
        row = 0
        if STICKERS_DIR.exists():
            for sticker_path in sorted(STICKERS_DIR.glob("*.png")):
                if len(self._sticker_photos) > 24:
                    break
                try:
                    img = Image.open(sticker_path).convert("RGBA").resize((32, 32), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(img)
                    self._sticker_photos[sticker_path.name] = photo

                    btn = tk.Label(
                        sticker_frame,
                        image=photo,
                        relief="flat",
                        bg=t.bg_card,
                        bd=0,
                        padx=3,
                        pady=3,
                        cursor=HAND_CURSOR,
                    )
                    btn.bind("<Button-1>", lambda _e, p=sticker_path: self.add_file_sticker(p))
                    btn.grid(row=row, column=col, padx=3, pady=3)
                    col += 1
                    if col >= 6:
                        col = 0
                        row += 1
                except Exception:
                    continue

        tk.Label(parent, text="精选标记与符号:", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", pady=(10, 4))

        sym_frame = tk.Frame(parent, bg=t.bg_sidebar)
        sym_frame.pack(fill="x", pady=2)

        s_col = 0
        s_row = 0
        for sym, name in COMMON_SYMBOLS:
            s_btn = ModernButton(
                sym_frame,
                text=sym,
                font=(".AppleSystemUIFont", 13),
                bg=t.bg_card,
                fg=t.text_main,
                hover_bg=t.btn_hover,
                padx=4,
                pady=2,
                command=lambda s=sym, n=name: self.add_symbol_sticker(s, n),
            )
            s_btn.grid(row=s_row, column=s_col, padx=2, pady=2)
            s_col += 1
            if s_col >= 7:
                s_col = 0
                s_row += 1

    # --- Sidebar Tab 3: Borders & Shapes ---

    def _build_panel_shape(self, parent: tk.Frame) -> None:
        t = self.theme
        parent.columnconfigure(0, weight=1)

        tk.Label(parent, text="边框样式 (围绕标签四周):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", pady=(2, 6))

        border_grid = tk.Frame(parent, bg=t.bg_sidebar)
        border_grid.pack(fill="x", pady=2)
        border_grid.columnconfigure((0, 1), weight=1)

        borders = [
            ("🔲 圆角外框", "rounded_rect"),
            ("⏹️ 直角外框", "border_rect"),
            ("╎╎ 虚线外框", "dashed_rect"),
            ("🏷️ 顶部反色条", "header_band"),
        ]

        for idx, (label, kind) in enumerate(borders):
            btn = ModernButton(
                border_grid,
                text=label,
                font=(".AppleSystemUIFont", 11),
                bg=t.bg_card,
                fg=t.text_main,
                hover_bg=t.btn_hover,
                pady=6,
                command=lambda k=kind: self.add_frame(k),
            )
            btn.grid(row=idx // 2, column=idx % 2, padx=3, pady=3, sticky="ew")

        tk.Label(parent, text="分割线与条纹:", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", pady=(12, 6))

        btn_div_h = ModernButton(
            parent,
            text="➖ 添加横向分割线",
            font=(".AppleSystemUIFont", 11),
            bg=t.bg_card,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=6,
            command=lambda: self.add_divider("divider_h"),
        )
        btn_div_h.pack(fill="x", pady=2)

        btn_div_v = ModernButton(
            parent,
            text="┃ 添加纵向分割线",
            font=(".AppleSystemUIFont", 11),
            bg=t.bg_card,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            pady=6,
            command=lambda: self.add_divider("divider_v"),
        )
        btn_div_v.pack(fill="x", pady=2)

    # --- Sidebar Tab 4: Minimalist Templates ---

    def _build_panel_template(self, parent: tk.Frame) -> None:
        t = self.theme
        parent.columnconfigure(0, weight=1)

        tk.Label(parent, text="一键套用常用场景 (套用后可自由修改文字):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", pady=(2, 8))

        templates = [
            ("🏷️ 姓名贴 (卡通萌趣)", "姓名贴"),
            ("🥛 食品保质期 (自动日期)", "食品保质期"),
            ("☕ 厨房调料收纳", "厨房收纳"),
            ("📦 数码收纳整理箱", "收纳整理"),
            ("⚠️ 警示提示 (小心烫手)", "警示提示"),
            ("🔤 极简文字居中", "极简文字"),
        ]

        for title, key in templates:
            btn = ModernButton(
                parent,
                text=title,
                font=(".AppleSystemUIFont", 11),
                bg=t.bg_card,
                fg=t.text_main,
                hover_bg=t.btn_hover,
                pady=6,
                anchor="w",
                padx=10,
                command=lambda k=key: self._apply_template_and_edit(k),
            )
            btn.pack(fill="x", pady=3)

    def _apply_template_and_edit(self, key: str) -> None:
        """Apply a template, auto-select primary text, and immediately open it for editing!"""
        self.model.apply_template(key, STICKERS_DIR)
        self.switch_tab("text")
        self.text_editor.focus_set()
        self.text_editor.tag_add("sel", "1.0", "end")
        self._append_log(f"已套用模板: {key}，文字内容已激活，可直接修改")

    apply_template = _apply_template_and_edit

    # --- Right Stage: Floating Canvas & Controls ---

    def _build_stage_content(self) -> None:
        t = self.theme

        # 1. Floating Stage Header
        self.stage_header = tk.Frame(self.stage, bg=t.bg_window, height=36)
        self.stage_header.grid(row=0, column=0, sticky="ew", pady=(0, 4))

        self.btn_undo = ModernButton(self.stage_header, text="↩ 撤销", font=(".AppleSystemUIFont", 11), bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card, command=self.model.undo)
        self.btn_undo.pack(side="left", padx=2)

        self.btn_redo = ModernButton(self.stage_header, text="↪ 重做", font=(".AppleSystemUIFont", 11), bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card, command=self.model.redo)
        self.btn_redo.pack(side="left", padx=2)

        self.btn_center_h = ModernButton(self.stage_header, text="🎯 居中", font=(".AppleSystemUIFont", 11), bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card, command=self.model.center_selected_horizontal)
        self.btn_center_h.pack(side="left", padx=6)

        self.btn_dup = ModernButton(self.stage_header, text="📋 复制", font=(".AppleSystemUIFont", 11), bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card, command=self.model.duplicate_selected)
        self.btn_dup.pack(side="left", padx=2)

        self.btn_del = ModernButton(self.stage_header, text="🗑️ 删除", font=(".AppleSystemUIFont", 11), bg=t.bg_window, fg=t.text_muted, hover_bg=t.bg_card, command=self.model.remove_selected)
        self.btn_del.pack(side="left", padx=2)

        self.btn_thermal_toggle = ModernButton(
            self.stage_header,
            text="👁 查看热敏点阵效果",
            font=(".AppleSystemUIFont", 11),
            bg=t.bg_sidebar,
            fg=t.text_main,
            hover_bg=t.btn_hover,
            padx=8,
            pady=2,
            command=self.toggle_preview_mode,
        )
        self.btn_thermal_toggle.pack(side="right")

        # 2. Interactive Layer / Element Navigator Row
        self.layer_bar = tk.Frame(self.stage, bg=t.bg_window, height=28)
        self.layer_bar.grid(row=1, column=0, sticky="ew", pady=(0, 6))

        lbl_layer_title = tk.Label(self.layer_bar, text="画布图层:", font=(".AppleSystemUIFont", 9, "bold"), fg=t.text_muted, bg=t.bg_window)
        lbl_layer_title.pack(side="left", padx=(4, 6))

        self.layer_pill_container = tk.Frame(self.layer_bar, bg=t.bg_window)
        self.layer_pill_container.pack(side="left", fill="x", expand=True)

        # 3. Canvas Stage Viewport
        self.canvas_container = tk.Frame(self.stage, bg=t.canvas_bg)
        self.canvas_container.grid(row=2, column=0, sticky="nsew")
        self.canvas_container.columnconfigure(0, weight=1)
        self.canvas_container.rowconfigure(0, weight=1)

        self.canvas = tk.Canvas(self.canvas_container, bg=t.canvas_bg, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")

        # Mouse Interaction
        self.canvas.bind("<Button-1>", self._on_canvas_press)
        self.canvas.bind("<Double-Button-1>", self._on_canvas_double_click)
        self.canvas.bind("<B1-Motion>", self._on_canvas_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_release)
        self.canvas.bind("<Motion>", self._on_canvas_motion)

        # 4. Bottom Status Bar & Collapsible Log Drawer
        self.bottom_bar = tk.Frame(self.stage, bg=t.bg_window)
        self.bottom_bar.grid(row=3, column=0, sticky="ew", pady=(6, 0))
        self.bottom_bar.columnconfigure(0, weight=1)

        self.status_bar_lbl = tk.Label(
            self.bottom_bar,
            textvariable=self.status_text,
            font=(".AppleSystemUIFont", 10),
            fg=t.text_muted,
            bg=t.bg_window,
            anchor="w",
        )
        self.status_bar_lbl.grid(row=0, column=0, sticky="w")

        self.log_drawer = tk.Frame(self.stage, bg=t.bg_sidebar, highlightthickness=1, highlightbackground=t.border)
        self.log_drawer.columnconfigure(0, weight=1)

        self.log_text = tk.Text(
            self.log_drawer,
            height=5,
            state="disabled",
            font=("Menlo", 10),
            bg=t.bg_sidebar,
            fg=t.text_main,
            bd=0,
            padx=8,
            pady=6,
        )
        self.log_text.grid(row=0, column=0, sticky="nsew")

        btn_clear_log = ModernButton(
            self.log_drawer,
            text="清空",
            font=(".AppleSystemUIFont", 9),
            bg=t.btn_bg,
            fg=t.text_muted,
            hover_bg=t.btn_hover,
            command=self.clear_log,
        )
        btn_clear_log.grid(row=0, column=1, sticky="ne", padx=6, pady=6)

    def _refresh_layer_nav(self) -> None:
        """Render horizontal clickable element pills for instant selection and editing."""
        if not hasattr(self, "layer_pill_container"):
            return
        t = self.theme
        for widget in self.layer_pill_container.winfo_children():
            widget.destroy()

        selected = self.model.get_selected()
        for elem in self.model.elements:
            # Build representative short label
            if isinstance(elem, TextElement):
                title = f"📝 {elem.text[:8].replace(chr(10), ' ')}" or "📝 文字"
            elif isinstance(elem, StickerElement):
                title = f"😊 {elem.name}" if elem.name else f"😊 {elem.symbol}"
            elif isinstance(elem, ShapeElement):
                title = f"🔲 {elem.shape_type}"
            elif isinstance(elem, ImageElement):
                title = "🖼️ 图片"
            else:
                title = f"🏷️ {elem.type}"

            is_sel = (selected and selected.id == elem.id)
            btn = ModernButton(
                self.layer_pill_container,
                text=title,
                font=(".AppleSystemUIFont", 9, "bold" if is_sel else "normal"),
                bg=t.accent_bg if is_sel else t.bg_card,
                fg=t.accent if is_sel else t.text_muted,
                hover_bg=t.border,
                padx=6,
                pady=1,
                command=lambda eid=elem.id: self._select_element_by_id(eid),
            )
            btn.pack(side="left", padx=2)

    def _select_element_by_id(self, elem_id: str) -> None:
        self.model.selected_id = elem_id
        elem = self.model.get_selected()
        if isinstance(elem, TextElement):
            self.switch_tab("text")
            self.text_editor.focus_set()
        elif isinstance(elem, (StickerElement, ImageElement)):
            self.switch_tab("sticker")
        elif isinstance(elem, ShapeElement):
            self.switch_tab("shape")
        self.refresh_canvas()

    def toggle_theme(self) -> None:
        """Switch between Light Mode and Dark Mode."""
        self.theme = THEME_LIGHT if self.theme.name == "dark" else THEME_DARK
        self._apply_theme()
        self._append_log(f"已切换至{'深色模式' if self.theme.name == 'dark' else '浅色模式'}")

    def _apply_theme(self) -> None:
        t = self.theme
        self.root.configure(bg=t.bg_window)
        self.top_bar.configure(bg=t.bg_window)
        self.lbl_title.configure(fg=t.text_main, bg=t.bg_window)
        self.paper_btn.set_colors(bg=t.bg_pill, fg=t.text_muted, hover_bg=t.border)
        self.conn_frame.configure(bg=t.bg_window)
        self.scan_btn.set_colors(bg=t.btn_bg, fg=t.text_main, hover_bg=t.btn_hover)
        self.test_conn_btn.set_colors(bg=t.accent_bg, fg=t.accent, hover_bg=t.accent)
        self.status_btn.set_colors(bg=t.btn_bg, fg=t.text_main, hover_bg=t.btn_hover)
        self.media_badge.configure(fg=t.text_muted, bg=t.bg_window)
        self.top_right.configure(bg=t.bg_window)
        self.conn_pill.configure(bg=t.bg_pill)
        self.theme_btn.configure(text="☀️ 浅色" if t.name == "dark" else "🌙 深色")
        self.theme_btn.set_colors(bg=t.btn_bg, fg=t.text_main, hover_bg=t.btn_hover)
        self.log_toggle_btn.set_colors(bg=t.btn_bg, fg=t.text_muted, hover_bg=t.btn_hover)
        self.body.configure(bg=t.bg_window)
        self.sidebar.configure(bg=t.bg_sidebar, highlightbackground=t.border)
        self.stage.configure(bg=t.bg_window)
        self.stage_header.configure(bg=t.bg_window)
        self.layer_bar.configure(bg=t.bg_window)
        self.layer_pill_container.configure(bg=t.bg_window)
        self.canvas_container.configure(bg=t.canvas_bg)
        self.canvas.configure(bg=t.canvas_bg)
        self.bottom_bar.configure(bg=t.bg_window)
        self.status_bar_lbl.configure(fg=t.text_muted, bg=t.bg_window)
        self.log_drawer.configure(bg=t.bg_sidebar, highlightbackground=t.border)
        self.log_text.configure(bg=t.bg_sidebar, fg=t.text_main)
        self.text_editor.configure(bg=t.entry_bg, fg=t.entry_fg, insertbackground=t.text_main, highlightbackground=t.border)
        self.btn_export.set_colors(bg=t.btn_bg, fg=t.text_main, hover_bg=t.btn_hover)
        self.btn_clear.set_colors(bg=t.btn_bg, fg=t.text_muted, hover_bg=t.btn_hover)
        self.btn_undo.set_colors(bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card)
        self.btn_redo.set_colors(bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card)
        self.btn_center_h.set_colors(bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card)
        self.btn_dup.set_colors(bg=t.bg_window, fg=t.text_main, hover_bg=t.bg_card)
        self.btn_del.set_colors(bg=t.bg_window, fg=t.text_muted, hover_bg=t.bg_card)
        self.btn_thermal_toggle.set_colors(bg=t.bg_sidebar, fg=t.text_main, hover_bg=t.btn_hover)
        self._configure_styles()
        self.switch_tab(self.active_tab)
        self.refresh_canvas()

    def open_paper_dialog(self) -> None:
        """Modal dialog to select preset paper types or enter custom dimensions (Width mm × Length mm)."""
        t = self.theme
        dlg = tk.Toplevel(self.root)
        dlg.title("纸张规格与类型设置")
        dlg.geometry("440x480")
        dlg.minsize(400, 420)
        dlg.configure(bg=t.bg_sidebar)
        dlg.transient(self.root)
        dlg.grab_set()

        tk.Label(dlg, text="📄 选择或自定义打印纸规格", font=(".AppleSystemUIFont", 13, "bold"), fg=t.text_main, bg=t.bg_sidebar).pack(anchor="w", padx=16, pady=(16, 8))

        # Paper Presets
        lbl_p = tk.Label(dlg, text="常用原装与兼容规格:", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar)
        lbl_p.pack(anchor="w", padx=16, pady=(4, 4))

        preset_frame = tk.Frame(dlg, bg=t.bg_card, padx=8, pady=8, highlightthickness=1, highlightbackground=t.border)
        preset_frame.pack(fill="x", padx=16, pady=(0, 12))

        var_preset = tk.StringVar(value=self.model.paper_name)

        def on_preset_chosen(spec: tuple[str, str, int, int, float, float, str]) -> None:
            _, short_name, w_px, h_px, w_mm, h_mm, p_type = spec
            var_w.set(str(int(w_mm)))
            var_h.set(str(int(h_mm)))
            var_type.set(p_type)

        for spec in PAPER_PRESETS:
            desc, short_name = spec[0], spec[1]
            rb = ttk.Radiobutton(
                preset_frame,
                text=desc,
                value=short_name,
                variable=var_preset,
                command=lambda s=spec: on_preset_chosen(s),
            )
            rb.pack(anchor="w", pady=2)

        # Working Mode (间隙纸 / 连续纸 / 黑标纸)
        tk.Label(dlg, text="纸张类型 (工作传感器模式):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", padx=16, pady=(4, 4))

        mode_frame = tk.Frame(dlg, bg=t.bg_sidebar)
        mode_frame.pack(fill="x", padx=16, pady=(0, 10))

        var_type = tk.StringVar(value=self.model.paper_type)
        ttk.Radiobutton(mode_frame, text="间隙纸 (Gaps)", value="gap", variable=var_type).pack(side="left", padx=(0, 12))
        ttk.Radiobutton(mode_frame, text="连续纸 (Continuous)", value="continuous", variable=var_type).pack(side="left", padx=12)
        ttk.Radiobutton(mode_frame, text="黑标纸 (Black Mark)", value="black_mark", variable=var_type).pack(side="left", padx=12)

        # Custom Dimensions
        tk.Label(dlg, text="自定义标签尺寸 (毫米 mm):", font=(".AppleSystemUIFont", 10, "bold"), fg=t.text_muted, bg=t.bg_sidebar).pack(anchor="w", padx=16, pady=(4, 4))

        dim_frame = tk.Frame(dlg, bg=t.bg_sidebar)
        dim_frame.pack(fill="x", padx=16, pady=(0, 16))

        tk.Label(dim_frame, text="长度:", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        var_w = tk.StringVar(value=str(int(self.model.width_mm)))
        ent_w = tk.Entry(dim_frame, textvariable=var_w, width=6, bg=t.entry_bg, fg=t.entry_fg)
        ent_w.pack(side="left", padx=(4, 16))

        tk.Label(dim_frame, text="宽度 (打印头高度):", font=(".AppleSystemUIFont", 11), fg=t.text_main, bg=t.bg_sidebar).pack(side="left")
        var_h = tk.StringVar(value=str(int(self.model.height_mm)))
        ent_h = tk.Entry(dim_frame, textvariable=var_h, width=6, bg=t.entry_bg, fg=t.entry_fg)
        ent_h.pack(side="left", padx=4)

        def apply_changes() -> None:
            try:
                l_mm = float(var_w.get())
                w_mm = float(var_h.get())
            except ValueError:
                messagebox.showwarning("格式错误", "请输入有效的数字尺寸")
                return

            p_type = var_type.get()
            # 15mm is standard 96 dots across the head
            h_dots = max(32, int(round(w_mm * 6.4)))
            w_dots = max(64, int(round(l_mm * 7.467)))
            name_str = f"{int(w_mm)} × {int(l_mm)} mm"
            self.model.set_paper_spec(name_str, w_dots, h_dots, l_mm, w_mm, p_type)

            type_desc = "连续纸" if p_type == "continuous" else "间隙纸" if p_type == "gap" else "黑标纸"
            self.paper_btn.configure(text=f"📄 {int(w_mm)}×{int(l_mm)}mm · {type_desc} ▾")
            self._append_log(f"已更新纸张规格: {name_str} ({w_dots}×{h_dots} px) · {type_desc}")
            dlg.destroy()

        btn_row = tk.Frame(dlg, bg=t.bg_sidebar)
        btn_row.pack(fill="x", padx=16, pady=10)

        ModernButton(btn_row, text="取消", bg=t.btn_bg, fg=t.text_muted, hover_bg=t.btn_hover, command=dlg.destroy).pack(side="left")
        ModernButton(btn_row, text="应用此规格", bg=t.accent, fg="#FFFFFF", hover_bg=t.accent_hover, command=apply_changes).pack(side="right")

    def toggle_log_drawer(self) -> None:
        self._show_log = not self._show_log
        t = self.theme
        if self._show_log:
            self.log_drawer.grid(row=4, column=0, sticky="ew", pady=(4, 0))
            self.log_toggle_btn.set_colors(bg=t.accent_bg, fg=t.accent)
        else:
            self.log_drawer.grid_forget()
            self.log_toggle_btn.set_colors(bg=t.btn_bg, fg=t.text_muted)

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Command-z>", lambda _e: self.model.undo())
        self.root.bind("<Control-z>", lambda _e: self.model.undo())
        self.root.bind("<Command-Shift-Z>", lambda _e: self.model.redo())
        self.root.bind("<Control-Shift-Z>", lambda _e: self.model.redo())
        self.root.bind("<Command-d>", lambda _e: self.model.duplicate_selected())
        self.root.bind("<Control-d>", lambda _e: self.model.duplicate_selected())
        self.root.bind("<Command-p>", lambda _e: self.print_label())
        self.root.bind("<Control-p>", lambda _e: self.print_label())
        for modifier in ("Command", "Control"):
            self.root.bind(f"<{modifier}-c>", lambda e: self._clipboard_command(e, "copy"))
            self.root.bind(f"<{modifier}-x>", lambda e: self._clipboard_command(e, "cut"))
            self.root.bind(f"<{modifier}-v>", lambda e: self._clipboard_command(e, "paste"))
            self.root.bind(f"<{modifier}-a>", lambda e: self._clipboard_command(e, "select_all"))
        self.root.bind("<Delete>", lambda _e: self.model.remove_selected())
        self.root.bind("<BackSpace>", self._on_backspace)

        for key, (dx, dy) in [
            ("<Up>", (0, -1)), ("<Down>", (0, 1)),
            ("<Left>", (-1, 0)), ("<Right>", (1, 0)),
        ]:
            self.root.bind(key, lambda _e, dxx=dx, dyy=dy: self._nudge_selected(dxx, dyy))

    def _clipboard_command(self, event: tk.Event, command: str) -> str | None:
        widget = event.widget
        if isinstance(widget, (tk.Text, tk.Entry, ttk.Entry, ttk.Combobox)):
            virtual = {"copy": "<<Copy>>", "cut": "<<Cut>>", "paste": "<<Paste>>"}.get(command)
            if virtual:
                widget.event_generate(virtual)
            elif command == "select_all":
                if isinstance(widget, tk.Text):
                    widget.tag_add("sel", "1.0", "end-1c")
                else:
                    widget.selection_range(0, "end")
            return "break"
        if command == "copy":
            elem = self.model.get_selected()
            self._element_clipboard = elem.to_dict() if elem else None
        elif command == "cut":
            elem = self.model.get_selected()
            self._element_clipboard = elem.to_dict() if elem else None
            self.model.remove_selected()
        elif command == "paste":
            if self._element_clipboard:
                data = dict(self._element_clipboard)
                data.update(id=None, x=min(self.model.width - 20, float(data.get("x", 10)) + 10),
                            y=min(self.model.height - 20, float(data.get("y", 10)) + 10))
                self.model.add_element(Element.from_dict(data))
            else:
                self.paste_clipboard_image()
        elif command == "select_all":
            self.text_editor.focus_set()
            self.text_editor.tag_add("sel", "1.0", "end-1c")
        return "break"

    def paste_clipboard_image(self) -> None:
        """Import an image from the macOS general pasteboard when available."""
        try:
            from AppKit import NSPasteboard, NSImage
            image = NSImage.alloc().initWithPasteboard_(NSPasteboard.generalPasteboard())
            if image is None:
                return
            tiff = image.TIFFRepresentation()
            if tiff is None:
                return
            cache_dir = Path.home() / ".cache" / "labelprinter" / "clipboard"
            cache_dir.mkdir(parents=True, exist_ok=True)
            path = cache_dir / f"clipboard-{datetime.now().strftime('%Y%m%d%H%M%S%f')}.tiff"
            path.write_bytes(bytes(tiff))
            self.model.add_element(ImageElement(path, x=15, y=15, w=64, h=64,
                threshold=self.prop_threshold.get(), dither=self.prop_image_dither.get()))
            self._append_log("已从剪贴板插入图片")
        except ImportError:
            self._append_log("当前环境没有 macOS 剪贴板图像桥接组件")
        except Exception as exc:
            self._append_log(f"读取剪贴板图片失败: {exc}")

    def _on_backspace(self, event: tk.Event) -> None:
        if event.widget == self.text_editor:
            return
        self.model.remove_selected()

    def _nudge_selected(self, dx: int, dy: int) -> None:
        elem = self.model.get_selected()
        if not elem:
            return
        self.model.save_state()
        elem.x = max(0.0, min(self.model.width - elem.w, elem.x + dx))
        elem.y = max(0.0, min(self.model.height - elem.h, elem.y + dy))
        self.model.notify_changed()

    # --- Canvas Rendering with Multi-Layer Soft Drop Shadow ---

    def toggle_preview_mode(self) -> None:
        self.preview_mode = "thermal" if self.preview_mode == "design" else "design"
        self.btn_thermal_toggle.configure(
            text="🎨 返回设计视图" if self.preview_mode == "thermal" else "👁 查看热敏点阵效果"
        )
        self.refresh_canvas()

    def _get_ambient_shadow_backdrop(self, cw: int, ch: int, disp_w: int, disp_h: int, ox: int, oy: int) -> Image.Image:
        """Generate realistic multi-layered ambient drop shadow matching Light or Dark mode."""
        t = self.theme
        theme_key = f"{t.name}_{cw}_{ch}_{disp_w}_{disp_h}_{ox}_{oy}"
        if self._cached_shadow is not None and self._cached_shadow_theme == theme_key:
            return self._cached_shadow.copy()

        # Canvas table color
        bg_rgb = (18, 18, 20, 255) if t.name == "dark" else (236, 236, 240, 255)
        backdrop = Image.new("RGBA", (cw, ch), bg_rgb)

        if t.name == "dark":
            # Subtle glow / ambient halo for dark studio environment
            s1 = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            d1 = ImageDraw.Draw(s1)
            d1.rounded_rectangle((ox - 2, oy - 2, ox + disp_w + 2, oy + disp_h + 2), radius=14, fill=(255, 255, 255, 12))
            s1 = s1.filter(ImageFilter.GaussianBlur(12))

            s2 = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            d2 = ImageDraw.Draw(s2)
            d2.rounded_rectangle((ox, oy + 4, ox + disp_w, oy + disp_h + 8), radius=12, fill=(0, 0, 0, 140))
            s2 = s2.filter(ImageFilter.GaussianBlur(8))

            backdrop.paste(s1, (0, 0), mask=s1)
            backdrop.paste(s2, (0, 0), mask=s2)
        else:
            # Multi-layer ambient drop shadow for light environment
            s1 = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            d1 = ImageDraw.Draw(s1)
            d1.rounded_rectangle((ox, oy + 8, ox + disp_w, oy + disp_h + 8), radius=16, fill=(0, 0, 0, 18))
            s1 = s1.filter(ImageFilter.GaussianBlur(16))

            s2 = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
            d2 = ImageDraw.Draw(s2)
            d2.rounded_rectangle((ox, oy + 3, ox + disp_w, oy + disp_h + 3), radius=14, fill=(0, 0, 0, 26))
            s2 = s2.filter(ImageFilter.GaussianBlur(6))

            backdrop.paste(s1, (0, 0), mask=s1)
            backdrop.paste(s2, (0, 0), mask=s2)

        self._cached_shadow = backdrop
        self._cached_shadow_theme = theme_key
        return backdrop.copy()

    def refresh_canvas(self) -> None:
        """Render floating physical thermal label with liquid glass shadow."""
        self.canvas.delete("all")
        if Image is None:
            self.canvas.create_text(280, 120, text="需要安装 Pillow 库", fill=self.theme.text_muted)
            return

        cw = max(600, self.canvas.winfo_width() or 640)
        ch = max(320, self.canvas.winfo_height() or 340)

        disp_w = int(round(self.model.width * self.scale))
        disp_h = int(round(self.model.height * self.scale))
        ox = max(24, (cw - disp_w) // 2)
        oy = max(24, (ch - disp_h) // 2)

        try:
            studio = self._get_ambient_shadow_backdrop(cw, ch, disp_w, disp_h, ox, oy)

            # Render label contents
            thermal = (self.preview_mode == "thermal")
            rendered = self.model.render_pil(scale=self.scale, thermal_preview=thermal).convert("RGBA")

            is_continuous = (self.model.paper_type == "continuous")
            corner_radius = 2 if is_continuous else 12

            corner_mask = Image.new("L", (disp_w, disp_h), 0)
            cm_draw = ImageDraw.Draw(corner_mask)
            cm_draw.rounded_rectangle((0, 0, disp_w, disp_h), radius=corner_radius, fill=255)

            studio.paste(rendered, (ox, oy), mask=corner_mask)

            # Die-cut outline
            st_draw = ImageDraw.Draw(studio)
            outline_col = (200, 200, 210, 255) if self.theme.name == "light" else (60, 60, 65, 255)
            st_draw.rounded_rectangle((ox, oy, ox + disp_w, oy + disp_h), radius=corner_radius, outline=outline_col, width=1)

            self._preview_photo = ImageTk.PhotoImage(studio)
            self.canvas.create_image(0, 0, anchor="nw", image=self._preview_photo, tags="stage_content")

        except Exception as exc:
            self.canvas.create_text(ox + 100, oy + 40, text=f"渲染错误: {exc}", fill=self.theme.text_muted)
            return

        # Selection Bounding Box & Circular Anchor
        selected = self.model.get_selected()
        if selected and self.preview_mode == "design":
            sx1 = ox + selected.x * self.scale
            sy1 = oy + selected.y * self.scale
            sx2 = sx1 + selected.w * self.scale
            sy2 = sy1 + selected.h * self.scale

            self.canvas.create_rectangle(
                sx1, sy1, sx2, sy2,
                outline=self.theme.accent, width=1.5, tags="selection"
            )

            hr = 4
            self.canvas.create_oval(
                sx2 - hr, sy2 - hr, sx2 + hr, sy2 + hr,
                fill="#FFFFFF", outline=self.theme.accent, width=2, tags="resize_handle"
            )

            coord_str = f"X: {int(selected.x)}, Y: {int(selected.y)} · W: {int(selected.w)}, H: {int(selected.h)}"
            self.canvas.create_text(
                ox + disp_w, oy + disp_h + 16,
                text=coord_str, anchor="e", fill=self.theme.text_muted, font=(".AppleSystemUIFont", 9), tags="coords"
            )

        # Dimension Badge
        type_str = "连续纸" if self.model.paper_type == "continuous" else "间隙纸" if self.model.paper_type == "gap" else "黑标纸"
        dim_text = f"{self.model.paper_name} ({self.model.width} × {self.model.height} px) · {type_str}"
        if self.preview_mode == "thermal":
            dim_text += " · 🖨️ 热敏点阵实际打印效果"
        self.canvas.create_text(
            ox, oy - 14,
            text=dim_text, anchor="w", fill=self.theme.text_muted, font=(".AppleSystemUIFont", 10), tags="specs"
        )

        self._sync_inspector_from_selected()

    def _sync_inspector_from_selected(self) -> None:
        elem = self.model.get_selected()
        if not elem:
            return

        if isinstance(elem, TextElement):
            cur = self.text_editor.get("1.0", "end-1c")
            if cur != elem.text:
                self.text_editor.delete("1.0", "end")
                self.text_editor.insert("1.0", elem.text)
            self.prop_font_family.set(elem.font_family)
            self.prop_font_size.set(elem.font_size)
            self.prop_bold.set(elem.bold)
            self.prop_italic.set(elem.italic)
            self.prop_underline.set(elem.underline)
            self.prop_align.set(elem.align)
            self.prop_vertical.set(elem.vertical)
            self.prop_invert.set(elem.invert)

        elif isinstance(elem, ImageElement):
            self.prop_threshold.set(elem.threshold)
            self.prop_image_dither.set(elem.dither is True or str(elem.dither).lower() in {"floyd", "bayer"})
        elif isinstance(elem, StickerElement):
            self.prop_sticker_size.set(int(elem.w))
            self.prop_threshold.set(elem.threshold)

    # --- Mouse Events on Canvas ---

    def _canvas_offset(self) -> tuple[int, int]:
        cw = max(600, self.canvas.winfo_width() or 640)
        ch = max(320, self.canvas.winfo_height() or 340)
        disp_w = int(round(self.model.width * self.scale))
        disp_h = int(round(self.model.height * self.scale))
        return max(24, (cw - disp_w) // 2), max(24, (ch - disp_h) // 2)

    def _on_canvas_double_click(self, event: tk.Event) -> None:
        """Double click text on canvas immediately switches to text editor and selects all!"""
        ox, oy = self._canvas_offset()
        cx = (event.x - ox) / self.scale
        cy = (event.y - oy) / self.scale
        clicked = self.model.hit_test(cx, cy)
        if isinstance(clicked, TextElement):
            self.model.selected_id = clicked.id
            self.switch_tab("text")
            self.text_editor.focus_set()
            self.text_editor.tag_add("sel", "1.0", "end")
            self.refresh_canvas()

    def _on_canvas_press(self, event: tk.Event) -> None:
        ox, oy = self._canvas_offset()
        cx = (event.x - ox) / self.scale
        cy = (event.y - oy) / self.scale

        selected = self.model.get_selected()
        if selected:
            rx2 = selected.x + selected.w
            ry2 = selected.y + selected.h
            handle_dist = math.hypot(cx - rx2, cy - ry2)
            if handle_dist <= 14 / self.scale:
                self._drag_data["mode"] = "resize"
                self._drag_data["start_x"] = cx
                self._drag_data["start_y"] = cy
                self._drag_data["elem_orig_w"] = selected.w
                self._drag_data["elem_orig_h"] = selected.h
                return

        clicked = self.model.hit_test(cx, cy)
        if clicked:
            self.model.selected_id = clicked.id
            self._drag_data["mode"] = "move"
            self._drag_data["start_x"] = cx
            self._drag_data["start_y"] = cy
            self._drag_data["elem_orig_x"] = clicked.x
            self._drag_data["elem_orig_y"] = clicked.y

            # Auto-switch inspector to the clicked element's panel
            if isinstance(clicked, TextElement) and self.active_tab != "text":
                self.switch_tab("text")
            elif isinstance(clicked, (StickerElement, ImageElement)) and self.active_tab != "sticker":
                self.switch_tab("sticker")
            elif isinstance(clicked, ShapeElement) and self.active_tab != "shape":
                self.switch_tab("shape")
        else:
            self.model.selected_id = None
            self._drag_data["mode"] = None

        self.refresh_canvas()

    def _on_canvas_drag(self, event: tk.Event) -> None:
        mode = self._drag_data.get("mode")
        selected = self.model.get_selected()
        if not mode or not selected:
            return

        ox, oy = self._canvas_offset()
        cx = (event.x - ox) / self.scale
        cy = (event.y - oy) / self.scale

        dx = cx - self._drag_data["start_x"]
        dy = cy - self._drag_data["start_y"]

        if mode == "move":
            new_x = self._drag_data["elem_orig_x"] + dx
            new_y = self._drag_data["elem_orig_y"] + dy

            # Snap to horizontal center
            center_x = (self.model.width - selected.w) / 2
            if abs(new_x - center_x) < 3:
                new_x = center_x

            selected.x = max(0.0, min(self.model.width - selected.w, new_x))
            selected.y = max(0.0, min(self.model.height - selected.h, new_y))
            self.refresh_canvas()

        elif mode == "resize":
            new_w = max(16.0, self._drag_data["elem_orig_w"] + dx)
            new_h = max(12.0, self._drag_data["elem_orig_h"] + dy)
            selected.w = min(self.model.width - selected.x, new_w)
            selected.h = min(self.model.height - selected.y, new_h)

            if isinstance(selected, TextElement):
                ratio = new_h / max(1.0, self._drag_data["elem_orig_h"])
                new_fs = max(8, min(48, int(selected.font_size * ratio)))
                selected.font_size = new_fs
                self.prop_font_size.set(new_fs)

            self.refresh_canvas()

    def _on_canvas_release(self, _event: tk.Event) -> None:
        if self._drag_data.get("mode") is not None:
            self.model.save_state()
            self._drag_data["mode"] = None

    def _on_canvas_motion(self, event: tk.Event) -> None:
        ox, oy = self._canvas_offset()
        cx = (event.x - ox) / self.scale
        cy = (event.y - oy) / self.scale

        selected = self.model.get_selected()
        if selected:
            rx2 = selected.x + selected.w
            ry2 = selected.y + selected.h
            if math.hypot(cx - rx2, cy - ry2) <= 14 / self.scale:
                self.canvas.configure(cursor="bottom_right_corner")
                return

        if self.model.hit_test(cx, cy):
            self.canvas.configure(cursor="fleur")
        else:
            self.canvas.configure(cursor="arrow")

    # --- Element Modifications ---

    def _on_text_content_change(self, _event: tk.Event) -> None:
        selected = self.model.get_selected()
        if isinstance(selected, TextElement):
            new_content = self.text_editor.get("1.0", "end-1c")
            if selected.text != new_content:
                selected.text = new_content
                selected._update_size()
                self.refresh_canvas()

    def _update_selected_text(self) -> None:
        selected = self.model.get_selected()
        if isinstance(selected, TextElement):
            self.model.save_state()
            selected.font_family = self.prop_font_family.get()
            selected.font_size = self.prop_font_size.get()
            selected.bold = self.prop_bold.get()
            selected.italic = self.prop_italic.get()
            selected.underline = self.prop_underline.get()
            selected.align = self.prop_align.get()
            selected.vertical = self.prop_vertical.get()
            selected.invert = self.prop_invert.get()
            selected._update_size()
            self.refresh_canvas()

    def _update_selected_sticker(self) -> None:
        selected = self.model.get_selected()
        if isinstance(selected, StickerElement):
            self.model.save_state()
            size = float(self.prop_sticker_size.get())
            selected.w = size
            selected.h = size
            selected.threshold = self.prop_threshold.get()
            self.refresh_canvas()
        elif isinstance(selected, ImageElement):
            self.model.save_state()
            selected.threshold = self.prop_threshold.get()
            selected.dither = self.prop_image_dither.get()
            self.refresh_canvas()

    def add_text_element(self) -> None:
        elem = TextElement(
            text="新文字",
            x=20,
            y=30,
            font_size=20,
            font_family=self.prop_font_family.get(),
        )
        self.model.add_element(elem)
        self.switch_tab("text")
        self.text_editor.focus_set()
        self.text_editor.tag_add("sel", "1.0", "end")

    def insert_date(self, kind: str = "today") -> None:
        today = date.today()
        now = datetime.now()
        if kind == "today":
            text = today.strftime("%Y-%m-%d")
        elif kind == "datetime":
            text = now.strftime("%Y-%m-%d %H:%M")
        elif kind == "chinese":
            text = f"{today.year}年{today.month}月{today.day}日"
        elif kind == "opened":
            text = f"开封日期: {today.strftime('%Y-%m-%d')}"
        elif kind == "exp7":
            exp = today + timedelta(days=7)
            text = f"生产: {today.strftime('%Y-%m-%d')}\n保质: {exp.strftime('%Y-%m-%d')}"
        elif kind == "exp30":
            exp = today + timedelta(days=30)
            text = f"生产: {today.strftime('%Y-%m-%d')}\n保质: {exp.strftime('%Y-%m-%d')}"
        elif kind == "exp180":
            exp = today + timedelta(days=180)
            text = f"生产: {today.strftime('%Y-%m-%d')}\n保质: {exp.strftime('%Y-%m-%d')}"
        else:
            text = today.strftime("%Y-%m-%d")

        elem = self.model.get_selected()
        if isinstance(elem, TextElement):
            self.model.save_state()
            if not elem.text or elem.text == "新文字":
                elem.text = text
            else:
                sep = "\n" if "\n" in text or len(elem.text) > 8 else " "
                elem.text = elem.text.rstrip() + sep + text
            elem._update_size()
            self.refresh_canvas()
        else:
            new_elem = TextElement(
                text=text,
                x=16,
                y=32,
                font_size=13 if "\n" in text else 18,
                font_family=self.prop_font_family.get(),
            )
            self.model.add_element(new_elem)
        self._append_log(f"已插入日期文本: {text.replace(chr(10), ' | ')}")

    def add_file_sticker(self, path: Path) -> None:
        elem = StickerElement(
            name=path.stem,
            file_path=path,
            x=20,
            y=24,
            size=float(self.prop_sticker_size.get()),
            threshold=self.prop_threshold.get(),
        )
        self.model.add_element(elem)

    def add_symbol_sticker(self, symbol: str, name: str) -> None:
        elem = StickerElement(
            name=name,
            symbol=symbol,
            x=20,
            y=24,
            size=float(self.prop_sticker_size.get()),
        )
        self.model.add_element(elem)

    def import_custom_image(self) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("图片文件", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("所有文件", "*.*")]
        )
        if not path:
            return
        elem = ImageElement(
            image_path=path,
            x=15,
            y=15,
            w=64,
            h=64,
            threshold=self.prop_threshold.get(),
            dither=self.prop_image_dither.get(),
        )
        self.model.add_element(elem)
        self._append_log(f"已插入自定义图片: {Path(path).name}")

    def add_frame(self, kind: str) -> None:
        mw = self.model.width
        mh = self.model.height
        if kind == "header_band":
            elem = ShapeElement("filled_rect", x=0, y=0, w=mw, h=26)
        elif kind == "rounded_rect":
            elem = ShapeElement("rounded_rect", x=2, y=2, w=mw - 4, h=mh - 4, line_width=2, radius=8)
        elif kind == "border_rect":
            elem = ShapeElement("border_rect", x=2, y=2, w=mw - 4, h=mh - 4, line_width=2)
        elif kind == "dashed_rect":
            elem = ShapeElement("dashed_rect", x=2, y=2, w=mw - 4, h=mh - 4, line_width=1)
        else:
            return
        self.model.add_element(elem)

    def add_divider(self, kind: str) -> None:
        mw = self.model.width
        mh = self.model.height
        if kind == "divider_h":
            elem = ShapeElement("divider_h", x=10, y=mh / 2, w=mw - 20, h=2, line_width=1)
        else:
            elem = ShapeElement("divider_v", x=mw / 2, y=6, w=2, h=mh - 12, line_width=1)
        self.model.add_element(elem)

    def clear_canvas(self) -> None:
        self.model.clear()

    def save_preview_image(self) -> None:
        path = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG 图像", "*.png")],
            initialfile="label_export.png",
        )
        if not path:
            return
        img = self.model.render_native_raster()
        img.save(path)
        messagebox.showinfo("导出成功", f"标签图像已保存至:\n{path}")
        self._append_log(f"已导出标签图像到 {path}")

    # --- Bluetooth & Direct 1-Click Print Operations ---

    def _connection(self) -> tuple[str, int, int]:
        raw = self.address.get().strip()
        if not raw:
            if self.scanned_devices:
                for d in self.scanned_devices:
                    if d.get("is_printer") or "q1a" in d.get("name", "").lower():
                        raw = f"{d.get('name')} ({d.get('address')})"
                        self.address.set(raw)
                        break
            if not raw:
                raise ValueError("请先选择或输入打印机蓝牙地址 / 名称")
        match = re.search(r"\(([0-9A-Fa-f:]{17})\)", raw)
        target = match.group(1) if match else raw.split()[0]
        channel = int(self.channel.get())
        wait = int(self.wait_seconds.get())
        return target, channel, wait

    def _reset_print_btn(self) -> None:
        if not self._busy:
            t = self.theme
            self.print_button.set_state("normal", text="🖨️ 打印标签", bg=t.accent, fg="#FFFFFF")

    def _run_async(self, task: Callable[[], Any], kind: str) -> None:
        if self._busy:
            return
        self._busy = True
        self.print_button.set_state("disabled")
        if hasattr(self, "batch_print_button"):
            self.batch_print_button.set_state("disabled")
        self.status_text.set("处理中…")

        def worker() -> None:
            try:
                self._events.put((kind, (True, task())))
            except Exception as exc:
                self._events.put((kind, (False, exc)))

        threading.Thread(target=worker, daemon=True).start()

    def scan_bluetooth(self) -> None:
        if self._scanning:
            return
        self._scanning = True
        self.scan_btn.set_state("disabled", text="扫描中…")
        self.status_text.set("正在扫描蓝牙设备…")
        self._append_log("开始扫描系统已配对与可见蓝牙设备...")

        def worker() -> None:
            try:
                devs = self.core.scan_printers() if self.core and hasattr(self.core, "scan_printers") else []
                self._events.put(("scan", (True, devs)))
            except Exception as exc:
                self._events.put(("scan", (False, exc)))

        threading.Thread(target=worker, daemon=True).start()

    def _on_device_selected(self, _event: tk.Event | None = None) -> None:
        raw = self.address.get()
        t = self.theme
        if "Q1A" in raw.upper():
            self.conn_pill.configure(text="● Q1A 打印机", fg=t.success, bg=t.success_bg)
        else:
            self.conn_pill.configure(text="● 设备已选", fg=t.accent, bg=t.accent_bg)

    def test_connection(self) -> None:
        try:
            target, channel, wait = self._connection()
        except ValueError as exc:
            messagebox.showwarning("打印机连接", str(exc))
            return
        if self.core is None or not hasattr(self.core, "printer_status"):
            self._append_log("未找到打印核心模块。")
            return
        t = self.theme
        self.test_conn_btn.set_state("disabled", text="⚡ 测试中…")
        self.conn_pill.configure(text="● 正在测试…", fg=t.accent, bg=t.accent_bg)
        self.status_text.set(f"正在测试与 {target} 的连接…")
        self._append_log(f"开始测试蓝牙连接与响应 ({target})...")
        self._run_async(lambda: self.core.printer_status(target, channel, wait=4), "test_conn")

    def check_status(self) -> None:
        try:
            target, channel, wait = self._connection()
        except ValueError as exc:
            messagebox.showwarning("打印机连接", str(exc))
            return
        if self.core is None or not hasattr(self.core, "printer_status"):
            self._append_log("未找到打印核心模块。")
            return
        self._append_log(f"正在读取 {target} 的 RFID 耗材状态…")
        self._run_async(lambda: self.core.printer_status(target, channel, wait), "status")

    def batch_print(self) -> None:
        count = simpledialog.askinteger("批量打印", "打印份数（1–99）：", parent=self.root,
                                        minvalue=1, maxvalue=99, initialvalue=2)
        if count:
            self.print_label(count=count)

    def print_label(self, count: int = 1) -> None:
        """Print the current label once or as a sequential batch."""
        try:
            target, channel, wait = self._connection()
        except ValueError as exc:
            messagebox.showwarning("打印机连接", str(exc))
            return

        if self.core is None or not hasattr(self.core, "print_image"):
            self._append_log("未找到打印核心；未发送任务。")
            return

        native_raster = self.model.render_native_raster()
        cache_dir = Path.home() / ".cache" / "labelprinter"
        cache_dir.mkdir(parents=True, exist_ok=True)
        img_path = cache_dir / "label_print_job.png"
        native_raster.save(img_path)

        t = self.theme
        self._append_log(f"发送 {count} 份打印任务到 {target} (通道 {channel})...")
        self.status_text.set(f"正在打印 1/{count}…")
        self.conn_pill.configure(text="● 正在打印…", fg=t.accent, bg=t.accent_bg)
        self.print_button.set_state("disabled", text=f"⏳ 正在打印 1/{count}…")
        self.batch_print_button.set_state("disabled")

        def print_jobs() -> dict[str, Any]:
            results = []
            for index in range(count):
                result = self.core.print_image(img_path, address=target, channel=channel, wait=wait, send=True)
                results.append(result)
                if result.get("state") != "acknowledged":
                    break
            return {**(results[-1] if results else {}), "batch_count": count,
                    "batch_completed": sum(1 for result in results if result.get("state") == "acknowledged"),
                    "batch_results": results}

        self._run_async(print_jobs, "print")

    def _poll_events(self) -> None:
        try:
            while True:
                kind, (ok, result) = self._events.get_nowait()
                self._busy = False
                if hasattr(self, "batch_print_button"):
                    self.batch_print_button.set_state("normal")
                t = self.theme

                if kind == "scan":
                    self._scanning = False
                    self.scan_btn.set_state("normal", text="🔍 扫描")
                    if ok and isinstance(result, list):
                        self.scanned_devices = result
                        options = []
                        q1a_idx = 0
                        for i, d in enumerate(result):
                            addr = d.get("address", "")
                            nm = d.get("name", "")
                            is_p = d.get("is_printer", False)
                            badge = " [🖨️打印机]" if is_p else ""
                            options.append(f"{nm} ({addr}){badge}")
                            if is_p and "q1a" in nm.lower():
                                q1a_idx = i

                        self.device_combo["values"] = options
                        if options:
                            self.device_combo.current(q1a_idx)
                            self._on_device_selected()
                            self.status_text.set(f"已就绪 · 默认选定 {result[q1a_idx].get('name')}")
                            self._append_log(f"蓝牙扫描完成，共找到 {len(result)} 个设备，默认选中 {result[q1a_idx].get('name')}")
                        else:
                            self.status_text.set("未发现蓝牙设备")
                    else:
                        self.status_text.set("扫描失败")
                        self._append_log(f"蓝牙扫描失败: {result}")

                elif kind == "test_conn":
                    self.test_conn_btn.set_state("normal", text="⚡ 测试连接")
                    self._reset_print_btn()
                    if ok and isinstance(result, dict) and result.get("connected") and result.get("rfid") != "timeout_or_empty":
                        rfid = result.get("rfid")
                        if rfid == "tag":
                            media = result.get("media", {})
                            w = media.get("w", "15")
                            h = media.get("h", "30")
                            t_desc = "间隙纸" if "gap" in str(media.get("t", "")) else "连续纸"
                            info_str = f"原装 {w}×{h}mm {t_desc}"
                            self.media_info.set(info_str)
                            self.conn_pill.configure(text="● 在线已连接", fg=t.success, bg=t.success_bg)
                            self.status_text.set(f"连接正常 · 识别到 {info_str}")
                            self._append_log(f"连接测试成功: 打印机在线，耗材芯片已识别 ({info_str})")
                        elif rfid == "empty":
                            self.media_info.set("未检测到芯片")
                            self.conn_pill.configure(text="● 在线 (无芯片)", fg=t.success, bg=t.success_bg)
                            self.status_text.set("连接正常 · 未检测到RFID芯片")
                            self._append_log("连接测试成功: 打印机在线，但未识别到RFID芯片标签")
                        else:
                            self.conn_pill.configure(text="● 在线已连接", fg=t.success, bg=t.success_bg)
                            self.status_text.set("连接正常")
                            self._append_log(f"连接测试成功: {result}")
                        messagebox.showinfo("连接成功", "得力打印机通信正常！\n设备处于在线就绪状态，可以正常打印。")
                    else:
                        self.conn_pill.configure(text="● 离线/休眠", fg=t.warn, bg=t.warn_bg)
                        self.status_text.set("打印机未响应 (离线/休眠)")
                        self._append_log(f"连接测试失败: 未收到设备响应 ({result})")
                        messagebox.showwarning(
                            "打印机未响应",
                            "未能与打印机建立通信连接。\n\n"
                            "请检查以下事项：\n"
                            "1. 【电源】：请长按打印机电源键开机（正面绿色指示灯常亮）；\n"
                            "2. 【休眠】：若闲置数分钟，打印机会自动休眠断开，请短按电源键唤醒；\n"
                            "3. 【蓝牙】：打开 Mac「系统设置」>「蓝牙」，确保 Q1A_SS 显示为「已连接」；\n"
                            "4. 【占用】：确保手机上的「得力趣贴贴」App 已退出（不可多端同时连接）。",
                        )

                elif kind == "status":
                    self._reset_print_btn()
                    if ok and isinstance(result, dict) and result.get("connected") and result.get("rfid") != "timeout_or_empty":
                        rfid = result.get("rfid")
                        if rfid == "tag":
                            media = result.get("media", {})
                            w = media.get("w", "15")
                            h = media.get("h", "30")
                            t = media.get("t", "gaps")
                            t_desc = "间隙纸" if "gap" in str(t) else "连续纸"
                            info_str = f"原装 {w}×{h}mm {t_desc} · 正品认证"
                            self.media_info.set(info_str)
                            self.conn_pill.configure(text="● 在线已就绪", fg=t.success, bg=t.success_bg)
                            self._append_log(f"耗材状态: {info_str} (详细数据: {result})")
                            self.status_text.set(f"耗材识别成功: {info_str}")
                        elif rfid == "empty":
                            self.media_info.set("未检测到标签芯片")
                            self.conn_pill.configure(text="● 在线 (无芯片)", fg=t.success, bg=t.success_bg)
                            self._append_log(f"耗材状态: 未检测到RFID芯片标签 ({result})")
                            self.status_text.set("打印机在线，未检测到标签芯片")
                        else:
                            self.media_info.set(f"状态: {rfid}")
                            self._append_log(f"读取耗材返回: {result}")
                            self.status_text.set("耗材读取完成")
                    else:
                        self.media_info.set("未连接/休眠")
                        self.conn_pill.configure(text="● 离线/休眠", fg=t.warn, bg=t.warn_bg)
                        self.status_text.set("耗材读取失败 (打印机离线或未响应)")
                        self._append_log(f"读取耗材失败: 打印机未响应 ({result})")
                        messagebox.showwarning(
                            "读取耗材失败",
                            "未能读取到打印机 RFID 耗材信息。\n"
                            "请检查打印机是否已开机唤醒，并在 Mac 蓝牙设置中保持连接。",
                        )

                elif kind == "print":
                    self._busy = False
                    if ok and isinstance(result, dict):
                        state = result.get("state")
                        events = result.get("events", [])
                        if state == "acknowledged":
                            completed = result.get("batch_completed", 1)
                            total = result.get("batch_count", 1)
                            self.status_text.set(f"✅ 打印完成 {completed}/{total} 份 (设备已确认接收)")
                            pill_text = "● 打印完成" if total == 1 else f"● 已打印 {completed}/{total}"
                            self.conn_pill.configure(text=pill_text, fg=t.success, bg=t.success_bg)
                            self.print_button.set_state("disabled", text="✅ 打印完成", bg=t.success, fg="#FFFFFF")
                            self.root.after(2500, self._reset_print_btn)
                            self._append_log(f"打印完成: {completed}/{total} 份已收到打印机确认")
                        elif "FD01" in events or result.get("device_event_fd01"):
                            # FD 01 is non-fatal media event (third-party paper or sensor micro-movement); NO modal warning popup!
                            self._reset_print_btn()
                            self.status_text.set("已传输 · 提示: 收到 FD 01 (常为第三方耗材或纸仓微动，通常已出纸)")
                            self.conn_pill.configure(text="● 任务送达 (兼容耗材)", fg=t.warn, bg=t.warn_bg)
                            self._append_log("打印返回 FD 01 状态（提示：多为第三方非原装耗材或仓盖传感器微动，通常不影响正常出纸）")
                        else:
                            self._reset_print_btn()
                            self.status_text.set("❌ 打印未完成 (未收到响应)")
                            self.conn_pill.configure(text="● 未收到响应", fg=t.danger, bg=t.danger_bg)
                            exit_code = result.get("transport_exit_code")
                            detail = result.get("detail", "")
                            self._append_log(f"打印未完成: 状态={state}, 退出码={exit_code}, 详情={detail}")
                            messagebox.showerror(
                                "打印无响应",
                                "未能将打印任务送达打印机。\n\n"
                                "常见原因及解决方法：\n"
                                "1. 【电源唤醒】：打印机闲置几分钟会自动休眠，请按一下电源键唤醒（绿色指示灯常亮）；\n"
                                "2. 【蓝牙连接】：打开 Mac「系统设置」>「蓝牙」，确认 Q1A_SS 已连接；\n"
                                "3. 【手机占用】：若手机端得力 App 正在运行，会独占蓝牙通道，请在手机上彻底关闭 App；\n"
                                "4. 【测试连接】：排查后可先点击顶栏「⚡ 测试连接」按钮检测。",
                            )
                    else:
                        self._reset_print_btn()
                        self.status_text.set("❌ 打印异常")
                        self.conn_pill.configure(text="● 异常", fg=t.danger, bg=t.danger_bg)
                        self._append_log(f"打印异常抛出: {result}")
                        messagebox.showerror("打印异常", f"发送打印任务时发生异常：\n{result}")

        except queue.Empty:
            pass
        self.root.after(100, self._poll_events)

    def _append_log(self, message: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", message.rstrip() + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")


# Backwards compatibility alias
PrinterGUI = ModernPrinterGUI


def main() -> None:
    root = tk.Tk()
    ModernPrinterGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
