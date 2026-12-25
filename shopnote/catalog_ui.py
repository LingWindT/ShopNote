"""设置中的商品列表。按需加载，只为当前页创建商品控件。"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox
from typing import TYPE_CHECKING

from . import config, winapi
from .catalog import fetch_catalog, key
from .extract import normalize_name
from .widgets import FlatButton, RoundedCard, RoundedEntry, RoundImageCache, SlimScrollbar

if TYPE_CHECKING:
    from .ui import ShopNoteApp


class CatalogRow(RoundedCard):
    """单个商品名及其来源或可用操作。"""

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        app: ShopNoteApp,
        entry: str,
    ) -> None:
        px = lambda value: int(round(value * app.s))  # noqa: E731
        super().__init__(
            master,
            images,
            fill=config.COLOR_ROW,
            bg=config.COLOR_LIST,
            radius=px(7),
            padding=px(3),
            height=px(28),
        )
        self.height = px(28)
        self.name_label = tk.Label(
            self.body,
            text=entry,
            font=app.fonts["small"],
            bg=config.COLOR_ROW,
            fg=config.COLOR_TEXT,
            anchor="w",
        )
        self.name_label.pack(side="left", fill="x", expand=True)
        self.action_label = tk.Label(
            self.body,
            font=app.fonts["small"],
            bg=config.COLOR_ROW,
            fg=config.COLOR_MUTED,
        )
        self.action_label.pack(side="right", padx=(px(8), 0))


class CatalogDialog:
    """词库、待确认和本地补充共用一个分页列表。"""

    def __init__(self, app: ShopNoteApp) -> None:
        self.app = app
        self._closed = False
        self._toast_after: str | None = None
        self._scroll_after: str | None = None
        self.entries: list[str] = []
        self.rows: list[CatalogRow] = []
        s = app.s
        px = lambda value: int(round(value * s))  # noqa: E731
        bg = config.COLOR_BG
        win = tk.Toplevel(app.root)
        self._win = win
        win.withdraw()
        win.title("商品列表")
        self._parent = app._settings_dialog._win if app._settings_dialog else app.root
        self.mode = "全部"
        self.page = 0
        self.page_size = 11
        self._update_after = None
        self._search_after = None
        self._results = queue.SimpleQueue()
        self._cancel_update = threading.Event()
        win.configure(bg=bg)
        win.resizable(False, False)
        try:
            ico = config.ROOT_DIR / "assets" / "icon.ico"
            if ico.exists():
                win.iconbitmap(default=str(ico))
        except tk.TclError:
            pass
        w, h = px(500), px(624)
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        rw, rh = app.root.winfo_width(), app.root.winfo_height()
        win.geometry(f"{w}x{h}+{max(0, rx + (rw - w) // 2)}+{max(0, ry + (rh - h) // 2)}")
        win.transient(self._parent)

        outer = tk.Frame(win, bg=bg)
        outer.pack(fill="both", expand=True, padx=px(22), pady=px(16))
        header = tk.Frame(outer, bg=bg)
        header.pack(fill="x")
        self.px = px
        tk.Label(header, text="商品列表", font=app.fonts["title"], bg=bg, fg=config.COLOR_TEXT).pack(side="left")

        def button(parent, label, command):
            return FlatButton(parent, label, command, app.fonts["chip"], bg=bg,
                              fg=config.COLOR_MUTED, hover_bg=config.COLOR_CHIP,
                              hover_fg=config.COLOR_ACCENT, padx=px(9), pady=px(5))

        self.update_button = button(header, "从小站更新", self.update_site)
        self.update_button.pack(side="right")
        search = tk.Frame(outer, bg=bg)
        search.pack(fill="x", pady=(px(12), px(8)))
        self.query = tk.StringVar(win)
        self.search = RoundedEntry(
            search, app.images, self.query, app.fonts["field"], width=px(270), height=px(36),
            bg=bg, fill=config.COLOR_LIST, border=config.COLOR_BORDER,
            focus_border=config.COLOR_ACCENT, placeholder="搜索商品名称",
            placeholder_font=app.fonts["small"], placeholder_color=config.COLOR_MUTED,
            radius=px(9), menu_font=app.fonts["small"],
        )
        self.search.pack(side="left", fill="x", expand=True)
        self.query.trace_add("write", self._search)
        button(search, "＋ 加入词库", lambda: self.change(self.query.get())).pack(side="right", padx=(px(6),0))
        tabs = tk.Frame(outer, bg=bg)
        tabs.pack(fill="x")
        self.tabs = {}
        for title in ("全部", "待确认", "本地补充"):
            tab = button(tabs, title, lambda mode=title: self.select(mode))
            tab.pack(side="left")
            self.tabs[title] = tab
        self.summary = tk.Label(outer, bg=bg, fg=config.COLOR_MUTED, font=app.fonts["small"])
        self.summary.pack(anchor="w", pady=(px(7), 0))
        navigation = tk.Frame(outer, bg=bg)
        navigation.pack(side="bottom", fill="x")
        button(navigation, "上一页", lambda: self.turn(-1)).pack(side="left")
        self.page_label = tk.Label(navigation, bg=bg, fg=config.COLOR_TEXT, font=app.fonts["small"])
        self.page_label.pack(side="left")
        button(navigation, "下一页", lambda: self.turn(1)).pack(side="left")
        button(navigation, "返回设置" if app._settings_dialog else "关闭", self.close).pack(side="right")
        self._toast_var = tk.StringVar(master=win, value="")
        tk.Label(outer, textvariable=self._toast_var, font=app.fonts["small"],
                 bg=bg, fg=config.COLOR_MINT).pack(side="bottom", anchor="w")

        card = RoundedCard(
            outer,
            app.images,
            fill=config.COLOR_LIST,
            bg=bg,
            radius=px(14),
            padding=px(8),
            outline=config.COLOR_BORDER,
            height=px(304),
        )
        card.pack(fill="both", expand=True, pady=(px(12), px(8)))
        body = card.body
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, bg=config.COLOR_LIST, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = SlimScrollbar(
            body,
            command=self.canvas.yview,
            images=app.images,
            width=px(8),
            bg=config.COLOR_LIST,
            thumb=config.COLOR_CHIP,
            thumb_hover=config.COLOR_ROW_HOVER,
        )
        self.scrollbar.grid(row=0, column=1, sticky="ns", padx=(px(6), 0))
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.inner = tk.Frame(self.canvas, bg=config.COLOR_LIST)
        self._inner_id = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self.inner.bind("<Configure>", lambda _e: self._schedule_scroll_update())

        win.bind("<MouseWheel>", self._on_mousewheel)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())
        self._render_page()
        if self.app.catalog.read_only:
            self._toast("本地补充文件损坏，已保留原文件")
        win.update_idletasks()
        self._update_scrollregion()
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

    def _schedule_scroll_update(self) -> None:
        if self._closed:
            return
        if self._scroll_after is not None:
            try:
                self._win.after_cancel(self._scroll_after)
            except tk.TclError:
                pass
        try:
            self._scroll_after = self._win.after(1, self._run_scroll_update)
        except tk.TclError:
            self._scroll_after = None

    def _run_scroll_update(self) -> None:
        self._scroll_after = None
        if self._closed:
            return
        self._update_scrollregion()

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._inner_id, width=max(1, event.width))
        self._update_scrollregion()

    def _update_scrollregion(self) -> None:
        try:
            bbox = self.canvas.bbox(self._inner_id)
            self.canvas.configure(scrollregion=bbox or (0, 0, 0, 0))
        except tk.TclError:
            pass

    def _on_mousewheel(self, event: tk.Event) -> str | None:
        try:
            if self.inner.winfo_reqheight() <= self.canvas.winfo_height():
                self.turn(-1 if event.delta > 0 else 1)
                return "break"
            steps = int(-event.delta / 120 * 3) or (-1 if event.delta > 0 else 1)
            self.canvas.yview_scroll(steps, "units")
        except tk.TclError:
            pass
        return "break"

    def _search(self, *_):
        if self._search_after:
            self._win.after_cancel(self._search_after)
        self.page = 0
        self._search_after = self._win.after(100, self._render_page)

    def select(self, mode):
        self.mode = mode
        self.page = 0
        self._render_page()

    def turn(self, step):
        page = self.page + step
        if 0 <= page and page * self.page_size < len(self.entries):
            self.page = page
            self._render_page()

    def _render_page(self):
        if self._search_after:
            self._win.after_cancel(self._search_after)
            self._search_after = None
        catalog = self.app.catalog
        for title, tab in self.tabs.items():
            active = title == self.mode
            tab.set_style(config.COLOR_CHIP_ACTIVE if active else config.COLOR_BG,
                          config.COLOR_ACCENT if active else config.COLOR_MUTED,
                          config.COLOR_CHIP, config.COLOR_ACCENT)
        pending = {}
        for name in self.app._current_names():
            if catalog.unknown(name):
                pending.setdefault(key(name), name)
        self.tabs["待确认"].configure(text=f"待确认 {len(pending)}")
        source = {"全部": catalog.names, "待确认": pending, "本地补充": catalog.local}[self.mode]
        hint = {"全部": f"内置 {len(catalog.builtin)} · 小站新增 {len(catalog.site)} · 本地 {len(catalog.local)}",
                "待确认": "来自当前速记清单 · 请核对后加入",
                "本地补充": "仅可移除本地添加的名称"}[self.mode]
        q = key(self.query.get())
        self.entries = [name for k, name in source.items() if not q or q in k]
        self.summary.configure(text=f"{len(self.entries)} 项    {hint}")
        pages = max(1, (len(self.entries) + self.page_size - 1) // self.page_size)
        self.page = min(self.page, pages - 1)
        self.page_label.configure(text=f"{self.page + 1} / {pages}")
        for child in self.inner.winfo_children():
            child.destroy()
        self.rows = []
        if not self.entries:
            tk.Label(self.inner, text="暂无匹配商品" if q else "暂无记录", font=self.app.fonts["count"],
                     fg=config.COLOR_MUTED, bg=config.COLOR_LIST).pack(pady=self.px(72))
        start = self.page * self.page_size
        for entry in self.entries[start:start + self.page_size]:
            row = CatalogRow(self.inner, self.app.images, self.app, entry)
            row.pack(fill="x", pady=(0, self.px(2)))
            self.rows.append(row)
            k = key(entry)
            label = row.action_label
            if self.mode in ("待确认", "本地补充"):
                remove = self.mode == "本地补充"
                label.configure(text="移除" if remove else "＋ 加入", fg=config.COLOR_ACCENT, cursor="hand2")
                label.bind("<Button-1>", lambda e, n=entry, rm=remove: self.change(n, rm))
            else:
                source = "内置" if k in catalog.builtin else ("小站" if k in catalog.site else "本地")
                label.configure(text=source, fg=config.COLOR_MUTED)
        self.canvas.yview_moveto(0)
        self._schedule_scroll_update()

    def change(self, name, remove=False):
        name = normalize_name(name)
        catalog = self.app.catalog
        if not name or len(name) > 40:
            self._toast("请填写 1–40 字的商品名称")
            return
        if not remove and key(name) in catalog.names:
            self._toast("词库中已有该名称")
            return
        verb = "移除" if remove else "加入"
        if not messagebox.askyesno("本地词库", f"确认{verb}「{name}」？", parent=self._win):
            return
        try:
            changed = catalog.remove(name) if remove else catalog.add(name)
        except OSError:
            self._toast("无法写入本地词库，原文件已保留")
            return
        if changed:
            self._refresh_catalog()
            self._toast(f"已{verb}「{name}」")

    def _refresh_catalog(self):
        self.app._refresh_list()
        self.app._refresh_publish_list()
        self.app._update_count()
        self._render_page()

    def update_site(self):
        if self._closed or self._update_after:
            return
        self.update_button.configure(text="正在更新…")
        results, limit, cancel = self._results, self.app.catalog.update_limit, self._cancel_update

        def work():
            results.put(limit.run(fetch_catalog, cancel))

        threading.Thread(target=work, daemon=True, name="ShopNoteCatalog").start()
        self._update_after = self._win.after(100, self._read_result)

    def _read_result(self):
        try:
            names, message = self._results.get_nowait()
        except queue.Empty:
            self._update_after = self._win.after(100, self._read_result)
            return
        self._update_after = None
        self.update_button.configure(text="从小站更新")
        if not names:
            self._toast(message)
            return
        try:
            added = self.app.catalog.update(names)
        except OSError:
            self._toast("无法保存更新，仍使用原有词库")
            return
        self._refresh_catalog()
        self._toast(f"更新完成，新增 {added} 项，10 分钟后可再次更新")

    def _toast(self, text: str) -> None:
        try:
            self._toast_var.set(text)
        except tk.TclError:
            return
        if self._toast_after is not None:
            try:
                self._win.after_cancel(self._toast_after)
            except tk.TclError:
                pass
        self._toast_after = self._win.after(2200, lambda: self._clear_toast())

    def _clear_toast(self) -> None:
        self._toast_after = None
        try:
            self._toast_var.set("")
        except tk.TclError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_update.set()
        for attr in ("_toast_after", "_scroll_after", "_update_after", "_search_after"):
            after_id = getattr(self, attr, None)
            if after_id is not None:
                try:
                    self._win.after_cancel(after_id)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        try:
            self._win.grab_release()
        except tk.TclError:
            pass
        try:
            self._win.destroy()
        except tk.TclError:
            pass
        if self.app._catalog_dialog is self:
            self.app._catalog_dialog = None
        if not self.app._closing and self.app._settings_dialog:
            self._parent.grab_set()
            self._parent.focus_force()
