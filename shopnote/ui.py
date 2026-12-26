"""Tkinter 主界面：收录卡片、识别结果列表与复制操作。"""

from __future__ import annotations

import itertools
import uuid
import logging
import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
import tkinter.messagebox as messagebox
from dataclasses import replace
from pathlib import Path

from PIL import Image, ImageTk

from . import config, theme, winapi
from .capture import CaptureOverlay
from .catalog import Catalog, valid_name
from .item_rows import ItemRow, _confidence_percent, sync_rows
from .widgets import (
    CaptureButton, FlatButton, PillButton, PresetDropdown, RoundedCard, RoundedContextMenu,
    RoundedEntry, RoundImageCache, ShortNameSlider, SlimScrollbar, ToggleSwitch,
)
from .extract import ExtractedName, is_short_name, is_sold_out, normalize_name
from .hotkeys import (
    GlobalHotkeys,
    is_modifier_keysym,
    key_name_from_keysym,
    normalize_hotkey,
    parse_hotkey,
)
from .ocr import OcrJobResult, OcrWorker
from .publish import (
    ClientTokenStore,
    PresetStore,
    PublishFields,
    PublishedStore,
    ValidationError,
    validate_fields,
)
from .session import DraftStore, Journal
from .settings import Settings, load_settings, save_settings
from .shop_api import PublishResult, publish_items
from .sound import play_success, play_warning

logger = logging.getLogger(__name__)

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"

_ASCII_UPPERCASE = str.maketrans(
    "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
)


def _raise_item_score(item: dict, score: object) -> bool:
    """重复识别到同名商品时，只把置信度提高到更高的一次结果。"""
    try:
        new_score = float(score)
    except (TypeError, ValueError):
        return False
    try:
        old_score = float(item.get("score", 1.0))
    except (TypeError, ValueError):
        old_score = 1.0
    if new_score <= old_score:
        return False
    item["score"] = new_score
    return True


