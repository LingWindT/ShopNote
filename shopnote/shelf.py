"""售卖架手填清单。仅在首次切换到本页时构建。"""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox

from . import config as c
from .publish import PublishedStore, ValidationError, validate_fields, validate_shelf
from .shop_api import PublishResult, publish_shelf
from .suggestions import OfferBar
from .widgets import FlatButton, PillButton, RoundedCard, SlimScrollbar


class ShelfPage(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=c.COLOR_BG)
        self.app = app
        self.busy = False
        self.results = queue.SimpleQueue()
        self.rows = []
        self.records = PublishedStore(app._published_store.path.with_name("consignments.json"))
        px = self.px
        header = tk.Frame(self, bg=c.COLOR_BG)
        header.pack(fill="x", pady=(px(9), px(6)))
        tk.Label(header, text="待寄售商品", font=app.fonts["count"], bg=c.COLOR_BG,
                 fg=c.COLOR_TEXT).pack(side="left")
        FlatButton(header, "＋ 添加商品", self.add, app.fonts["chip"], bg=c.COLOR_BG,
                   fg=c.COLOR_ACCENT, hover_bg=c.COLOR_CHIP).pack(side="right")

        tk.Label(self, text="数量 1–99  ·  仅限游戏内计价，价格可留空", bg=c.COLOR_BG,
                 fg=c.COLOR_FAINT, font=app.fonts["footer"]).pack(side="bottom")
        FlatButton(header, "管理已上架  ›", app.open_listings, app.fonts["chip"],
                   bg=c.COLOR_CHIP, fg=c.COLOR_ACCENT, hover_bg=c.COLOR_BORDER,
                   hover_fg=c.COLOR_ACCENT_HOVER, pady=px(3)).pack(side="left", padx=(px(10), 0))
        self.submit = PillButton(self, text="寄售至星光小站", command=self.publish,
                                 images=app.images, font=app.fonts["copy"], height=px(50),
                                 bg=c.COLOR_BG)
        self.submit.pack(side="bottom", fill="x", pady=(0, px(6)))
        self.status = tk.Label(self, text="", bg=c.COLOR_BG, font=app.fonts["small"],
                               anchor="w", wraplength=px(420), justify="left")
        self.status.pack(side="bottom", fill="x", pady=px(4))

        card = RoundedCard(self, app.images, fill=c.COLOR_LIST, bg=c.COLOR_BG,
                           radius=px(13), padding=px(8), outline=c.COLOR_BORDER)
        card.pack(fill="both", expand=True)
        panel = card.body
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(1, weight=1)
        labels = tk.Frame(panel, bg=c.COLOR_LIST)
        labels.grid(row=0, column=0, sticky="ew", pady=(0, px(6)))
        self.columns(labels)
        for i, title in enumerate(("商品名", "数量", "价格（选填）")):
            tk.Label(labels, text=title, fg=c.COLOR_MUTED, font=app.fonts["small"],
                     bg=c.COLOR_LIST).grid(row=0, column=i, sticky="w", padx=px(5))
        self.canvas = tk.Canvas(panel, bg=c.COLOR_LIST, highlightthickness=0,
                                bd=0, height=1, width=1)
        scroll = SlimScrollbar(panel, self.canvas.yview, app.images, width=px(8),
                               bg=c.COLOR_LIST, thumb=c.COLOR_BORDER,
                               thumb_hover=c.COLOR_MUTED)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        scroll.grid(row=1, column=1, sticky="ns")
        self.canvas.configure(yscrollcommand=scroll.set)
        self.inner = tk.Frame(self.canvas, bg=c.COLOR_LIST)
        window = self.canvas.create_window(0, 0, anchor="nw", window=self.inner)
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(window, width=e.width))
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox(window)))
        self.add()

    def px(self, n):
        return round(n * self.app.s)

    def columns(self, frame):
        frame.grid_columnconfigure(0, weight=1)
        for i, width in enumerate((70, 114, 30), 1):
            frame.grid_columnconfigure(i, minsize=self.px(width))

    def message(self, text, kind="info"):
        colors = {"ok": c.COLOR_MINT, "error": c.COLOR_RED, "warn": c.COLOR_AMBER}
        self.status.configure(text=text, fg=colors.get(kind, c.COLOR_MUTED))

    def focus_name(self):
        self.rows[-1][2][0].focus_entry()

    def values(self):
        return [tuple(v.get() for v in values) for _, values, _ in self.rows]

    def restore(self, rows):
        for index, row in enumerate(rows):
            if index:
                self.add()
            for var, value in zip(self.rows[index][1], row):
                var.set(value)
        self.message("已恢复寄售草稿，请核对账号和发布记录", "warn")

    def add(self):
        if self.busy:
            return
        if len(self.rows) >= 200:
            self.message("每次最多寄售 200 种商品", "warn")
            return
        frame = tk.Frame(self.inner, bg=c.COLOR_LIST)
        frame.pack(fill="x", pady=(0, self.px(6)))
        self.columns(frame)
        values = [tk.StringVar(frame, value) for value in ("", "1", "")]
        fields = []
        row = (frame, values, fields)
        self.rows.append(row)
        for i, hint in enumerate(("输入商品名", "数量", "选填")):
            field = self.app._make_publish_entry(
                frame, i, values[i], hint, self.px, width=self.px(50),
                text_font=self.app.fonts["field"], placeholder_font=self.app.fonts["field_tag"],
                placeholder_color=c.COLOR_MUTED,
            )
            values[i].trace_add("write", self.app.schedule_draft)
            fields.append(field)
            field.entry.bind("<Return>", lambda e, col=i: self.advance(row, col))
            field.entry.bind("<FocusIn>", lambda e: self.reveal(frame), add="+")
        # 售卖架只补全当前手填行，不修改数量和价格。
        bar = OfferBar(frame, self.app)

        def suggest(*_):
            names = self.app.catalog.suggest(values[0].get()) if not self.busy else ()
            if names and fields[0].entry.focus_get() is fields[0].entry:
                bar.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(self.px(3), 0))
                bar.show("补全", names, values[0].set)
                frame.update_idletasks()
                self.reveal(frame)
            else:
                bar.grid_remove()

        values[0].trace_add("write", suggest)
        fields[0].entry.bind("<FocusIn>", suggest, add="+")
        fields[0].entry.bind("<FocusOut>", lambda e: bar.grid_remove(), add="+")
        FlatButton(frame, "×", lambda: self.remove(row), self.app.fonts["count"],
                   bg=c.COLOR_LIST, fg=c.COLOR_MUTED, hover_bg=c.COLOR_ROW_SHORT,
                   hover_fg=c.COLOR_RED, padx=0, pady=0).grid(row=0, column=3, sticky="ew")
        if self.winfo_ismapped():
            self.update_idletasks()
            self.canvas.yview_moveto(1)
            self.focus_name()

    def reveal(self, frame):
        total = max(1, self.inner.winfo_height())
        start = self.canvas.canvasy(0)
        end = frame.winfo_y() + frame.winfo_height() - self.canvas.winfo_height()
        if frame.winfo_y() < start:
            self.canvas.yview_moveto(frame.winfo_y() / total)
        elif end > start:
            self.canvas.yview_moveto(end / total)

    def advance(self, row, col):
        if not self.busy:
            index = self.rows.index(row)
            if col < 2:
                row[2][col + 1].focus_entry()
            elif index + 1 < len(self.rows):
                self.rows[index + 1][2][0].focus_entry()
            else:
                self.add()
        return "break"

    def remove(self, row):
        if self.busy:
            return
        self.rows.remove(row)
        self.app.schedule_draft()
        row[0].destroy()
        if not self.rows:
            self.add()

    def set_busy(self, busy):
        self.busy = busy
        self.submit.set_enabled(not busy)
        self.submit.set_text("正在寄售…" if busy else "寄售至星光小站")
        for _, _, fields in self.rows:
            for field in fields:
                field.entry.configure(state="readonly" if busy else "normal")

    def publish(self):
        if self.busy or self.app._closing or self.app._listings is not None or self.app._page != "shelf":
            return
        app = self.app
        try:
            account = validate_fields(app._star_var.get(), app._uid_var.get(), app._nickname_var.get())
            items = validate_shelf(self.values(), account)
        except ValidationError as exc:
            self.message(str(exc), "error")
            return
        summary = "\n".join(f"{i.name} × {i.count}  ·  {i.price or '未标价'}" for i in items[:8])
        if len(items) > 8:
            summary += f"\n另有 {len(items) - 8} 种商品"
        if not messagebox.askyesno(
            "确认寄售", f"星空码 {account.star_code}  ·  {len(items)} 种，共 {sum(i.count for i in items)} 件"
            f"\n\n{summary}\n\n确认发布到星光小站？", parent=app.root,
        ):
            return
        token = app._client_store.get()
        self.submitted_star = account.star_code
        self.expected = len(items)
        self.set_busy(True)
        self.message("正在提交寄售清单…")

        def work():
            try:
                result = publish_shelf(items, account, token)
            except Exception:
                result = PublishResult(False, "寄售结果未知，请先到小站核实")
            self.results.put(result)

        threading.Thread(target=work, daemon=True, name="ShopNoteShelf").start()

    def poll(self):
        try:
            result = self.results.get_nowait()
        except queue.Empty:
            return
        self.set_busy(False)
        if not result.ok:
            self.message(result.message, "error")
            return
        self.records.add(result.items, self.submitted_star)
        try:
            self.records.save()
        except OSError:
            self.message("小站已接收，本地记录保存失败，请先核实，勿重复提交", "warn")
            return
        if result.count != self.expected:
            self.message(f"小站返回 {result.count} / {self.expected} 种，请先核实，勿重复提交", "warn")
            return
        for frame, _, _ in self.rows:
            frame.destroy()
        self.rows.clear()
        self.add()
        self.message(f"✓ 已寄售 {result.count} 种商品", "ok")
        self.app._flush_draft()