# --------------------------------------------------------------------------- 主程序
class ShopNoteApp:
    def __init__(
        self,
        root: tk.Tk,
        *,
        settings_path=None,
        published_path=None,
        client_token_path=None,
        presets_path=None,
    ) -> None:
        self.root = root
        self._settings_path = settings_path
        self._published_path = published_path
        self._client_token_path = client_token_path
        self._presets_path = presets_path
        self.settings = load_settings(settings_path)
        self._theme_after = None
        config.set_palette(theme.is_dark(self.settings.theme))
        self.capture_hotkey = self.settings.capture_hotkey
        self.review_hotkey = self.settings.review_hotkey
        self.repeat_hotkey = self.settings.repeat_hotkey
        self.journal = Journal()
        self._filtered = False
        self._draft = DraftStore(Path(settings_path or config.SETTINGS_PATH).with_name("draft.json"))
        self.catalog = Catalog(self._draft.path.with_name("catalog.json"))
        self._draft_after = None
        self._draft_failed = False
        self._restore_after = None
        self._draft_finished = False
        self._shelf_draft = []
        self.s = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        self.images = RoundImageCache(root)
        self.fonts = self._make_fonts()
        self.fonts["sold"] = self.fonts["item"].copy()
        self.fonts["sold"].configure(overstrike=True)
        self.items: list[dict] = []
        self._next_id = itertools.count(1)
        self.dedupe = self.settings.dedupe
        self.topmost = self.settings.topmost
        self._pending = 0
        self._engine_ready = False
        self._ocr_fatal: str | None = None
        self._status_kind = "loading"
        self._closing = False
        self._poll_after: str | None = None
        self._copy_reset_after: str | None = None
        self._scroll_after: str | None = None
        self._scroll_to_bottom = False
        self._scroll_bottom_after: str | None = None
        self._scroll_bottom_rounds = 0
        self._last_auto_scroll_y = 0.0
        self._focus_after: str | None = None
        self._star_code_trace_id: str | None = None
        self._icon: tk.PhotoImage | None = None
        self._logo_photo: tk.PhotoImage | None = None
        self.rows: list[ItemRow] = []
        self._publish_rows: list[ItemRow] = []
        self.shelf = None
        self._empty_w = 0
        self._published_store = PublishedStore(published_path)
        self._client_store = ClientTokenStore(client_token_path)
        self._preset_store = PresetStore(presets_path)
        self._publish_queue: queue.Queue[PublishResult] = queue.Queue()
        self._publish_in_flight = False
        self._page = "capture"
        self._settings_dialog: SettingsDialog | None = None
        self._catalog_dialog = None
        self._listings = None
        self._preset_menu: PresetDropdown | None = None
        self._preset_return_field: RoundedEntry | None = None
        self._last_hotkey_error = ""

        root.title(config.APP_NAME)
        root.configure(bg=config.COLOR_BG)
        self._setup_window()
        self._build_ui()
        self._refresh_list()
        self._update_count()
        self._bind_shortcuts()
        self._update_hotkey_texts()
        self._refresh_topmost_button()
        self._refresh_dedupe_button()
        try:
            root.attributes("-topmost", self.topmost)
        except tk.TclError:
            pass

        self.overlay = CaptureOverlay(root, self._on_region_selected, self._on_capture_cancel)
        self.hotkeys = GlobalHotkeys(
            self._bindings(self.capture_hotkey, self.review_hotkey, self.repeat_hotkey)
        )
        self.ocr = OcrWorker()

        self._ocr_start = None
        loading_hint = "正在准备本地识别引擎…"
        if config.SINGLE:
            from .installation import bundle
            if not (bundle() / "engine/ready").exists():
                loading_hint = "首次使用需要加载识别环境，请稍候"
            self._capture_btn.loading("准备本地识别", 1)
            self._ocr_start = root.after(80, self.ocr.start)
        else:
            self.ocr.start()
        self._set_status(loading_hint, "loading")
        self._timing_var.set("")
        hotkeys_ok = self.hotkeys.start()
        if hotkeys_ok:
            logger.info("全局热键注册成功：框选=%s，呼出=%s", self.capture_hotkey, self.review_hotkey)
        if not hotkeys_ok:
            errs = "；".join(self.hotkeys.errors) or "未知原因"
            logger.warning("全局热键注册失败")
            self._set_status(f"全局热键注册失败：{errs}", "error")
            root.after(
                300,
                lambda: messagebox.showwarning(
                    "热键注册失败",
                    f"{errs}\n\n可在窗口右上角的“设置”里更换快捷键。",
                    parent=self.root,
                ),
            )

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.update_idletasks()
        try:
            winapi.set_dark_titlebar(winapi.root_hwnd(root), config.DARK)
        except Exception:  # noqa: BLE001 - 标题栏美化失败不影响使用
            pass
        self.apply_window_icons()
        self._schedule_theme_check()
        if self._draft.path.exists():
            self._restore_after = root.after(0, self._restore_then_poll)
        else:
            self._poll_after = root.after(40, self._poll)

    # ------------------------------------------------------------- 初始化
    def _setup_window(self) -> None:
        s = self.s
        w, h = int(round(config.WINDOW_SIZE[0] * s)), int(round(config.WINDOW_SIZE[1] * s))
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        # 较矮的屏幕为系统标题栏和任务栏保留空间。
        h = min(h, max(round(config.WINDOW_MIN_SIZE[1] * s), sh - round(90 * s)))
        x, y = max(0, (sw - w) // 2), max(0, (sh - h) // 3)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(int(round(config.WINDOW_MIN_SIZE[0] * s)), int(round(config.WINDOW_MIN_SIZE[1] * s)))
        icon_ico = ASSETS_DIR / "icon.ico"
        icon_path = ASSETS_DIR / "icon.png"
        if icon_ico.exists():
            try:
                self.root.iconbitmap(str(icon_ico))
                self.root.iconbitmap(default=str(icon_ico))
                return
            except tk.TclError:
                pass
        if icon_path.exists():
            try:
                self._icon = tk.PhotoImage(file=str(icon_path))
                self.root.iconphoto(True, self._icon)
            except tk.TclError:
                self._icon = None

    def apply_window_icons(self) -> None:
        """用 Tk 的 iconbitmap 设置标题栏/任务栏的大、小图标。

        注意：只传 ``default`` 不会更新已经创建的根窗口；必须同时对根窗口设置一次。
        Tk 会保留独立的 32px/16px 图标，比直接 WM_SETICON 更可靠。
        """
        ico = ASSETS_DIR / "icon.ico"
        if not ico.exists():
            return
        try:
            self.root.iconbitmap(str(ico))
            self.root.iconbitmap(default=str(ico))
        except tk.TclError as exc:
            logger.warning("设置任务栏图标失败：%s", type(exc).__name__)

    def _make_fonts(self) -> dict[str, tkfont.Font]:
        available = set(tkfont.families(self.root))
        family = config.FONT_FAMILY
        if family not in available:
            for fallback in ("Microsoft YaHei", "Segoe UI", "SimHei"):
                if fallback in available:
                    family = fallback
                    break
            else:
                family = tkfont.nametofont("TkDefaultFont").actual("family")

        def make(size: int, weight: str = "normal") -> tkfont.Font:
            return tkfont.Font(self.root, family=family, size=size, weight=weight)

        return {
            "logo": make(17, "bold"),
            "title": make(16, "bold"),
            "subtitle": make(9),
            "tag": make(8, "bold"),
            "hint": make(9),
            "button": make(12, "bold"),
            "copy": make(11, "bold"),
            "field": make(10),
            "field_star": make(12, "bold"),
            "field_tag": make(9),
            "field_tag_star": make(10, "bold"),
            "item": make(11),
            "meta": make(9),
            "small": make(9),
            "chip": make(9),
            "count": make(10, "bold"),
            "empty_title": make(12, "bold"),
            "empty_body": make(9),
            "footer": make(8),
            "index": make(9),
            "del": make(13),
            "dot": make(10),
            "warn": make(10, "bold"),
        }

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        s = self.s
        bg = config.COLOR_BG
        px = lambda value: int(round(value * s))  # noqa: E731
        outer = tk.Frame(self.root, bg=bg)
        outer.pack(fill="both", expand=True, padx=px(22), pady=px(16))

        # ----- 顶部标题
        header = tk.Frame(outer, bg=bg)
        header.pack(fill="x")
        logo_size = px(42)
        logo = tk.Canvas(header, width=logo_size, height=logo_size, bg=bg, highlightthickness=0, bd=0)
        logo.pack(side="left")
        icon_png = ASSETS_DIR / "icon.png"
        if icon_png.exists():
            try:
                with Image.open(icon_png) as raw:
                    icon_image = raw.convert("RGBA").resize((logo_size, logo_size), Image.LANCZOS)
                self._logo_photo = ImageTk.PhotoImage(icon_image, master=self.root)
                logo.create_image(0, 0, anchor="nw", image=self._logo_photo)
            except (OSError, tk.TclError):
                self._logo_photo = None
        if self._logo_photo is None:
            logo_photo = self.images.get(
                logo_size, logo_size, px(12), config.COLOR_PANEL, bg, config.COLOR_BORDER
            )
            logo.create_image(0, 0, anchor="nw", image=logo_photo)
            logo.create_text(
                logo_size / 2, logo_size / 2, text="星", font=self.fonts["logo"], fill=config.COLOR_ACCENT
            )
            self._logo_photo = logo_photo
        self._logo_canvas = logo

        header_text = tk.Frame(header, bg=bg)
        header_text.pack(side="left", fill="x", expand=True, padx=(px(12), 0))
        title_row = tk.Frame(header_text, bg=bg)
        title_row.pack(fill="x")
        tk.Label(
            title_row, text=config.APP_NAME, font=self.fonts["title"], bg=bg, fg=config.COLOR_TEXT
        ).pack(side="left")
        self._settings_btn = theme.SettingsButton(title_row, self)
        self._settings_btn.pack(side="right")
        self._theme_switch = theme.ThemeSwitch(title_row, self)
        self._theme_switch.pack(side="right", padx=(0, px(6)))
        self._layout_hint_label = tk.Label(
            header_text,
            text="截图识字 · 本机识别不联网 · 非官方工具",
            font=self.fonts["subtitle"],
            bg=bg,
            fg=config.COLOR_MUTED,
        )
        self._layout_hint_label.pack(anchor="w", pady=(px(2), 0))

        # ----- 标签页切换
        tabs = tk.Frame(outer, bg=bg)
        tabs.pack(fill="x", pady=(px(6), 0))
        self._tab_buttons: dict[str, FlatButton] = {}
        for key, label in (("capture", "速记"), ("publish", "上架"), ("shelf", "售卖架")):
            button = FlatButton(
                tabs,
                label,
                lambda k=key: self._show_page(k),
                self.fonts["chip"],
                bg=bg,
                fg=config.COLOR_MUTED,
                hover_bg=config.COLOR_CHIP,
                hover_fg=config.COLOR_TEXT,
                padx=px(14),
                pady=px(5),
            )
            button.pack(side="left", padx=(0, px(4)))
            self._tab_buttons[key] = button
        self._tab_mark = tk.Frame(tabs, bg=config.COLOR_ACCENT, height=px(2))
        self._list_tools = tk.Frame(tabs, bg=bg)
        self._list_tools.pack(side="right")

        self._check_btn = FlatButton(
            self._list_tools, "待检查 0", self.toggle_check, self.fonts["chip"],
            bg=bg, fg=config.COLOR_MUTED, hover_bg=config.COLOR_CHIP,
            hover_fg=config.COLOR_ACCENT, padx=px(7), pady=px(5),
        )

        self._page_host = tk.Frame(outer, bg=bg)
        self._page_host.pack(fill="both", expand=True)
        self._page1 = tk.Frame(self._page_host, bg=bg)
        self._page1.pack(fill="both", expand=True)
        outer = self._page1

        # ----- 框选卡片
        cap = RoundedCard(
            outer,
            self.images,
            fill=config.COLOR_PANEL,
            bg=bg,
            radius=px(15),
            padding=px(15),
            outline=config.COLOR_BORDER,
            height=px(104),
        )
        cap.pack(fill="x", pady=(px(9), 0))
        self._capture_btn = CaptureButton(cap.body, self, px)
        self._capture_btn.pack(side="left")
        summary = tk.Frame(cap.body, bg=config.COLOR_PANEL)
        summary.pack(side="left", fill="x", expand=True, padx=(px(14), 0))
        counts = tk.Frame(summary, bg=config.COLOR_PANEL)
        counts.pack(anchor="w")
        plain = dict(bg=config.COLOR_PANEL, bd=0, highlightthickness=0, padx=0, pady=0)
        self._count_label = tk.Label(
            counts, font=self.fonts["copy"], fg=config.COLOR_TEXT, **plain,
        )
        self._count_label.pack(side="left")
        self._delta_label = tk.Label(
            counts, font=self.fonts["count"], fg=config.COLOR_ACCENT, **plain,
        )
        self._capture_hint = tk.Label(
            summary, text="回车复用选区 · 拖动重选", font=self.fonts["small"],
            fg=config.COLOR_MUTED, **plain,
        )
        self._short_label = tk.Label(
            summary, font=self.fonts["chip"], fg=config.COLOR_RED, cursor="hand2", **plain,
        )
        self._short_label.bind("<Button-1>", lambda _e: self.toggle_check())

        # ----- 状态行
        status_row = tk.Frame(outer, bg=bg)
        status_row.pack(fill="x", pady=(px(7), px(7)))
        self._dot = tk.Label(status_row, text="●", font=self.fonts["dot"], bg=bg, fg=config.COLOR_ACCENT)
        self._dot.pack(side="left")
        self._status_var = tk.StringVar(master=self.root, value="")
        tk.Label(
            status_row,
            textvariable=self._status_var,
            font=self.fonts["subtitle"],
            bg=bg,
            fg=config.COLOR_MUTED,
            anchor="w",
        ).pack(side="left", padx=(px(6), 0), fill="x", expand=True)
        self._timing_var = tk.StringVar(master=self.root, value="")
        tk.Label(
            status_row, textvariable=self._timing_var, font=self.fonts["footer"], bg=bg, fg=config.COLOR_FAINT
        ).pack(side="right")

        # ----- 工具栏
        toolbar = tk.Frame(outer, bg=bg)
        toolbar.pack(fill="x", pady=(0, px(7)))
        self._manual_field = None
        self._add_btn = FlatButton(
            toolbar, "＋ 添加商品", self._add_manual, self.fonts["chip"],
            bg=bg, fg=config.COLOR_ACCENT, hover_bg=config.COLOR_CHIP,
            padx=px(5), pady=px(5),
        )
        self._add_btn.pack(side="right", padx=(px(10), 0))
        self._clear_btn = FlatButton(
            toolbar,
            "清空",
            self.clear_items,
            self.fonts["chip"],
            bg=bg,
            fg=config.COLOR_MUTED,
            hover_bg=config.COLOR_CHIP,
            hover_fg=config.COLOR_RED,
            padx=px(5),
            pady=px(5),
        )
        self._clear_btn.pack(side="right", padx=(px(3), 0))
        self._undo_btn = FlatButton(
            toolbar, "", self._toggle_undo, self.fonts["chip"],
            bg=bg, fg=config.COLOR_MUTED, hover_bg=config.COLOR_CHIP,
            hover_fg=config.COLOR_ACCENT, padx=px(5), pady=px(5),
        )
        self._undo_btn.pack(side="right", padx=(px(5), px(6)))

        def toolbar_toggle(label, command):
            button = PillButton(
                toolbar, label, command, self.images, self.fonts["chip"],
                width=px(74), height=px(29), bg=bg, variant="toggle_off",
            )
            button.pack(side="left", padx=(0, px(6)))
            return button

        self._dedupe_btn = toolbar_toggle("去重", self.toggle_dedupe)
        self._topmost_btn = toolbar_toggle("置顶", self.toggle_topmost)

        # ----- 列表卡片
        card = RoundedCard(
            outer,
            self.images,
            fill=config.COLOR_LIST,
            bg=bg,
            radius=px(14),
            padding=px(10),
            outline=config.COLOR_BORDER,
            height=px(120),
        )
        card.pack(fill="both", expand=True, pady=(0, px(10)))
        body = card.body
        body.grid_rowconfigure(1, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.list_canvas = tk.Canvas(body, bg=config.COLOR_LIST, highlightthickness=0, bd=0)
        self._scrollbar = SlimScrollbar(
            body,
            command=self.list_canvas.yview,
            images=self.images,
            width=px(8),
            bg=config.COLOR_LIST,
            thumb=config.COLOR_CHIP,
            thumb_hover=config.COLOR_ROW_HOVER,
        )
        self.list_canvas.grid(row=1, column=0, sticky="nsew")
        self._scrollbar.grid(row=1, column=1, sticky="ns", padx=(px(6), 0))
        self.list_canvas.configure(yscrollcommand=self._scrollbar.set)
        self.inner = tk.Frame(self.list_canvas, bg=config.COLOR_LIST)
        self._inner_id = self.list_canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self._build_empty_state()
        self.list_canvas.bind("<Configure>", self._on_list_canvas_configure)
        self.inner.bind("<Configure>", lambda _e: self._schedule_scroll_update())

        # ----- 复制按钮 + 去上架 + 页脚
        action_row = tk.Frame(outer, bg=bg)
        action_row.pack(fill="x", pady=(0, px(8)))
        self._copy_btn = PillButton(
            action_row,
            text="复制全部  ·  一行一个商品",
            command=self.copy_all,
            images=self.images,
            font=self.fonts["copy"],
            height=px(50),
            bg=bg,
        )
        self._copy_btn.pack(side="left", fill="x", expand=True)
        self._prepare_btn = PillButton(
            action_row,
            text="去上架",
            command=self.prepare_publish,
            images=self.images,
            font=self.fonts["copy"],
            height=px(50),
            width=px(132),
            bg=bg,
            variant="secondary",
        )
        self._prepare_btn.pack(side="left", padx=(px(8), 0))
        self._footer_label = tk.Label(
            outer,
            text="",
            font=self.fonts["footer"],
            bg=bg,
            fg=config.COLOR_FAINT,
        )
        self._footer_label.pack()

        # ----- 第二页：上架
        self._page2 = tk.Frame(self._page_host, bg=bg)
        self._build_publish_page(px)
        self._page = "capture"
        self._refresh_tab_styles()

    def _add_manual(self):
        # 输入行独立于已收录商品，失焦、切页、OCR 回调均不会提前提交。
        if self._manual_field is None:
            px = lambda n: round(n * self.s)
            self._manual_name = tk.StringVar(self.root)
            field = self._manual_field = RoundedEntry(
                self.list_canvas.master, self.images, self._manual_name, self.fonts["item"],
                width=px(100), height=px(44), bg=config.COLOR_LIST, fill=config.COLOR_ROW,
                border=config.COLOR_BORDER, focus_border=config.COLOR_ACCENT,
                placeholder="输入商品名，点右侧对勾确认", placeholder_font=self.fonts["small"],
                placeholder_color=config.COLOR_MUTED, trailing_width=px(68),
            )
            field.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, px(5)))
            self._manual_ok = FlatButton(
                field, "✓", self._confirm_manual, self.fonts["count"],
                bg=config.COLOR_TOGGLE, fg=config.COLOR_MINT, hover_bg=config.COLOR_TOGGLE_HOVER,
                padx=0, pady=0,
            )
            self._manual_ok.configure(takefocus=True)
            self._manual_ok.bind("<Return>", lambda e: self._confirm_manual())
            self._manual_ok.bind("<space>", lambda e: self._confirm_manual())
            self._manual_ok.bind("<Escape>", lambda e: self._cancel_manual())
            self._manual_ok.place(relx=1, x=-px(9), rely=.5, anchor="e", width=px(32), height=px(28))
            FlatButton(field, "×", self._cancel_manual, self.fonts["count"],
                       bg=config.COLOR_ROW, fg=config.COLOR_MUTED, hover_bg=config.COLOR_ROW_SHORT,
                       hover_fg=config.COLOR_RED, padx=0, pady=0).place(
                           relx=1, x=-px(45), rely=.5, anchor="e", width=px(28), height=px(28))
            field.entry.bind("<Escape>", lambda e: self._cancel_manual())
            field.update_idletasks()
            self.list_canvas.itemconfigure(self._empty_id, state="hidden")
        self._manual_field.focus_entry()

    def _cancel_manual(self):
        if self._manual_field is not None:
            self._manual_field.destroy()
            self._manual_field = None
            self._manual_name = self._manual_ok = None
            self.root.focus_set()
            if not self.items:
                self.list_canvas.itemconfigure(self._empty_id, state="normal")
        return "break"

    def _confirm_manual(self):
        if self._manual_field is None:
            return
        text = normalize_name(self._manual_name.get())
        if not valid_name(text):
            self._set_status("请填写 1–40 字的商品名", "warn")
            self._manual_field.focus_entry()
            return
        self._cancel_manual()
        if self._filtered:
            self.toggle_check()
        self._timing_var.set("")
        self._collect_names([ExtractedName(text, 1.0)], manual=True)

    def _build_empty_state(self) -> None:
        s = self.s
        px = lambda value: int(round(value * s))  # noqa: E731
        self.empty_frame = tk.Frame(self.list_canvas, bg=config.COLOR_LIST)
        emblem = tk.Canvas(
            self.empty_frame, width=px(64), height=px(64), bg=config.COLOR_LIST, highlightthickness=0, bd=0
        )
        emblem.pack(pady=(0, px(8)))
        size = px(64)
        p, length = px(15), px(12)
        x0, y0, x1, y1 = p, p, size - p, size - p
        line_w = max(2, px(2))
        for cx, cy, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            emblem.create_line(cx, cy, cx + dx * length, cy, fill=config.COLOR_ACCENT, width=line_w)
            emblem.create_line(cx, cy, cx, cy + dy * length, fill=config.COLOR_ACCENT, width=line_w)
        mid, arm = size / 2, px(9)
        emblem.create_line(mid - arm, mid, mid + arm, mid, fill=config.COLOR_MUTED, width=line_w)
        emblem.create_line(mid, mid - arm, mid, mid + arm, fill=config.COLOR_MUTED, width=line_w)
        tk.Label(
            self.empty_frame,
            text="还没有收录商品",
            font=self.fonts["empty_title"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_TEXT,
        ).pack()
        self._empty_hint = tk.Label(
            self.empty_frame,
            text="",
            font=self.fonts["empty_body"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_MUTED,
            justify="center",
        )
        self._empty_hint.pack(pady=(px(6), 0))
        self._empty_id = self.list_canvas.create_window(0, 0, window=self.empty_frame)

    # -------------------------------------------------------------- 上架页
    def _build_publish_page(self, px) -> None:
        s = self.s
        bg = config.COLOR_BG
        page = self._page2
        form = RoundedCard(
            page,
            self.images,
            fill=config.COLOR_LIST,
            bg=bg,
            radius=px(13),
            padding=px(10),
            outline=config.COLOR_BORDER,
            height=px(56),
        )
        form.pack(fill="x", pady=(px(7), 0))
        self._publish_form_card = form
        body = form.body

        header = tk.Frame(body, bg=config.COLOR_LIST)
        header.pack(fill="x", pady=(0, px(6)))
        tk.Label(
            header,
            text="账号",
            font=self.fonts["chip"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_MUTED,
        ).pack(side="left")
        self._preset_btn = PillButton(
            header,
            text="预设 ▾",
            command=self._toggle_preset_menu,
            images=self.images,
            font=self.fonts["chip"],
            height=px(26),
            width=px(76),
            bg=config.COLOR_LIST,
            variant="secondary",
        )
        self._preset_btn.pack(side="right")
        self._preset_note = tk.Label(
            header, text="", font=self.fonts["footer"], bg=config.COLOR_LIST,
            fg=config.COLOR_MUTED, anchor="w",
        )
        self._preset_note.pack(side="left", padx=(px(8), 0))

        fields = tk.Frame(body, bg=config.COLOR_LIST)
        fields.pack(fill="x")
        fields.grid_columnconfigure(0, weight=6)
        fields.grid_columnconfigure(1, weight=2)
        fields.grid_columnconfigure(2, weight=2)
        self._star_var = tk.StringVar(master=self.root, value="")
        self._uid_var = tk.StringVar(master=self.root, value="")
        self._nickname_var = tk.StringVar(master=self.root, value="")
        self._star_field = self._make_publish_entry(
            fields,
            0,
            self._star_var,
            "星空码",
            px,
            width=px(206),
            always_show_placeholder=True,
            text_font=self.fonts["field_star"],
            placeholder_font=self.fonts["field_tag_star"],
            placeholder_color=config.COLOR_MUTED,
        )
        self._uid_field = self._make_publish_entry(
            fields,
            1,
            self._uid_var,
            "UID (可选)",
            px,
            width=px(96),
            text_font=self.fonts["field"],
            placeholder_font=self.fonts["field_tag"],
            placeholder_color=config.COLOR_MUTED,
        )
        self._nickname_field = self._make_publish_entry(
            fields,
            2,
            self._nickname_var,
            "昵称 (可选)",
            px,
            width=px(88),
            text_font=self.fonts["field"],
            placeholder_font=self.fonts["field_tag"],
            placeholder_color=config.COLOR_MUTED,
        )
        self._star_entry = self._star_field.entry
        self._uid_entry = self._uid_field.entry
        self._nickname_entry = self._nickname_field.entry
        self._star_code_trace_id = self._star_var.trace_add(
            "write", self._on_star_code_changed
        )
        for variable in (self._star_var, self._uid_var, self._nickname_var):
            variable.trace_add("write", lambda *_: self._preset_note.configure(text=""))
        for entry in (self._star_entry, self._uid_entry, self._nickname_entry):
            entry.bind("<Return>", self._account_return)

        notice = tk.Frame(body, bg=config.COLOR_LIST)
        notice.pack(fill="x", pady=(px(4), 0))
        FlatButton(notice, "隐私说明 ›", self._open_privacy, self.fonts["footer"],
                   bg=config.COLOR_LIST, fg=config.COLOR_ACCENT, hover_bg=config.COLOR_CHIP,
                   padx=px(3), pady=px(1)).pack(side="right")
        tk.Label(notice, text="提交后星光小站将公开商品和所填账号信息",
                 font=self.fonts["footer"], bg=config.COLOR_LIST,
                 fg=config.COLOR_MUTED).pack(side="left")
        form.update_idletasks()
        try:
            form.configure(height=max(px(50), body.winfo_reqheight() + 2 * px(10)))
        except tk.TclError:
            pass

        # 两个发布页共用同一张账号卡，保留预设、输入法与焦点行为。
        self._shop_body = page = tk.Frame(self._page2, bg=bg)
        page.pack(fill="both", expand=True)
        list_head = tk.Frame(page, bg=bg)
        list_head.pack(fill="x", pady=(px(8), 0))
        tk.Label(
            list_head,
            text="待上架商品",
            font=self.fonts["count"],
            bg=bg,
            fg=config.COLOR_TEXT,
        ).pack(side="left")
        self._manage_btn = FlatButton(
            list_head, "管理已上架  ›", self.open_listings, self.fonts["chip"],
            bg=config.COLOR_CHIP, fg=config.COLOR_ACCENT, hover_bg=config.COLOR_BORDER,
            hover_fg=config.COLOR_ACCENT_HOVER, pady=px(3),
        )
        self._manage_btn.pack(side="left", padx=(px(10), 0))
        self._publish_count_label = tk.Label(
            list_head,
            text="共 0 件",
            font=self.fonts["chip"],
            bg=bg,
            fg=config.COLOR_MUTED,
        )
        self._publish_count_label.pack(side="right")
        self._publish_short_label = tk.Label(
            list_head,
            text="",
            font=self.fonts["chip"],
            bg=bg,
            fg=config.COLOR_RED,
        )

        list_card = RoundedCard(
            page,
            self.images,
            fill=config.COLOR_LIST,
            bg=bg,
            radius=px(14),
            padding=px(10),
            outline=config.COLOR_BORDER,
            height=px(100),
        )
        list_card.pack(fill="both", expand=True, pady=(px(6), px(6)))
        list_body = list_card.body
        list_body.grid_rowconfigure(0, weight=1)
        list_body.grid_columnconfigure(0, weight=1)
        self._publish_canvas = tk.Canvas(
            list_body, bg=config.COLOR_LIST, highlightthickness=0, bd=0
        )
        self._publish_scrollbar = SlimScrollbar(
            list_body,
            command=self._publish_canvas.yview,
            images=self.images,
            width=px(8),
            bg=config.COLOR_LIST,
            thumb=config.COLOR_CHIP,
            thumb_hover=config.COLOR_ROW_HOVER,
        )
        self._publish_canvas.grid(row=0, column=0, sticky="nsew")
        self._publish_scrollbar.grid(row=0, column=1, sticky="ns", padx=(px(6), 0))
        self._publish_canvas.configure(yscrollcommand=self._publish_scrollbar.set)
        self._publish_list_inner = tk.Frame(self._publish_canvas, bg=config.COLOR_LIST)
        self._publish_inner_id = self._publish_canvas.create_window(
            0, 0, anchor="nw", window=self._publish_list_inner
        )
        self._build_publish_empty_state(px)
        self._publish_canvas.bind("<Configure>", self._on_publish_canvas_configure)
        self._publish_list_inner.bind(
            "<Configure>", lambda _e: self._update_publish_scrollregion()
        )

        self._publish_msg_var = tk.StringVar(master=self.root, value="")
        self._publish_msg_label = tk.Label(
            page,
            textvariable=self._publish_msg_var,
            font=self.fonts["small"],
            bg=bg,
            fg=config.COLOR_MUTED,
            anchor="w",
            justify="left",
            wraplength=px(430),
        )
        self._publish_msg_label.pack(fill="x", pady=(0, px(4)))

        self._publish_btn = PillButton(
            page,
            text="上架至星光小站",
            command=self.start_publish,
            images=self.images,
            font=self.fonts["copy"],
            height=px(50),
            bg=bg,
        )
        self._publish_btn.pack(fill="x", pady=(0, px(6)))
        self._publish_btn.set_enabled(False)

        page.bind("<Configure>", self._on_publish_page_configure)

    def _account_return(self, _event):
        if self._page == "shelf":
            self.shelf.focus_name()
        elif self._page == "publish":
            self.start_publish()
        return "break"

    def _make_publish_entry(
        self,
        parent,
        column: int,
        var: tk.StringVar,
        placeholder: str,
        px,
        *,
        width: int,
        text_font: tkfont.Font,
        placeholder_font: tkfont.Font,
        placeholder_color: str,
        always_show_placeholder: bool = False,
    ) -> RoundedEntry:
        field = RoundedEntry(
            parent,
            self.images,
            var,
            text_font,
            width=width,
            height=px(36),
            bg=config.COLOR_LIST,
            fill=config.COLOR_ROW,
            border=config.COLOR_BORDER,
            focus_border=config.COLOR_ACCENT,
            placeholder=placeholder,
            placeholder_font=placeholder_font,
            placeholder_color=placeholder_color,
            always_show_placeholder=always_show_placeholder,
            radius=px(9),
            menu_font=self.fonts["small"],
        )
        field.grid(row=0, column=column, sticky="ew", padx=(0, px(6)))
        return field

    def _build_publish_empty_state(self, px) -> None:
        self._publish_empty_frame = tk.Frame(self._publish_canvas, bg=config.COLOR_LIST)
        tk.Label(
            self._publish_empty_frame,
            text="还没有可上架的商品",
            font=self.fonts["empty_title"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_TEXT,
        ).pack()
        self._publish_empty_hint = tk.Label(
            self._publish_empty_frame,
            text="先到“速记”页框选商品，再回来上架",
            font=self.fonts["empty_body"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_MUTED,
            justify="center",
        )
        self._publish_empty_hint.pack(pady=(px(6), 0))
        self._publish_empty_id = self._publish_canvas.create_window(
            0, 0, window=self._publish_empty_frame
        )

    def _on_publish_canvas_configure(self, event: tk.Event) -> None:
        self._publish_canvas.itemconfigure(
            self._publish_inner_id, width=max(1, event.width)
        )
        width = max(int(140 * self.s), min(int(380 * self.s), event.width - int(16 * self.s)))
        self._publish_canvas.coords(
            self._publish_empty_id, event.width / 2, max(0, event.height / 2 - int(5 * self.s))
        )
        self._publish_canvas.itemconfigure(self._publish_empty_id, width=width)
        self._publish_empty_hint.configure(wraplength=max(int(120 * self.s), width - int(10 * self.s)))
        self._update_publish_scrollregion()

    def _on_publish_page_configure(self, event: tk.Event) -> None:
        wrap = max(int(200 * self.s), event.width - int(8 * self.s))
        try:
            self._publish_msg_label.configure(wraplength=wrap)
        except tk.TclError:
            pass

    def _update_publish_scrollregion(self) -> None:
        try:
            if not self._publish_list_inner.winfo_exists():
                return
            bbox = self._publish_canvas.bbox(self._publish_inner_id)
            self._publish_canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        except tk.TclError:
            pass

    def _refresh_publish_list(self, scroll_to_bottom: bool = False) -> None:
        # 上架页每次进入时都会读取最新商品，速记时无需维护第二套控件。
        if not hasattr(self, "_publish_canvas") or (self._page != "publish" and self.items):
            return
        items = list(self._output_items())
        sync_rows(self, self._publish_list_inner, self._publish_rows, items)
        if not items:
            self._publish_empty_hint.configure(
                text="已跳过全部售罄项，可回到速记页补填商品名"
                if any(is_sold_out(i["text"]) for i in self.items) else "先到“速记”页框选商品，再回来上架"
            )
            self._publish_canvas.itemconfigure(self._publish_empty_id, state="normal")
            self._publish_canvas.configure(scrollregion=(0, 0, 0, 0))
            self._publish_scrollbar.set(0.0, 1.0)
            self._publish_canvas.yview_moveto(0)
            return
        self._publish_canvas.itemconfigure(self._publish_empty_id, state="hidden")
        try:
            self._publish_list_inner.update_idletasks()
        except tk.TclError:
            pass
        self._update_publish_scrollregion()
        self._publish_canvas.yview_moveto(1.0 if scroll_to_bottom else 0.0)

    def _refresh_tab_styles(self) -> None:
        for key, button in getattr(self, "_tab_buttons", {}).items():
            if key == self._page:
                button.set_style(config.COLOR_BG, config.COLOR_ACCENT, config.COLOR_CHIP, config.COLOR_ACCENT)
                self._tab_mark.place(in_=button, relx=0.5, rely=1, anchor="s", relwidth=0.6)
                self._tab_mark.lift()
            else:
                button.set_style(
                    config.COLOR_BG, config.COLOR_MUTED, config.COLOR_CHIP, config.COLOR_TEXT
                )

    def _show_page(self, name: str) -> None:
        if self._closing or name not in ("capture", "publish", "shelf"):
            return
        PresetDropdown.close_active(refocus=False)
        RoundedContextMenu.close_active(refocus=False)
        if name == self._page:
            if name == "publish":
                self._refresh_publish_list()
                self._update_count()
            return
        if self._page1.winfo_manager():
            self._page1.pack_forget()
        if self._page2.winfo_manager():
            self._page2.pack_forget()
        self._page = name
        if name == "capture":
            self._list_tools.pack(side="right")
            self._page1.pack(fill="both", expand=True)
            self._refresh_list()
            self._update_count()
        else:
            self._list_tools.pack_forget()
            self._page2.pack(fill="both", expand=True)
            if name == "shelf":
                self._shop_body.pack_forget()
                if self.shelf is None:
                    from .shelf import ShelfPage

                    self.shelf = ShelfPage(self._page2, self)
                    if self._shelf_draft:
                        self.shelf.restore(self._shelf_draft)
                        self._shelf_draft = []
                self.shelf.pack(fill="both", expand=True)
                self.shelf.focus_name()
            else:
                if self.shelf is not None:
                    self.shelf.pack_forget()
                self._shop_body.pack(fill="both", expand=True)
                self._refresh_publish_list()
            self._update_count()
        self._refresh_tab_styles()
        if name == "publish":
            self._schedule_publish_focus()

    def prepare_publish(self) -> None:
        if self._closing or self.overlay.is_open:
            return
        self._show_page("publish")

    def _schedule_publish_focus(self) -> None:
        if self._focus_after is not None:
            try:
                self.root.after_cancel(self._focus_after)
            except tk.TclError:
                pass
            self._focus_after = None
        try:
            self._focus_after = self.root.after_idle(self._focus_star_entry)
        except tk.TclError:
            self._focus_after = None

    def _focus_star_entry(self) -> None:
        self._focus_after = None
        if self._closing or self._page != "publish" or self.overlay.is_open:
            return
        try:
            self._star_field.focus_entry()
        except (AttributeError, tk.TclError):
            pass

    def _on_star_code_changed(self, *_args: object) -> None:
        value = self._star_var.get()
        upper = value.translate(_ASCII_UPPERCASE)
        if upper == value:
            return
        try:
            position = self._star_entry.index("insert")
        except (AttributeError, tk.TclError):
            position = len(upper)
        self._star_var.set(upper)
        try:
            self._star_entry.icursor(position)
        except (AttributeError, tk.TclError):
            pass

    def _update_publish_button(self, count=None) -> None:
        button = getattr(self, "_publish_btn", None)
        if button is None:
            return
        if self._publish_in_flight:
            button.set_text("正在发布…")
            button.set_enabled(False)
            return
        if count is None:
            count = len(self._current_names())
        button.set_text(f"上架至星光小站  ·  {count} 件" if count else "上架至星光小站")
        button.set_enabled(count > 0 and not self._closing)

    def _toggle_preset_menu(self) -> None:
        if self._closing:
            return
        if PresetDropdown._active is not None:
            PresetDropdown.close_active(refocus=True)
            return
        if self._preset_menu is not None:
            try:
                self._preset_menu.close(refocus=True)
            except (AttributeError, tk.TclError):
                pass
            self._preset_menu = None
            return
        self._open_preset_menu()

    def _open_preset_menu(self) -> None:
        if self._closing:
            return
        RoundedContextMenu.close_active(refocus=False)
        focused = self.root.focus_get()
        return_field = self._star_field
        for field in (self._star_field, self._uid_field, self._nickname_field):
            if focused is field.entry:
                return_field = field
                break
        self._preset_return_field = return_field
        presets = [
            PublishFields(preset.star_code, preset.uid, preset.nickname)
            for preset in self._preset_store.presets
        ]
        px = lambda value: int(round(value * self.s))  # noqa: E731
        menu = PresetDropdown(
            self.root,
            self.images,
            presets,
            self.fonts["chip"],
            px,
            on_save=self._save_preset,
            on_pick=self._apply_preset,
            trigger=self._preset_btn,
        )
        self._preset_menu = menu
        self._preset_btn.update_idletasks()
        x = (
            self._preset_btn.winfo_rootx()
            + self._preset_btn.winfo_width()
            - menu.width
        )
        y = self._preset_btn.winfo_rooty() + self._preset_btn.winfo_height() + px(4)
        menu.popup(x, y, self._on_preset_menu_closed)

    def _on_preset_menu_closed(self, refocus: bool) -> None:
        self._preset_menu = None
        field = self._preset_return_field
        self._preset_return_field = None
        if not refocus or self._closing or field is None:
            return
        try:
            field.focus_entry()
        except (AttributeError, tk.TclError):
            pass

    def _save_preset(self) -> None:
        if self._closing:
            return
        try:
            fields = validate_fields(
                self._star_var.get(), self._uid_var.get(), self._nickname_var.get()
            )
        except ValidationError as exc:
            message = str(exc)
            self._preset_feedback(message, "error")
            target_field = self._uid_field if "UID" in message else self._star_field
            messagebox.showwarning("无法保存预设", message, parent=self.root)
            try:
                target_field.focus_entry()
            except (AttributeError, tk.TclError):
                pass
            return
        self._star_var.set(fields.star_code)
        self._uid_var.set(fields.uid)
        self._nickname_var.set(fields.nickname)
        try:
            self._preset_store.add(fields)
            self._preset_store.save()
        except OSError as exc:
            logger.warning("保存预设失败：%s", type(exc).__name__)
            try:
                self._preset_store.load()
            except OSError:
                self._preset_store.clear()
            self._preset_feedback("保存预设失败，请检查磁盘", "error")
            return
        self._preset_feedback(f"已保存预设：{fields.star_code}", "ok")

    def _apply_preset(self, fields: PublishFields) -> None:
        if self._closing:
            return
        self._star_var.set(fields.star_code)
        if fields.uid:
            self._uid_var.set(fields.uid)
        if fields.nickname:
            self._nickname_var.set(fields.nickname)
        self._preset_feedback(f"已填入预设：{fields.star_code}", "info")

    def _preset_feedback(self, text: str, kind: str) -> None:
        self._preset_note.configure(text=text if kind != "error" else "")
        if kind != "error":
            return
        if self._page == "shelf":
            self.shelf.message(text, kind)
        else:
            self._set_publish_message(text, kind)

    def _set_publish_message(self, text: str, kind: str = "info") -> None:
        colors = {
            "info": config.COLOR_MUTED,
            "ok": config.COLOR_MINT,
            "error": config.COLOR_RED,
            "warn": config.COLOR_AMBER,
            "busy": config.COLOR_ACCENT,
        }
        try:
            self._publish_msg_var.set(text)
            self._publish_msg_label.configure(fg=colors.get(kind, config.COLOR_MUTED))
        except (AttributeError, tk.TclError):
            pass

    def _review_flags(self, item):
        """速记筛选、计数和提交前确认共用一套判断。"""
        name = item["text"]
        if not name.strip() or is_sold_out(name):
            return False, False, False
        return (
            is_short_name(name, self.settings.short_limit),
            self.catalog.unknown(name),
            _confidence_percent(item.get("score", 1)) < config.CONFIDENCE_PUBLISH_MIN,
        )

    def _publish_warnings(self):
        merges = self.catalog.merges(self.items)
        warnings = []
        for item in self.items:
            short, unknown, low = self._review_flags(item)
            reasons = []
            if short:
                reasons.append("偏短")
            if unknown:
                reasons.append("词库外")
            if low:
                reasons.append(f"置信度 {_confidence_percent(item['score'])}%")
            if not reasons:
                continue
            if item["id"] in merges:
                pair = merges[item["id"]]
                reason = f"疑似拆分，合并后为「{pair[0]}」" if pair else "疑似与上一行拆分"
                reasons.append(reason)
            warnings.append(f"· {normalize_name(item['text'])}（{'、'.join(reasons)}）")
        return warnings

    def start_publish(self) -> None:
        if self._closing or self._publish_in_flight or self._listings is not None:
            return
        if self._pending:
            self._set_publish_message("还有商品正在识别，请稍后核对清单", "warn")
            return
        names = self._current_names()
        if not names:
            self._set_publish_message("还没有可上架的商品，先到“速记”页框选商品", "warn")
            return
        try:
            fields = validate_fields(
                self._star_var.get(), self._uid_var.get(), self._nickname_var.get()
            )
        except ValidationError as exc:
            message = str(exc)
            self._set_publish_message(message, "error")
            target_field = self._star_field if "星空码" in message else self._uid_field
            try:
                target_field.focus_entry()
            except (AttributeError, tk.TclError):
                pass
            messagebox.showwarning("账号信息有误", message, parent=self.root)
            try:
                target_field.focus_entry()
            except (AttributeError, tk.TclError):
                pass
            return
        self._star_var.set(fields.star_code)
        self._uid_var.set(fields.uid)
        self._nickname_var.set(fields.nickname)

        warnings = self._publish_warnings()
        if warnings:
            details = "\n".join(warnings[:8])
            if len(warnings) > 8:
                details += f"\n另有 {len(warnings) - 8} 件，返回速记页点「待检查」可查看全部。"
            if not messagebox.askyesno(
                "上架前确认",
                f"共 {len(names)} 件，其中 {len(warnings)} 件需要核对。\n\n{details}\n\n"
                "继续将按当前名称上架全部商品。确认这些商品都在售吗？",
                parent=self.root, default="no",
            ):
                self._set_publish_message("已取消上架，可在速记页点「待检查」核对", "warn")
                return
            # 原生对话框会继续处理 Tk 事件，期间可能有新的识别结果到达。
            if self._pending or names != self._current_names() or warnings != self._publish_warnings():
                self._set_publish_message("清单已变化，请重新核对后上架", "warn")
                return

        client_token = self._client_store.get()
        self._submitted_star = fields.star_code
        self._submitted_names = names.copy()
        self._publish_in_flight = True
        self._update_publish_button()
        self._set_publish_message("正在提交到星光小站…", "busy")

        def work() -> None:
            try:
                result = publish_items(names, fields, client_token)
            except Exception:  # noqa: BLE001 - 后台线程任何异常都转成界面提示
                logger.exception("上架请求出现异常")
                result = PublishResult(False, "上架请求出现异常，请查看日志", [], 0)
            self._publish_queue.put(result)

        threading.Thread(target=work, name="ShopNotePublish", daemon=True).start()

    def _handle_publish_result(self, result: PublishResult) -> None:
        self._publish_in_flight = False
        self._update_publish_button()
        if not result.ok:
            logger.warning("上架失败，HTTP 状态 %s", result.status or "未知")
            self._set_publish_message(f"发布失败：{result.message}", "error")
            return
        record_error = False
        try:
            self._published_store.add(result.items, self._submitted_star)
            self._published_store.save()
        except OSError as exc:
            logger.warning("保存当日上架记录失败：%s", type(exc).__name__)
            record_error = True
        count = result.count or len(result.items)
        if count == len(self._submitted_names) and self._current_names() == self._submitted_names:
            self._finish_draft()
        logger.info("上架成功：返回 %d 件", count)
        text = f"✓ {result.message}" if result.message.strip() else f"✓ 已发布 {count} 件"
        if record_error:
            text += " · 当日记录保存失败"
        self._set_publish_message(text, "warn" if record_error else "ok")

    def _bind_shortcuts(self) -> None:
        for key in ("z", "Z", "y", "Y"):
            self.root.bind(f"<Control-{key}>", self._history_key)
        self.root.bind("<Control-c>", self._on_ctrl_c)
        self.root.bind("<Control-C>", self._on_ctrl_c)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

    # -------------------------------------------------------------- list UI
    def _on_list_canvas_configure(self, event: tk.Event) -> None:
        self.list_canvas.itemconfigure(self._inner_id, width=max(1, event.width))
        self._empty_w = max(int(140 * self.s), min(int(380 * self.s), event.width - int(16 * self.s)))
        self.list_canvas.coords(self._empty_id, event.width / 2, max(0, event.height / 2 - int(5 * self.s)))
        self.list_canvas.itemconfigure(self._empty_id, width=self._empty_w)
        self._empty_hint.configure(wraplength=max(int(120 * self.s), self._empty_w - int(10 * self.s)))
        self._schedule_scroll_update()

    def _schedule_scroll_update(self, scroll_to_bottom: bool = False) -> None:
        """合并短时间内的多次滚动区更新，并保证关闭窗口时不会留下失效的 after 回调。"""
        if self._closing:
            return
        self._scroll_to_bottom = self._scroll_to_bottom or scroll_to_bottom
        if self._scroll_after is not None:
            try:
                self.root.after_cancel(self._scroll_after)
            except tk.TclError:
                pass
        try:
            self._scroll_after = self.root.after(1, self._run_scroll_update)
        except tk.TclError:
            self._scroll_after = None

    def _run_scroll_update(self) -> None:
        self._scroll_after = None
        if self._closing or not self.inner.winfo_exists():
            return
        self._update_scrollregion()
        if self._scroll_to_bottom:
            self._scroll_to_bottom = False
            self._scroll_list_to_bottom()
            self._schedule_scroll_bottom_followups()

    def _scroll_list_to_bottom(self) -> None:
        """强制完成一次布局后再滚到底，避免用到旧的 scrollregion/高度。"""
        if self._closing:
            return
        try:
            self.inner.update_idletasks()
            self._update_scrollregion()
            self.list_canvas.yview_moveto(1.0)
            self._last_auto_scroll_y = self.list_canvas.canvasy(0)
        except tk.TclError:
            pass

    def _schedule_scroll_bottom_followups(self) -> None:
        """布局完成后再次确认滚到底（行多时首帧布局可能还没结束）。"""
        if self._closing:
            return
        if self._scroll_bottom_after is not None:
            try:
                self.root.after_cancel(self._scroll_bottom_after)
            except tk.TclError:
                pass
            self._scroll_bottom_after = None
        self._scroll_bottom_rounds = 2
        try:
            self._scroll_bottom_after = self.root.after(35, self._run_scroll_bottom_settle)
        except tk.TclError:
            self._scroll_bottom_after = None

    def _run_scroll_bottom_settle(self) -> None:
        self._scroll_bottom_after = None
        if self._closing or not self.inner.winfo_exists():
            return
        # 布局变高时可继续跟随底部，用户已向上滚动时保留其阅读位置。
        if self.list_canvas.canvasy(0) < self._last_auto_scroll_y:
            return
        self._scroll_list_to_bottom()
        self._scroll_bottom_rounds -= 1
        if self._scroll_bottom_rounds > 0:
            try:
                self._scroll_bottom_after = self.root.after(55, self._run_scroll_bottom_settle)
            except tk.TclError:
                self._scroll_bottom_after = None

    def _update_scrollregion(self) -> None:
        try:
            if not self.inner.winfo_exists():
                return
            bbox = self.list_canvas.bbox(self._inner_id)
            self.list_canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        except tk.TclError:
            pass

    def _refresh_list(self, scroll_to_bottom: bool = False) -> None:
        shown = self.items
        if self._filtered:
            shown = [item for item in self.items if self._needs_check(item)]
            if not shown:
                self._filtered = False
                shown = self.items
                self._set_status("已无待检查商品，已显示全部", "ok")
        sync_rows(self, self.inner, self.rows, shown)
        if not self.items:
            self.list_canvas.itemconfigure(self._empty_id, state="hidden" if self._manual_field else "normal")
            self.list_canvas.configure(scrollregion=(0, 0, 0, 0))
            self._scrollbar.set(0.0, 1.0)
            self.list_canvas.yview_moveto(0)
            return
        self.list_canvas.itemconfigure(self._empty_id, state="hidden")
        self._schedule_scroll_update(scroll_to_bottom)

    def _needs_check(self, item):
        return is_sold_out(item['text']) or any(self._review_flags(item))

    def toggle_check(self):
        if not self._filtered and not any(map(self._needs_check, self.items)):
            self._set_status("没有待检查的商品", "info")
            return
        self._filtered = not self._filtered
        self._refresh_list()
        self._update_count()
        self.list_canvas.yview_moveto(0)
        if self._filtered:
            self._set_status("短名、低分或词库外 · 复制和上架仍含全部", "warn")
        else:
            self._set_status("已显示全部商品", "info")

    def _update_count(self, editing=None) -> None:
        if self.journal.record(self.items, editing):
            self._draft_finished = False
            self.schedule_draft()
        count = short_count = checks = sold_count = 0
        for item in self.items:
            if not item["text"].strip():
                continue
            if is_sold_out(item['text']):
                sold_count += 1
                checks += 1
                continue
            count += 1
            flags = self._review_flags(item)
            short_count += flags[0]
            checks += any(flags)
        self._check_btn.configure(text=f"显示全部 · {checks} 待查" if self._filtered else f"待检查 {checks}")
        if checks or self._filtered:
            self._check_btn.pack(side="right")
        else:
            self._check_btn.pack_forget()
        self._check_btn.set_style(
            config.COLOR_CHIP_ACTIVE if self._filtered else config.COLOR_BG,
            config.COLOR_AMBER if checks or self._filtered else config.COLOR_FAINT,
            config.COLOR_CHIP, config.COLOR_ACCENT,
        )
        restore = self.journal.can_cancel
        enabled = restore or bool(self.journal.past)
        action = "取消撤回" if restore else "撤回本次"
        self._undo_btn.configure(
            text=f"{action}（{self.journal.action_count()} 件）",
            cursor="hand2" if enabled else "arrow",
        )
        self._undo_btn.set_style(
            config.COLOR_BG, config.COLOR_MUTED if enabled else config.COLOR_FAINT,
            config.COLOR_CHIP if enabled else config.COLOR_BG,
            config.COLOR_ACCENT if enabled else config.COLOR_FAINT,
        )

        self._count_label.configure(text=f"本次已收录 {count} 件")
        alerts = []
        if short_count:
            alerts.append(f"偏短 {short_count} 件")
        if sold_count:
            alerts.append(f"售罄 {sold_count} 件")
        if alerts:
            link = "显示全部" if self._filtered else "点击检查"
            self._short_label.configure(text=f"{' · '.join(alerts)}  ·  {link}  ›")
        active, hidden = ((self._short_label, self._capture_hint) if alerts
                          else (self._capture_hint, self._short_label))
        if not active.winfo_manager():
            hidden.pack_forget()
            active.pack(anchor="w", pady=(round(6 * self.s), 0))
        if hasattr(self, "_publish_count_label"):
            self._publish_count_label.configure(
                text=f"共 {count} 件", fg=config.COLOR_ACCENT if count else config.COLOR_MUTED
            )
            if short_count:
                self._publish_short_label.configure(text=f"!  偏短 {short_count}")
                if not self._publish_short_label.winfo_manager():
                    self._publish_short_label.pack(
                        side="right", padx=(0, int(round(8 * self.s)))
                    )
            else:
                self._publish_short_label.pack_forget()
            self._update_publish_button(count)

    def _set_added_delta(self, count: int | None) -> None:
        """显示或隐藏“本次识别新增 +N 件”，只保留强调色文字，不加底色/边框。"""
        if count is None:
            self._delta_label.pack_forget()
            return
        self._delta_label.configure(text=f"+{count} 件")
        if not self._delta_label.winfo_manager():
            self._delta_label.pack(
                side="left", after=self._count_label, padx=(round(6 * self.s), 0)
            )

    def accept_name(self, item, original, name, partner=None):
        # 点击时重查，避免过期候选误改用户已经编辑过的行。
        if item["text"] != original or not any(x is item for x in self.items):
            return
        if partner is not None:
            if self.catalog.merges(self.items).get(item["id"]) != (name, partner):
                return
            self.items.pop(self.items.index(item) + 1)
        elif name not in self.catalog.suggest(original):
            return
        item["text"] = name
        item["score"] = 1.0  # 用户已确认推荐词或合并结果。
        self.journal.editing = None
        self._refresh_list()
        self._refresh_publish_list()
        self._update_count()
        self._set_added_delta(None)
        self._set_status("已合并两行" if partner else "已采用推荐词", "ok")

    def on_item_text_changed(self, item, committed=False):
        merges = self.catalog.merges(self.items)
        for row in (self.rows if self._page == "capture" else self._publish_rows):
            if row.item is item or (item.get("batch") and item.get("batch") == row.item.get("batch")
                                    and abs(item["position"] - row.item["position"]) == 1):
                row.update_offer(merges)
        self._update_count(editing=item["id"])
        if committed:
            self.journal.editing = None
            if self._page == "publish" and is_sold_out(item["text"]):
                self.root.after_idle(self._refresh_publish_list)
            if self._filtered:
                self._refresh_list()
                self._update_count()

    def _history_key(self, event):
        if self._page == "shelf" or isinstance(event.widget, tk.Text):
            return
        if isinstance(event.widget, tk.Entry) and not isinstance(event.widget.master, ItemRow):
            return
        self._move_history(event.keysym.lower() == "y")
        return "break"

    def _toggle_undo(self):
        self._move_history(self.journal.can_cancel)

    def undo(self):
        self._move_history(False)

    def redo(self):
        self._move_history(True)

    def _move_history(self, redo):
        if self._closing or self._page == "shelf" or self.overlay.is_open:
            return
        restored = self.journal.move(redo)
        if restored is None:
            return
        self._draft_finished = False
        previous = {item["id"]: item for item in self.items}
        self.items = [previous[x["id"]] if previous.get(x["id"]) == x else x for x in restored]
        self._set_added_delta(None)
        self._refresh_list(scroll_to_bottom=True)
        self._refresh_publish_list(scroll_to_bottom=True)
        self._update_count()
        self.schedule_draft()
        message = "已取消撤回" if redo else "已撤回本次操作"
        if self._page == "publish":
            self._set_publish_message(message)
        else:
            self._set_status(message, "info")

    def _restore_then_poll(self):
        # 恢复对话框也会运行 Tk 事件循环，先完成选择再消费热键和 OCR。
        try:
            self._offer_draft()
        finally:
            if not self._closing:
                self._poll_after = self.root.after(40, self._poll)

    def _offer_draft(self):
        self._restore_after = None
        items, shelf = self._draft.load()
        if not items and not shelf:
            return
        if not messagebox.askyesno(
            "恢复上次清单",
            f"速记 {len(items)} 件，售卖架 {len(shelf)} 行。是否恢复？\n"
            "恢复后请核对账号和小站发布记录。选择“否”将丢弃草稿。",
            parent=self.root,
        ):
            self._flush_draft()
            return
        self._shelf_draft = shelf
        self.items = [dict(item, id=next(self._next_id)) for item in items]
        self._refresh_list()
        self._refresh_publish_list()
        self._update_count()
        if shelf and not items:
            self._show_page("shelf")
        self._set_status("已恢复草稿，请核对后再发布", "info")

    def schedule_draft(self, *_):
        if self._closing:
            return
        if self._draft_after is not None:
            self.root.after_cancel(self._draft_after)
        self._draft_after = self.root.after(350, self._flush_draft)

    def _finish_draft(self):
        self._draft_finished = True
        self._flush_draft()

    def _flush_draft(self):
        if self._draft_after is not None:
            self.root.after_cancel(self._draft_after)
            self._draft_after = None
        rows = self.shelf.values() if self.shelf else self._shelf_draft
        items = [] if self._draft_finished else self.items
        try:
            self._draft.save(items, rows)
            self._draft_failed = False
        except OSError:
            self._draft_failed = True
            logger.warning("本地草稿写入失败")
            if self._page == "shelf":
                self.shelf.message("草稿保存失败，请检查磁盘", "warn")
            elif self._page == "publish":
                self._set_publish_message("草稿保存失败，请检查磁盘", "warn")
            else:
                self._set_status("草稿保存失败，请检查磁盘", "warn")

    def delete_item(self, item: dict) -> None:
        if any(current is item for current in self.items):
            self.items.remove(item)
            self._refresh_list()
            self._refresh_publish_list()
            self._update_count(editing=item["id"] if not item["text"].strip() else None)
            if not self._current_names():
                self._set_added_delta(None)
            self._set_status("已移除 1 件", "info")

    # ----------------------------------------------------------- user actions
    def repeat_capture(self):
        if config.SINGLE and not self._engine_ready:
            return
        if (self._closing or self.overlay.is_open or self._settings_dialog is not None
                or self._catalog_dialog is not None or self._ocr_fatal):
            return
        if self._page != "capture":
            self._show_page("capture")
        if self._pending >= 3:
            self._set_status("识别队列已满，请稍后再试", "warn")
            return
        try:
            crop = self.overlay.repeat()
        except Exception:
            self._set_status("重复截图失败，请重新框选", "error")
            return
        if crop is None:
            self._set_status(f"没有可用选区，请先按 {self.capture_hotkey} 框选", "warn")
            return
        self._on_region_selected(crop)

    def start_capture(self) -> None:
        if config.SINGLE and not self._engine_ready and not self._ocr_fatal:
            return
        if self.overlay.is_open or self._closing:
            return
        if self._settings_dialog is not None or self._catalog_dialog is not None:
            return
        if self._page != "capture":
            self._show_page("capture")
        if self._ocr_fatal:
            messagebox.showwarning("识别引擎不可用", self._ocr_fatal, parent=self.root)
            return
        try:
            self.overlay.open()
        except Exception as exc:  # noqa: BLE001 - 截图失败时给出界面提示
            self._set_status("截图失败，请确认没有程序独占全屏", "error")
            messagebox.showerror("无法截图", f"{type(exc).__name__}: {exc}", parent=self.root)

    def _on_region_selected(self, crop: Image.Image) -> None:
        if self._ocr_fatal:
            return
        if self._filtered:
            self.toggle_check()
        self._pending += 1
        self._timing_var.set("识别中…")
        self._set_status("正在识别…", "busy")
        self.ocr.submit(crop)

    def _on_capture_cancel(self) -> None:
        self._set_status("已取消框选", "info")

    def _merge_duplicates(self) -> int:
        """去掉列表里重复的商品名（忽略首尾空白），返回移除的数量。

        合并时保留同一商品名中较高的识别置信度。
        """
        by_name: dict[str, dict] = {}
        kept: list[dict] = []
        removed = 0
        for item in self.items:
            text = normalize_name(item.get("text", ""))
            if text and not is_sold_out(text) and text in by_name:
                _raise_item_score(by_name[text], item.get("score", 1.0))
                removed += 1
                continue
            if text:
                by_name[text] = item
            kept.append(item)
        self.items = kept
        return removed

    def _refresh_dedupe_button(self) -> None:
        self._dedupe_btn.set_toggle("去重", self.dedupe)

    def _refresh_topmost_button(self) -> None:
        self._topmost_btn.set_toggle("置顶", self.topmost)

    def toggle_dedupe(self) -> None:
        self.dedupe = not self.dedupe
        self._refresh_dedupe_button()
        if self.dedupe:
            removed = self._merge_duplicates()
            if removed:
                self._refresh_list()
                self._refresh_publish_list()
                self._update_count()
                self._set_status(f"已合并 {removed} 个重复项", "ok")
            else:
                self._set_status("已开启去重，新收录的商品会自动筛重", "info")
        else:
            self._set_status("已关闭去重，相同商品名会保留多次", "info")

    def toggle_topmost(self) -> None:
        self.topmost = not self.topmost
        try:
            self.root.attributes("-topmost", self.topmost)
        except tk.TclError:
            pass
        self._refresh_topmost_button()
        self._set_status("窗口已置顶" if self.topmost else "已取消置顶", "info")

    def clear_items(self) -> None:
        count = sum(1 for item in self.items if normalize_name(item.get("text", "")))
        if count == 0:
            self._set_status("列表已经是空的", "info")
            return
        if not messagebox.askyesno("清空列表", f"确定清空这 {count} 个商品名吗？", parent=self.root):
            return
        self.items.clear()
        self._refresh_list()
        self._refresh_publish_list()
        self._update_count()
        self._set_added_delta(None)
        self._set_status("列表已清空", "info")

    def copy_all(self) -> None:
        names = self._current_names()
        skipped = sum(is_sold_out(i["text"]) for i in self.items)
        if not names and skipped:
            self._set_status("全部已售罄，剪贴板未更改", "warn")
            return
        if not names:
            self._set_status(f"列表为空，按 {self.capture_hotkey} 框选或点「添加商品」", "warn")
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append("\n".join(names))
            self.root.update_idletasks()
        except tk.TclError as exc:
            self._set_status("复制失败，请重试", "error")
            messagebox.showerror("复制失败", str(exc), parent=self.root)
            return
        self._finish_draft()
        suffix = f" · 已跳过 {skipped} 件售罄商品" if skipped else ""
        self._set_status(f"已复制 {len(names)} 个商品名到剪贴板{suffix}", "ok")
        self._copy_btn.set_text("✓  已复制")
        if self._copy_reset_after is not None:
            try:
                self.root.after_cancel(self._copy_reset_after)
            except tk.TclError:
                pass
        self._copy_reset_after = self.root.after(1600, self._reset_copy_button)

    def _reset_copy_button(self) -> None:
        self._copy_reset_after = None
        self._copy_btn.set_text("复制全部  ·  一行一个商品")

    def show_window(self) -> None:
        if self.overlay.is_open or self._closing:
            return
        try:
            if self.root.state() == "iconic":
                self.root.deiconify()
            self.root.deiconify()
            self.root.lift()
            if not self.topmost:
                self.root.attributes("-topmost", True)
                self.root.after(120, self._release_temporary_topmost)
            self.root.focus_force()
            self.root.update_idletasks()
            winapi.set_foreground_window(winapi.root_hwnd(self.root))
        except tk.TclError:
            pass

    def _release_temporary_topmost(self) -> None:
        if not self.topmost and not self._closing:
            try:
                self.root.attributes("-topmost", False)
            except tk.TclError:
                pass

    def _on_ctrl_c(self, _event: tk.Event):
        try:
            focused = self.root.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if isinstance(focused, (tk.Entry, tk.Text)):
            return None
        self.copy_all()
        return "break"

    def _on_mousewheel(self, event: tk.Event):
        if self.overlay.is_open:
            return None
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return None
        publish_canvas = getattr(self, "_publish_canvas", None)
        node = widget
        while node is not None:
            if self.shelf is not None and node is self.shelf.canvas:
                if node.yview() != (0.0, 1.0):
                    node.yview_scroll(-1 if event.delta > 0 else 1, "units")
                return "break"
            if node is self.list_canvas:
                steps = int(-event.delta / 120 * 3) or (-3 if event.delta > 0 else 3)
                self.list_canvas.yview_scroll(steps, "units")
                return "break"
            if publish_canvas is not None and node is publish_canvas:
                steps = int(-event.delta / 120 * 3) or (-3 if event.delta > 0 else 3)
                self._publish_canvas.yview_scroll(steps, "units")
                return "break"
            node = getattr(node, "master", None)
        return None

    # --------------------------------------------------------------- status
    def _set_status(self, text: str, kind: str) -> None:
        colors = {
            "loading": config.COLOR_ACCENT,
            "busy": config.COLOR_ACCENT,
            "ready": config.COLOR_MINT,
            "ok": config.COLOR_MINT,
            "warn": config.COLOR_AMBER,
            "error": config.COLOR_RED,
            "info": config.COLOR_MUTED,
        }
        self._status_kind = kind
        try:
            self._status_var.set(text)
            self._dot.configure(fg=colors.get(kind, config.COLOR_MUTED))
        except tk.TclError:
            pass

    # ---------------------------------------------------------- OCR / 热键
    def _poll(self) -> None:
        if self._closing:
            return
        try:
            hotkeys = self.hotkeys
            while True:
                if hotkeys is None or self._settings_dialog is not None or self._catalog_dialog is not None:
                    break
                try:
                    hotkey_id = hotkeys.events.get_nowait()
                except queue.Empty:
                    break
                logger.info("收到全局热键：id=%s", hotkey_id)
                if self.overlay.is_open or self._listings is not None:
                    continue
                if hotkey_id == 1:
                    self.start_capture()
                elif hotkey_id == 2:
                    self.show_window()
                elif hotkey_id == 3:
                    self.repeat_capture()
            while True:
                try:
                    kind, payload = self.ocr.results.get_nowait()
                except queue.Empty:
                    break
                self._handle_ocr_event(kind, payload)
            while True:
                try:
                    publish_result = self._publish_queue.get_nowait()
                except queue.Empty:
                    break
                self._handle_publish_result(publish_result)
            if self.shelf is not None and self.shelf.busy:
                self.shelf.poll()
        finally:
            if not self._closing:
                self._poll_after = self.root.after(40, self._poll)

    def _handle_ocr_event(self, kind: str, payload) -> None:
        if kind == "progress":
            self._capture_btn.loading(*payload)
        elif kind == "ready":
            self._engine_ready = True
            if config.SINGLE:
                from .installation import confirm_start, bundle
                self._capture_btn.loading()
                try:
                    confirm_start(bundle(), config.APP_VERSION)
                except OSError:
                    self._set_status("无法保存新版本状态，下次启动将恢复旧版", "warn")
                if os.environ.get("SHOPNOTE_REVERTED") == "1":
                    self._set_status("上次更新未完成，已恢复可用版本", "warn")
            self._timing_var.set("")
            if self._pending == 0 and self._status_kind == "loading":
                self._set_status(f"识别已就绪 · 按 {self.capture_hotkey} 框选", "ready")
        elif kind == "fatal":
            self._capture_btn.loading()
            self._ocr_fatal = str(payload)
            self._pending = 0
            self._set_status("OCR 引擎加载失败", "error")
            self.root.after(
                50,
                lambda: messagebox.showerror(
                    "识别引擎加载失败",
                    ("请重新启动小站速记，检查磁盘空间和运行环境。" if config.SINGLE else
                     f"{self._ocr_fatal}\n\n请确认依赖已通过 setup.bat 安装完整。"),
                    parent=self.root,
                ),
            )
        elif kind == "result":
            self._pending = max(0, self._pending - 1)
            if isinstance(payload, OcrJobResult):
                self._handle_result(payload)

    def _handle_result(self, result: OcrJobResult) -> None:
        if not result.ok:
            self._timing_var.set(f"识别 {result.elapsed:.2f}s")
            self._set_added_delta(None)
            self._set_status("识别失败，请再试一次", "error")
            return
        self._timing_var.set(f"识别 {result.elapsed:.2f}s")
        if not result.names:
            self._set_added_delta(None)
            if result.line_count == 0:
                self._set_status("没有识别到文字，请重新框选", "warn")
            else:
                self._set_status("识别到文字，但没有匹配到商品名", "warn")
            return

        self._collect_names(result.names)

    def _collect_names(self, names, *, manual=False):
        """OCR 结果与已确认的手动输入共用去重、检查和撤回逻辑。"""
        matches: dict[str, list[dict]] = {}
        for item in self.items:
            text = normalize_name(item.get("text", ""))
            if text:
                matches.setdefault(text, []).append(item)
        new_count = dup_count = improved_count = short_count = sold_count = 0
        batch = uuid.uuid4().hex
        for position, name in enumerate(names):
            text = normalize_name(name.text)
            if not text:
                continue
            sold = is_sold_out(text)
            sold_count += sold
            short_count += not sold and is_short_name(text, self.settings.short_limit)
            score = float(name.score)
            if self.dedupe and not sold and text in matches:
                dup_count += 1
                for existing in matches[text]:
                    if _raise_item_score(existing, score):
                        improved_count += 1
                continue
            item = {"id": next(self._next_id), "text": text, "score": score,
                    "batch": batch, "position": position}
            self.items.append(item)
            matches.setdefault(text, []).append(item)
            new_count += 1
        self._set_added_delta(new_count - sold_count)
        if new_count or improved_count:
            self._refresh_list(scroll_to_bottom=True)
            self._refresh_publish_list(scroll_to_bottom=True)
            self._update_count()
            chime = play_warning if short_count or sold_count else play_success
            if new_count and self.settings.sound and not chime():
                logger.warning("提示音播放失败")
        else:
            # 全部被去重时列表内容没变，但每次识别成功也要让用户看到最底部。
            self._schedule_scroll_update(scroll_to_bottom=True)
        if sold_count:
            extra = f" · 另有 {short_count} 个短名待查" if short_count else ""
            self._set_status(f"已售罄 {sold_count} 件，复制和上架时跳过{extra}", "warn")
            return
        if manual:
            if dup_count:
                self._set_status("商品已存在，未重复添加" + ("，已更新置信度" if improved_count else ""), "info")
            elif short_count:
                self._set_status("已添加，商品名偏短，请核对", "warn")
            elif self.catalog.unknown(names[0].text):
                self._set_status("已添加，商品名不在词库中，请核对", "warn")
            else:
                self._set_status("已手动添加 1 件商品", "ok")
            return
        if short_count and new_count:
            self._set_status(f"本次有 {short_count} 个短名，请检查商品名是否被拆分", "warn")
        elif new_count == 0:
            message = f"识别到 {dup_count} 件，均已存在（去重已开启）"
            if improved_count:
                message = (
                    f"识别到 {dup_count} 件，均已存在"
                    f" · 已更新 {improved_count} 件置信度（去重已开启）"
                )
            self._set_status(message, "info")
        elif dup_count:
            message = f"新增 {new_count} 件 · 跳过 {dup_count} 件重复"
            if improved_count:
                message += f" · 更新 {improved_count} 件置信度"
            self._set_status(message, "ok")
        else:
            self._set_status(f"本次新增 {new_count} 件", "ok")

    # ------------------------------------------------------- 快捷键文案
    def _update_hotkey_texts(self) -> None:
        try:
            self._capture_btn.set_hotkey(self.capture_hotkey)
            self._empty_hint.configure(
                text=f"按 {self.capture_hotkey} 框选货架上的单个名称，\n或框选店主列表里的整页商品"
            )
            self._footer_label.configure(
                text=(
                    f"{self.capture_hotkey} 框选  ·  {self.repeat_hotkey} 重复选区  ·  {self.review_hotkey} 呼出窗口"
                    "  ·  Ctrl+Z 撤回 / Ctrl+Y 取消撤回"
                )
            )
        except (AttributeError, tk.TclError):
            pass

    def _output_items(self):
        return (item for item in self.items if item["text"].strip() and not is_sold_out(item["text"]))

    def _current_names(self) -> list[str]:
        return [normalize_name(item["text"]) for item in self._output_items()]

    # ------------------------------------------------------------- 设置
    @staticmethod
    def _bindings(*keys):
        return [(index, *parse_hotkey(key)) for index, key in enumerate(keys, 1)]

    def _rebind_hotkeys(self, capture: str, review: str, repeat: str) -> tuple[bool, str]:
        old_bindings = self._bindings(self.capture_hotkey, self.review_hotkey, self.repeat_hotkey)
        new_bindings = self._bindings(capture, review, repeat)
        try:
            self.hotkeys.stop()
        except Exception:  # noqa: BLE001
            pass
        new_hotkeys = GlobalHotkeys(new_bindings)
        if new_hotkeys.start():
            self.hotkeys = new_hotkeys
            self.capture_hotkey = capture
            self.review_hotkey = review
            self.repeat_hotkey = repeat
            self._last_hotkey_error = ""
            self._update_hotkey_texts()
            logger.info("全局热键已更新：框选=%s，呼出=%s", capture, review)
            return True, ""
        errs = "；".join(new_hotkeys.errors) or "未知原因"
        logger.warning("全局热键更新失败")
        try:
            new_hotkeys.stop()
        except Exception:  # noqa: BLE001
            pass
        restored = GlobalHotkeys(old_bindings)
        restored.start()
        self.hotkeys = restored
        self._last_hotkey_error = errs
        return False, errs

    def change_theme(self, dark):
        if self._closing or dark == config.DARK:
            return
        # 只保存外观，不重新注册热键或重置本次运行的临时开关。
        self._save_theme("night" if dark else "day")

    def _save_theme(self, mode):
        self.settings = replace(self.settings, theme=mode)
        self._apply_theme()
        try:
            save_settings(self.settings, self._settings_path)
        except OSError:
            messagebox.showwarning("外观", "本次已切换，未能保存到本机。", parent=self.root)

    def _apply_theme(self):
        if self._theme_after is not None:
            self.root.after_cancel(self._theme_after)
            self._theme_after = None
        theme.repaint(self.root, theme.is_dark(self.settings.theme))
        self._schedule_theme_check()

    def _schedule_theme_check(self):
        if not self._closing and self.settings.theme == "system":
            self._theme_after = self.root.after(5000, self._check_system_theme)

    def _check_system_theme(self):
        self._theme_after = None
        if self._closing or self.settings.theme != "system":
            return
        # 弹窗和截图期间保持画面稳定，关闭后在下一轮更新。
        if not self.overlay.is_open and not any(
            isinstance(w, tk.Toplevel) for w in self.root.winfo_children()
        ) and not (PresetDropdown._active or RoundedContextMenu._active):
            theme.repaint(self.root, winapi.system_dark())
        self._schedule_theme_check()

    def apply_settings(self, new_settings: Settings) -> tuple[bool, str]:
        if (new_settings.theme != self.settings.theme
                and new_settings == replace(self.settings, theme=new_settings.theme)):
            self._save_theme(new_settings.theme)
            return True, ""
        if len({new_settings.capture_hotkey, new_settings.review_hotkey, new_settings.repeat_hotkey}) < 3:
            return False, "快捷键不能相同，请换一个。"
        if (
            new_settings.capture_hotkey != self.capture_hotkey
            or new_settings.review_hotkey != self.review_hotkey
            or new_settings.repeat_hotkey != self.repeat_hotkey
        ):
            ok, errs = self._rebind_hotkeys(
                new_settings.capture_hotkey, new_settings.review_hotkey, new_settings.repeat_hotkey
            )
            if not ok:
                self._set_status(f"快捷键修改失败：{errs}", "error")
                return False, f"新的快捷键注册失败：{errs}\n原快捷键保持不变。"

        self.topmost = new_settings.topmost
        self.dedupe = new_settings.dedupe
        try:
            self.root.attributes("-topmost", self.topmost)
        except tk.TclError:
            pass
        self._refresh_topmost_button()
        self._refresh_dedupe_button()
        merged = 0
        if self.dedupe:
            merged = self._merge_duplicates()
            if merged:
                self._refresh_list()
                self._refresh_publish_list()
                self._update_count()

        limit_changed = self.settings.short_limit != new_settings.short_limit
        self.settings = new_settings
        self._apply_theme()
        if limit_changed:
            for row in itertools.chain(self.rows, self._publish_rows):
                row._refresh_short_name()
            if self._filtered:
                self._refresh_list()
            self._update_count()

        warning = ""
        try:
            save_settings(new_settings, self._settings_path)
        except OSError as exc:
            warning = f"设置已生效，但写入配置文件失败：{exc}"
            logger.warning("保存设置失败：%s", type(exc).__name__)
        self._set_status("设置已保存", "ok")
        if merged and self.dedupe:
            self._set_status(f"设置已保存 · 已合并 {merged} 个重复项", "ok")
        return True, warning

    def _open_privacy(self):
        self.open_settings()
        if self._settings_dialog is not None:
            self._settings_dialog._show_more(direct=True)

    def open_settings(self) -> None:
        if self._closing or self.overlay.is_open or self._catalog_dialog is not None:
            return
        if self._settings_dialog is not None:
            try:
                self._settings_dialog._win.lift()
            except tk.TclError:
                pass
            return
        self._settings_dialog = SettingsDialog(self)

    def open_catalog(self) -> None:
        if self._closing or self.overlay.is_open:
            return
        if self._catalog_dialog is not None:
            try:
                self._catalog_dialog._win.lift()
            except tk.TclError:
                pass
            return
        from .catalog_ui import CatalogDialog
        self._catalog_dialog = CatalogDialog(self)

    def open_listings(self):
        if self._closing or self.overlay.is_open or self._listings is not None:
            return
        if self._page == "publish":
            if self._publish_in_flight:
                return
            store = self._published_store
        elif self._page == "shelf" and not self.shelf.busy:
            store = self.shelf.records
        else:
            return
        from .listings import ListingsDialog
        self._listings = ListingsDialog(self, store, shelf=self._page == "shelf")

    def _on_close(self) -> None:
        if self._listings is not None and self._listings.busy:
            return
        if self._closing:
            return
        self._closing = True
        self.overlay.clear_flash()
        if self._restore_after is None and (self._draft_after is not None or self._draft_failed):
            self._flush_draft()
        for attr in (
            "_ocr_start",
            "_theme_after",
            "_restore_after",
            "_draft_after",
            "_poll_after",
            "_copy_reset_after",
            "_scroll_after",
            "_scroll_bottom_after",
            "_focus_after",
        ):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self.root.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        if self._star_code_trace_id is not None:
            try:
                self._star_var.trace_remove("write", self._star_code_trace_id)
            except tk.TclError:
                pass
            self._star_code_trace_id = None
        for dialog in (self._listings, self._catalog_dialog, self._settings_dialog):
            if dialog is not None:
                try:
                    dialog.close()
                except Exception:  # noqa: BLE001
                    pass
        try:
            self.hotkeys.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.ocr.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            PresetDropdown.close_active(refocus=False)
        except (AttributeError, tk.TclError):
            pass
        try:
            RoundedContextMenu.close_active(refocus=False)
        except (AttributeError, tk.TclError):
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


class SettingsDialog:
    """模态设置面板：快捷键录制 + 其他设置开关。"""

    def __init__(self, app: ShopNoteApp) -> None:
        self.app = app
        self._closed = False
        self._preview_after = None
        self._entries: dict[str, tk.Entry] = {}
        s = app.s
        px = lambda value: int(round(value * s))  # noqa: E731
        bg = config.COLOR_BG
        win = tk.Toplevel(app.root)
        self._win = win
        win.withdraw()
        win.title("设置")
        win.configure(bg=bg)
        win.resizable(False, False)
        try:
            ico = config.ROOT_DIR / "assets" / "icon.ico"
            if ico.exists():
                win.iconbitmap(default=str(ico))
        except tk.TclError:
            pass
        w = px(470)
        win.transient(app.root)

        outer = tk.Frame(win, bg=bg)
        outer.pack(fill="both", expand=True, padx=px(22), pady=px(16))
        heading = tk.Frame(outer, bg=bg)
        heading.pack(fill="x", pady=(0, px(6)))
        tk.Label(heading, text="设置", font=app.fonts["title"], bg=bg, fg=config.COLOR_TEXT).pack(side="left")
        self._outer = outer
        self._more = None
        self.more_button = FlatButton(
            heading, "更多  ›", self._show_more, app.fonts["chip"], bg=config.COLOR_CHIP,
            fg=config.COLOR_ACCENT, hover_bg=config.COLOR_ROW_HOVER,
        )
        self.more_button.pack(side="right", padx=(px(6), 0))
        self.catalog_button = FlatButton(
            heading, "商品列表  ›", app.open_catalog, app.fonts["chip"], bg=config.COLOR_CHIP,
            fg=config.COLOR_ACCENT, hover_bg=config.COLOR_ROW_HOVER,
        )
        self.catalog_button.pack(side="right")
        hot_card = RoundedCard(
            outer,
            app.images,
            fill=config.COLOR_PANEL,
            bg=bg,
            radius=px(14),
            padding=px(12),
            outline=config.COLOR_BORDER,
        )
        hot_card.pack(fill="x")
        body = hot_card.body
        tk.Label(
            body, text="快捷键", font=app.fonts["count"], bg=config.COLOR_PANEL, fg=config.COLOR_TEXT
        ).pack(anchor="w")
        tk.Label(
            body,
            text="点击框后，直接按下想用的按键组合（例如 Alt+1）",
            font=app.fonts["small"],
            bg=config.COLOR_PANEL,
            fg=config.COLOR_MUTED,
        ).pack(anchor="w", pady=(px(1), px(3)))
        self.capture_entry = self._make_hotkey_row(body, "框选商品", app.capture_hotkey, "capture")
        self.repeat_entry = self._make_hotkey_row(body, "重复选区", app.repeat_hotkey, "repeat")
        self.review_entry = self._make_hotkey_row(body, "呼出窗口", app.review_hotkey, "review")
        tk.Label(
            body,
            text=(
                "F1–F12 可单独使用，字母和数字需搭配 Ctrl 或 Alt。"
            ),
            font=app.fonts["small"],
            bg=config.COLOR_PANEL,
            fg=config.COLOR_FAINT,
            justify="left",
            wraplength=px(384),
        ).pack(anchor="w", pady=(px(4), 0))

        behavior_card = RoundedCard(
            outer,
            app.images,
            fill=config.COLOR_PANEL,
            bg=bg,
            radius=px(14),
            padding=px(12),
            outline=config.COLOR_BORDER,
        )
        behavior_card.pack(fill="x", pady=(px(10), 0))
        body = behavior_card.body
        behavior_header = tk.Frame(body, bg=config.COLOR_PANEL)
        behavior_header.pack(fill="x", pady=(0, px(1)))
        tk.Label(behavior_header, text="其他设置", font=app.fonts["count"],
                 bg=config.COLOR_PANEL, fg=config.COLOR_TEXT).pack(side="left")
        self.system_switch = ToggleSwitch(
            behavior_header, app.images, app.settings.theme == "system",
            bg=config.COLOR_PANEL, scale=app.s,
        )
        self.system_switch.pack(side="right")
        tk.Label(behavior_header, text="深色模式随系统切换", font=app.fonts["small"],
                 bg=config.COLOR_PANEL, fg=config.COLOR_MUTED).pack(side="right", padx=px(8))
        self.topmost_switch = self._make_toggle_row(
            body, "启动时窗口置顶", "打开程序就置顶，方便边看游戏边核对", app.settings.topmost
        )
        self.dedupe_switch = self._make_toggle_row(
            body, "启动时开启去重", "保存后立即生效，主界面可临时切换", app.settings.dedupe
        )
        self.sound_switch = self._make_toggle_row(
            body,
            "识别提示音",
            "正常响一声，短名或售罄响两声",
            app.settings.sound,
            action_label="试听",
            action=self._preview_sound,
        )
        limit_row = tk.Frame(body, bg=config.COLOR_PANEL)
        limit_row.pack(fill="x", pady=(px(5), 0))
        limit_text = tk.Frame(limit_row, bg=config.COLOR_PANEL)
        limit_text.pack(side="left")
        tk.Label(limit_text, text="商品名过短提醒", font=app.fonts["item"],
                 bg=config.COLOR_PANEL, fg=config.COLOR_TEXT).pack(anchor="w")
        hint = tk.Label(limit_text, font=app.fonts["small"], bg=config.COLOR_PANEL,
                        fg=config.COLOR_MUTED)
        hint.pack(anchor="w")
        self.short_limit = ShortNameSlider(limit_row, app, app.settings.short_limit, hint)
        self.short_limit.pack(side="right")

        self._error_var = tk.StringVar(master=win, value="")
        tk.Label(
            outer,
            textvariable=self._error_var,
            font=app.fonts["small"],
            bg=bg,
            fg=config.COLOR_RED,
            anchor="w",
            justify="left",
            wraplength=px(420),
            height=2,
        ).pack(fill="x", pady=(px(4), 0))

        buttons = tk.Frame(outer, bg=bg)
        buttons.pack(fill="x", pady=(px(2), 0))
        PillButton(
            buttons,
            "保存设置",
            self._save,
            app.images,
            app.fonts["copy"],
            height=px(40),
            width=px(140),
            bg=bg,
        ).pack(side="right")
        FlatButton(
            buttons,
            "取消",
            self.close,
            app.fonts["chip"],
            bg=bg,
            fg=config.COLOR_MUTED,
            hover_bg=config.COLOR_CHIP,
            hover_fg=config.COLOR_TEXT,
            padx=px(16),
            pady=px(8),
        ).pack(side="right", padx=(0, px(4)))
        footer = tk.Frame(outer, bg=bg)
        footer.pack(fill="x", pady=(px(2), 0))
        tk.Label(footer, text=f"{config.APP_NAME} v{config.APP_VERSION}   ·   设置保存在本机",
                 font=app.fonts["footer"], bg=bg, fg=config.COLOR_FAINT).pack(side="left")
        self._update_cancel = threading.Event()
        self._update_job = None
        self._update_busy = False
        self.update_button = FlatButton(
            footer, "检查更新", self._check_update, app.fonts["footer"], bg=bg, fg=config.COLOR_MUTED,
            hover_bg=config.COLOR_CHIP, hover_fg=config.COLOR_ACCENT, padx=px(7), pady=px(2))
        self.update_button.pack(side="left", padx=(px(6), 0))

        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        # 卡片高度跟随内容计算（文字换行、不同 DPI 下都不会被固定高度裁掉），再按实际内容确定窗口高度。
        win.update_idletasks()
        hot_card.configure(height=hot_card.body.winfo_reqheight() + 2 * px(12))
        behavior_card.configure(height=behavior_card.body.winfo_reqheight() + 2 * px(12))
        win.geometry(f"{w}x{px(672)}")
        win.update_idletasks()
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        rw, rh = app.root.winfo_width(), app.root.winfo_height()
        h = outer.winfo_reqheight() + 2 * px(16)
        win.geometry(f"{w}x{h}+{max(0, rx + (rw - w) // 2)}+{max(0, ry + (rh - h) // 2)}")
        win.update_idletasks()
        try:
            if app.topmost:
                win.attributes("-topmost", True)
        except tk.TclError:
            pass
        win.deiconify()
        try:
            win.grab_set()
        except tk.TclError:
            pass
        win.lift()
        win.focus_force()
        try:
            winapi.set_dark_titlebar(winapi.root_hwnd(win), config.DARK)
        except Exception:  # noqa: BLE001
            pass

    def _show_more(self, direct=False):
        win, app = self._win, self.app
        px = lambda v: round(v * app.s)
        back = self.close if direct else self._back
        if self._more is None:
            page = self._more = tk.Frame(win, bg=config.COLOR_BG)
            heading = tk.Frame(page, bg=config.COLOR_BG)
            heading.pack(fill="x", pady=(0, px(12)))
            FlatButton(heading, "‹  返回" if direct else "‹  返回设置", back, app.fonts["chip"],
                       bg=config.COLOR_CHIP, fg=config.COLOR_ACCENT,
                       hover_bg=config.COLOR_ROW_HOVER).pack(side="left")
            tk.Label(heading, text=f"{config.APP_NAME}  v{config.APP_VERSION}", font=app.fonts["small"],
                     bg=config.COLOR_BG, fg=config.COLOR_MUTED).pack(side="right")
            sections = (
                ("隐私与数据使用", (
                    ("本机识别", "截图仅在本机识别，不上传。草稿、账号预设及发布凭据保存在本机，请勿分享 data 文件夹。"),
                    ("商品列表", "词库来自星光小站公开商品分组。手动更新只保存商品名。检查软件更新会访问 GitHub，不上传账号或截图。"),
                    ("上架与寄售", "星光小站会公开星空码、商品名及选填的UID、昵称。寄售还会公开数量和选填价格。代发请先征得本人同意。"),
                    ("发布与下架", "提交时另发送客户端标识。本机记录星空码后四位、商品名、编号和发布凭据。在「管理已上架」下架时发送编号和发布凭据。"),
                )),
                ("非官方声明与致谢", (("", "小站速记为独立工具，与游戏官方及星光小站无隶属关系，未获其背书。感谢星光小站提供公开数据，感谢 RapidOCR 提供识别支持。"),)),
            )
            for title, rows in sections:
                card = RoundedCard(page, app.images, fill=config.COLOR_PANEL, bg=config.COLOR_BG,
                                   radius=px(14), padding=px(14), outline=config.COLOR_BORDER)
                card.pack(fill="x", pady=(0, px(12)))
                def label(text, font, color, gap=0):
                    tk.Label(card.body, text=text, font=app.fonts[font], fg=color,
                             bg=config.COLOR_PANEL, wraplength=px(390), justify="left",
                             anchor="w").pack(fill="x", pady=(px(gap), 0))
                label(title, "count", config.COLOR_TEXT)
                for name, detail in rows:
                    if name:
                        label(name, "chip", config.COLOR_MINT, 8)
                    label(detail, "small", config.COLOR_MUTED, 2)
                card.body.update_idletasks()
                card.configure(height=card.body.winfo_reqheight() + 2 * px(14))
            def policy():
                import webbrowser
                if not webbrowser.open(config.SHOP_API_BASE + "/legal?tab=privacy"):
                    messagebox.showinfo("隐私政策", config.SHOP_API_BASE + "/legal?tab=privacy", parent=win)

            footer = tk.Frame(page, bg=config.COLOR_BG)
            footer.pack(fill="x")
            tk.Label(footer, text="© 2026 LingWindT", font=app.fonts["chip"], bg=config.COLOR_BG,
                     fg=config.COLOR_TEXT).pack(side="left")
            if config.SINGLE:
                FlatButton(footer, "导入旧版", self._import_old, app.fonts["small"],
                           bg=config.COLOR_BG, fg=config.COLOR_MUTED,
                           hover_bg=config.COLOR_CHIP).pack(side="left", padx=px(6))
            FlatButton(footer, "星光小站隐私政策 ↗", policy, app.fonts["small"],
                       bg=config.COLOR_BG, fg=config.COLOR_ACCENT,
                       hover_bg=config.COLOR_CHIP).pack(side="right")
            FlatButton(page, "AGPL-3.0-only   ·   可再分发，不提供担保   ›", self._show_license,
                       app.fonts["footer"], bg=config.COLOR_BG, fg=config.COLOR_MUTED,
                       hover_bg=config.COLOR_CHIP, padx=0, pady=px(4)).pack(anchor="w")
        self._outer.pack_forget()
        self._more.pack(fill="both", expand=True, padx=px(22), pady=px(16))
        win.title("隐私说明" if direct else "更多")
        win.focus_set()
        win.bind("<Escape>", lambda e: back())

    def _show_license(self):
        from tkinter.scrolledtext import ScrolledText

        try:
            license_text = (config.ROOT_DIR / "LICENSE").read_text(encoding="utf-8")
        except OSError:
            messagebox.showerror("许可证", "无法读取程序目录中的 LICENSE 文件。", parent=self._win)
            return
        panel = tk.Toplevel(self._win)
        panel.title("小站速记 · AGPL-3.0-only")
        panel.transient(self._win)
        panel.geometry(self._win.geometry())
        body = ScrolledText(panel, wrap="word", padx=16, pady=12, borderwidth=0,
                            font=self.app.fonts["small"], bg=config.COLOR_PANEL, fg=config.COLOR_TEXT)
        body.pack(fill="both", expand=True)
        body.insert("1.0", license_text)
        body.configure(state="disabled")

        def close(*_):
            panel.destroy()
            self._win.grab_set()
            self._win.focus_set()

        panel.protocol("WM_DELETE_WINDOW", close)
        panel.bind("<Escape>", close)
        panel.grab_set()
        body.focus_set()
        winapi.set_dark_titlebar(winapi.root_hwnd(panel), config.DARK)

    def _back(self):
        self._more.pack_forget()
        self._outer.pack(fill="both", expand=True, padx=round(22*self.app.s), pady=round(16*self.app.s))
        self._win.title("设置")
        self._win.bind("<Escape>", lambda e: self.close())

    def _make_hotkey_row(self, body: tk.Frame, label: str, value: str, which: str) -> tk.Entry:
        px = lambda v: int(round(v * self.app.s))  # noqa: E731
        bg = config.COLOR_PANEL
        row = tk.Frame(body, bg=bg)
        row.pack(fill="x", pady=(px(2), 0))
        tk.Label(
            row, text=label, font=self.app.fonts["item"], bg=bg, fg=config.COLOR_TEXT
        ).pack(side="left")
        entry = tk.Entry(
            row,
            font=self.app.fonts["chip"],
            bg=config.COLOR_LIST,
            fg=config.COLOR_ACCENT,
            readonlybackground=config.COLOR_LIST,
            insertbackground=config.COLOR_ACCENT,
            relief="flat",
            bd=0,
            width=16,
            justify="center",
            highlightthickness=1,
            highlightbackground=config.COLOR_BORDER,
            highlightcolor=config.COLOR_ACCENT,
            takefocus=True,
            cursor="hand2",
        )
        entry.pack(side="right", ipady=px(4))
        entry.insert(0, value)
        entry.configure(state="readonly")
        entry.bind("<Button-1>", lambda _e, e=entry: self._focus_entry(e))
        entry.bind("<KeyPress>", lambda event, key=which: self._capture_key(event, key))
        entry.bind(
            "<FocusIn>",
            lambda _e, e=entry: e.configure(
                highlightbackground=config.COLOR_ACCENT, highlightcolor=config.COLOR_ACCENT
            ),
        )
        entry.bind(
            "<FocusOut>",
            lambda _e, e=entry: e.configure(
                highlightbackground=config.COLOR_BORDER, highlightcolor=config.COLOR_BORDER
            ),
        )
        self._entries[which] = entry
        return entry

    def _focus_entry(self, entry: tk.Entry) -> str:
        entry.focus_set()
        entry.selection_range(0, "end")
        return "break"

    def _set_entry(self, which: str, text: str) -> None:
        entry = self._entries[which]
        entry.configure(state="normal")
        entry.delete(0, "end")
        entry.insert(0, text)
        entry.configure(state="readonly")

    def _capture_key(self, event: tk.Event, which: str) -> str:
        keysym = event.keysym
        if is_modifier_keysym(keysym):
            return "break"
        if keysym == "Escape":
            self._set_error("")
            return "break"
        if winapi.key_is_down(0x5B) or winapi.key_is_down(0x5C):
            self._set_error("暂不支持 Win 键组合，请改用 Ctrl 或 Alt")
            return "break"
        key = key_name_from_keysym(keysym)
        if key is None:
            logger.warning("快捷键录制收到不支持的按键")
            self._set_error("这个按键暂不支持，请换一个组合")
            return "break"
        mods: list[str] = []
        if winapi.key_is_down(0x11):
            mods.append("Ctrl")
        if winapi.key_is_down(0x12):
            mods.append("Alt")
        if winapi.key_is_down(0x10):
            mods.append("Shift")
        try:
            normalized = normalize_hotkey("+".join(mods + [key]))
        except ValueError as exc:
            self._set_error(str(exc))
            return "break"
        if any(normalized == entry.get() for key, entry in self._entries.items() if key != which):
            self._set_error("快捷键不能相同，请换一个。")
            return "break"
        self._set_entry(which, normalized)
        self._set_error("")
        return "break"

    def _make_toggle_row(
        self,
        body: tk.Frame,
        title: str,
        description: str,
        value: bool,
        *,
        action_label: str | None = None,
        action: Callable[[], None] | None = None,
    ) -> ToggleSwitch:
        px = lambda v: int(round(v * self.app.s))  # noqa: E731
        bg = config.COLOR_PANEL
        row = tk.Frame(body, bg=bg)
        row.pack(fill="x", pady=(px(5), 0))
        state_var = tk.StringVar(master=body, value="已开" if value else "已关")
        state_label = tk.Label(
            row,
            textvariable=state_var,
            font=self.app.fonts["small"],
            bg=bg,
            fg=config.COLOR_ACCENT if value else config.COLOR_MUTED,
        )

        def on_change(enabled: bool) -> None:
            state_var.set("已开" if enabled else "已关")
            state_label.configure(fg=config.COLOR_ACCENT if enabled else config.COLOR_MUTED)

        switch = ToggleSwitch(
            row, self.app.images, value, bg=bg, scale=self.app.s, command=on_change
        )
        switch.pack(side="right", padx=(px(8), 0))
        state_label.pack(side="right", padx=(px(4), 0))
        if action_label and action:
            FlatButton(
                row,
                action_label,
                action,
                self.app.fonts["small"],
                bg=bg,
                fg=config.COLOR_ACCENT,
                hover_bg=config.COLOR_CHIP,
                hover_fg=config.COLOR_ACCENT_HOVER,
                padx=px(8),
                pady=px(4),
            ).pack(side="right", padx=(px(2), 0))
        text = tk.Frame(row, bg=bg)
        text.pack(side="left", fill="x", expand=True)
        tk.Label(
            text, text=title, font=self.app.fonts["item"], bg=bg, fg=config.COLOR_TEXT
        ).pack(anchor="w")
        # 说明文字固定换行宽度，避免被右侧控件挤压或裁切；卡片高度会按实际内容自动扩展。
        tk.Label(
            text,
            text=description,
            font=self.app.fonts["small"],
            bg=bg,
            fg=config.COLOR_MUTED,
            justify="left",
            anchor="w",
            wraplength=px(278),
        ).pack(anchor="w")
        return switch

    def _cancel_preview(self):
        if self._preview_after is not None:
            self._win.after_cancel(self._preview_after)
            self._preview_after = None

    def _preview_sound(self) -> None:
        self._cancel_preview()
        if not play_success():
            self._set_error("提示音播放失败，请检查系统音量或音频设备")
        else:
            self._preview_after = self._win.after(900, play_warning)
            if self._error_var.get().startswith("提示音"):
                self._set_error("")

    def _import_old(self):
        from tkinter import filedialog
        from .installation import import_preferences, legacy_data
        folder = filedialog.askdirectory(title="选择原小站速记或 data 文件夹", parent=self._win)
        if not folder:
            return
        old = legacy_data(Path(folder))
        if old is None or old.resolve() == config.DATA_DIR.resolve():
            messagebox.showwarning("导入旧版", "请选择含有旧版设置或账号预设的文件夹。", parent=self._win)
            return
        if not messagebox.askyesno("导入旧版", "将备份当前设置和预设，再用所选目录中的同名文件替换。\n"
                                   "未保存的设置会丢失。确认导入吗？", parent=self._win, default="no"):
            return
        try:
            import_preferences(old, config.HOME)
        except (ValueError, OSError, TypeError):
            messagebox.showwarning("未完成导入", "请检查文件内容与目录权限。原目录未改动。", parent=self._win)
            return
        self.app._preset_store.load()
        ok, warning = self.app.apply_settings(load_settings())
        self.close()
        messagebox.showinfo("导入旧版", warning or ("已导入设置和预设。" if ok else "请重启后查看。"),
                            parent=self.app.root)

    def _check_update(self):
        if self._closed or self._update_busy:
            return
        from . import installation
        if config.SINGLE and (installation.bundle() / "pending.txt").is_file():
            self.update_button.configure(text="重启后更新")
            return
        self._update_task()

    def _update_task(self, item=None):
        from . import updates, installation
        self._update_busy = True
        self.update_button.configure(text="正在下载…" if item else "正在检查…")
        result = queue.Queue()

        def work():
            try:
                if item is None:
                    found = updates.check(self._update_cancel)
                else:
                    updates.stage(item, self._update_cancel)
                    found = None
                result.put((found, ""))
            except updates.UpdateError as exc:
                result.put((None, str(exc)))
            except Exception as exc:
                logger.warning("检查或准备更新失败：%s", type(exc).__name__)
                result.put((None, "请检查网络与磁盘空间后重试。当前版本仍可使用。"))

        def poll():
            self._update_job = None
            if self._closed:
                return
            try:
                found, error = result.get_nowait()
            except queue.Empty:
                self._update_job = self._win.after(100, poll)
                return
            self._update_busy = False
            self.update_button.configure(text="检查更新")
            if error:
                messagebox.showwarning("未完成更新", error, parent=self._win)
            elif item:
                self.update_button.configure(text="重启后更新")
                messagebox.showinfo("更新已就绪", f"下次启动将使用 v{item.number}，设置和账号预设会保留。", parent=self._win)
            elif found is None:
                self.update_button.configure(text="已是最新版")
            elif not config.SINGLE or found.runtime != installation.bundle().name:
                if messagebox.askyesno("发现新版本", f"v{found.number} 需要完整 EXE。是否打开 GitHub 下载页？",
                                       parent=self._win):
                    import webbrowser
                    webbrowser.open(updates.RELEASES + "/latest")
            elif messagebox.askyesno("发现新版本", f"下载 v{found.number}（{found.size/1048576:.1f} MB）？\n"
                                      "沿用当前识别环境，设置和账号预设会保留。下次启动生效。",
                                      parent=self._win):
                self._update_task(found)

        threading.Thread(target=work, daemon=True, name="ShopNoteUpdate").start()
        self._update_job = self._win.after(100, poll)

    def _set_error(self, text: str) -> None:
        self._error_var.set(text)

    def _save(self) -> None:
        if self._closed:
            return
        try:
            capture = normalize_hotkey(self.capture_entry.get())
            review = normalize_hotkey(self.review_entry.get())
            repeat = normalize_hotkey(self.repeat_entry.get())
        except ValueError as exc:
            self._set_error(str(exc))
            return
        if len({capture, review, repeat}) < 3:
            self._set_error("快捷键不能相同，请换一个。")
            return
        new_settings = Settings(
            capture_hotkey=capture,
            review_hotkey=review,
            repeat_hotkey=repeat,
            topmost=bool(self.topmost_switch.get()),
            dedupe=bool(self.dedupe_switch.get()),
            sound=bool(self.sound_switch.get()),
            short_limit=self.short_limit.get(),
            theme="system" if self.system_switch.get() else ("night" if config.DARK else "day"),
        )
        ok, message = self.app.apply_settings(new_settings)
        if not ok:
            self._set_error(message)
            return
        self.close()
        if message:
            messagebox.showwarning("设置已生效", message, parent=self.app.root)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._update_cancel.set()
        if self._update_job is not None:
            self._win.after_cancel(self._update_job)
        self._cancel_preview()
        try:
            self._win.grab_release()
        except tk.TclError:
            pass
        try:
            self._win.destroy()
        except tk.TclError:
            pass
        if self.app._settings_dialog is self:
            self.app._settings_dialog = None
