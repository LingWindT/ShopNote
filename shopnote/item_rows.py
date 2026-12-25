"""速记与上架页共用的商品行、推荐和列表同步。"""
from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING

from . import config
from .catalog import key
from .extract import is_short_name, is_sold_out, normalize_name
from .suggestions import OfferBar

if TYPE_CHECKING:
    from .ui import ShopNoteApp


def _confidence_percent(score: object) -> int:
    """把 OCR 置信度换算成界面显示的整数百分比（与行内显示保持一致）。"""
    try:
        value = float(score)
    except (TypeError, ValueError):
        value = 1.0
    return max(0, min(100, int(round(value * 100))))


class ItemRow(tk.Canvas):
    """列表中的一行：序号 + 可直接编辑的名称 + 置信度 + 删除。"""

    def __init__(self, master: tk.Misc, item: dict, index: int, app: "ShopNoteApp") -> None:
        self.app = app
        self.item = item
        self.index = index
        s = app.s
        self._height = int(round(44 * s))
        super().__init__(master, height=self._height, bg=config.COLOR_LIST, highlightthickness=0, bd=0)
        self._box_w = 0
        self._box_h = self._height
        self._hover = False
        self._focused = False
        self._del_hover = False
        pct = _confidence_percent(item.get("score", 1.0))
        self._conf_pct = pct
        if pct < config.CONFIDENCE_YELLOW_MIN:
            self._conf_level = "red"
        elif pct <= config.CONFIDENCE_YELLOW_MAX:
            self._conf_level = "yellow"
        else:
            self._conf_level = "normal"
        self._short = self._sold = False

        self.var = tk.StringVar(self, value=item.get("text", ""))
        self.entry = tk.Entry(
            self,
            textvariable=self.var,
            font=app.fonts["item"],
            bg=self._fill(),
            fg=config.COLOR_TEXT,
            insertbackground=config.COLOR_ACCENT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            selectbackground="#35507B",
            selectforeground="#FFFFFF",
        )
        self.entry.bind("<FocusIn>", self._on_focus_in)
        self.entry.bind("<FocusOut>", self._on_focus_out)
        self.entry.bind("<Return>", self._on_return)
        self.entry.bind("<Enter>", lambda _e: self._set_hover(True))
        self.entry.bind("<Leave>", lambda _e: self._set_hover(False))

        self._bg_id = self.create_image(0, 0, anchor="nw")
        self._index_id = self.create_text(
            0, 0, anchor="w", text=str(index), font=app.fonts["index"], fill=config.COLOR_FAINT
        )
        self._entry_id = self.create_window(0, 0, anchor="w", window=self.entry)
        self._conf_text = f"{self._conf_pct}%"
        self._conf_color = {
            "red": config.COLOR_RED,
            "yellow": config.COLOR_AMBER,
            "normal": config.COLOR_MINT,
        }[self._conf_level]
        self._conf_id = self.create_text(
            0,
            0,
            anchor="e",
            text=self._conf_text,
            font=app.fonts["meta"],
            fill=self._conf_color,
        )
        self._warn_id = self.create_text(
            0,
            0,
            anchor="e",
            text="偏短",
            font=app.fonts["footer"],
            fill=config.COLOR_RED,
            state="normal" if self._short else "hidden",
        )
        self._del_id = self.create_text(
            0, 0, anchor="e", text="×", font=app.fonts["del"], fill=config.COLOR_FAINT
        )
        self.tag_bind(self._del_id, "<Enter>", self._enter_del)
        self.tag_bind(self._del_id, "<Leave>", self._leave_del)
        self.tag_bind(self._del_id, "<Button-1>", self._delete)

        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self._offer = None
        self._offer_id = None
        self._offer_spec = None
        self._unlisted = self.create_text(0, 0, text="词库外", fill=config.COLOR_AMBER,
                                          font=app.fonts["footer"], anchor="e", state="hidden")
        self.var.trace_add("write", self._on_var)
        self._refresh_short_name()

    def update_offer(self, merges):
        text, ident = self.item["text"], self.item["id"]
        catalog = self.app.catalog
        unknown = catalog.unknown(text)
        if unknown and ident in merges:
            pair = merges[ident]
            options = (pair[0],) if pair else ()
            partner = pair[1] if pair else None
        else:
            options = tuple(catalog.suggest(text)) if unknown and len(key(text)) >= 2 else ()
            partner = None
        spec = (text, unknown, options, partner)
        if self._offer_spec == spec:
            return
        self._offer_spec = spec
        self.itemconfigure(self._unlisted, state="normal" if unknown else "hidden")
        if options:
            if self._offer is None:
                self._offer = OfferBar(self, self.app)
                self._offer_id = self.create_window(0, self._height, anchor="nw", window=self._offer)
            self._offer.show("合并下行" if partner else "推荐词", options,
                             lambda name: self.app.accept_name(self.item, text, name, partner))
            self._offer.tint(self._fill())
            self.itemconfigure(self._offer_id, state="normal")
        elif self._offer_id is not None:
            self.itemconfigure(self._offer_id, state="hidden")
        self.configure(height=self._height + (round(30*self.app.s) if options else 0))
        if self._box_w > 1:
            self._layout_content()


    # --------------------------------------------------------------- style
    def _fill(self) -> str:
        active = self._hover or self._focused
        if self._sold:
            return config.COLOR_ROW_HOVER if active else config.COLOR_ROW
        if self._short:
            return config.COLOR_ROW_SHORT_HOVER if active else config.COLOR_ROW_SHORT
        if self._conf_level == "red":
            return config.COLOR_ROW_SHORT_HOVER if active else config.COLOR_ROW_SHORT
        if self._conf_level == "yellow":
            return config.COLOR_ROW_LOW_HOVER if active else config.COLOR_ROW_LOW
        return config.COLOR_ROW_HOVER if active else config.COLOR_ROW

    def recolor(self, color):
        self._conf_color = color(self._conf_color)
        self._apply_bg()

    def _apply_bg(self) -> None:
        if self._box_w < 2:
            return
        s = self.app.s
        fill = self._fill()
        photo = self.app.images.get(
            self._box_w, self._box_h, 10 * s, fill, config.COLOR_LIST
        )
        self._bg_photo = photo
        self.itemconfigure(self._bg_id, image=photo)
        self.entry.configure(bg=fill)
        if self._offer is not None:
            self._offer.tint(fill)

    def _set_hover(self, hover: bool) -> None:
        if hover == self._hover:
            return
        self._hover = hover
        self._apply_bg()

    def _on_focus_in(self, _e: tk.Event) -> None:
        self._focused = True
        self._apply_bg()

    def _on_focus_out(self, _e: tk.Event) -> None:
        self._focused = False
        self._apply_bg()
        self.app.root.after_idle(self._commit)

    # -------------------------------------------------------------- layout
    def _on_configure(self, event: tk.Event) -> None:
        self._box_w, self._box_h = event.width, event.height
        if self._box_w < 2:
            return
        s = self.app.s
        self._apply_bg()
        self._layout_content()

    def _layout_content(self):
        s = self.app.s
        cy = self._height / 2
        if self._offer_id is not None:
            self.coords(self._offer_id, 35*s, self._height + 2*s)
            self.itemconfigure(self._offer_id, width=max(1, self._box_w - 48*s))
        self.coords(self._index_id, 13 * s, cy)
        entry_x = 35 * s
        del_x = self._box_w - 14 * s
        self.coords(self._del_id, del_x, cy)
        conf_right = del_x - 28 * s
        self.coords(self._conf_id, conf_right, cy)
        conf_w = self.app.fonts["meta"].measure(self._conf_text)
        warn_x = conf_right - conf_w - 10 * s
        self.coords(self._warn_id, warn_x, cy)
        badge_width = self.app.fonts["footer"].measure("偏短") + 6 * s if self._short else 0
        self.coords(self._unlisted, warn_x - badge_width, cy)
        unknown = self.itemcget(self._unlisted, "state") == "normal"
        entry_right = warn_x - badge_width - (44 if unknown else 6) * s
        entry_w = max(50 * s, entry_right - entry_x)
        self.coords(self._entry_id, entry_x, cy)
        self.itemconfigure(self._entry_id, width=entry_w, height=max(24 * s, self._height - 10 * s))

    # -------------------------------------------------------------- events
    def _on_click(self, event: tk.Event) -> None:
        if event.y >= self._height or event.x >= self._box_w - 30 * self.app.s:
            return
        self.entry.focus_set()
        self.entry.icursor("end")

    def _enter_del(self, _e: tk.Event) -> None:
        self._del_hover = True
        self.itemconfigure(self._del_id, fill=config.COLOR_RED)
        self.configure(cursor="hand2")

    def _leave_del(self, _e: tk.Event) -> None:
        self._del_hover = False
        self.itemconfigure(self._del_id, fill=config.COLOR_FAINT)
        self.configure(cursor="")

    def _delete(self, _e: tk.Event):
        self.app.root.after_idle(lambda: self.app.delete_item(self.item))
        return "break"

    def _on_var(self, *_args) -> None:
        if not self.winfo_exists():
            return
        self.item["text"] = self.var.get()
        self._refresh_short_name()
        self.app.on_item_text_changed(self.item)

    def _refresh_short_name(self) -> None:
        text = self.var.get()
        sold = is_sold_out(text)
        short = not sold and is_short_name(text, self.app.settings.short_limit)
        if (sold, short) == (self._sold, self._short):
            return
        if sold != self._sold:
            self._sold = sold
            self.entry.configure(font=self.app.fonts["sold" if sold else "item"],
                                 fg=config.COLOR_MUTED if sold else config.COLOR_TEXT)
            self._conf_text = "将跳过" if sold else f"{self._conf_pct}%"
            self.itemconfigure(self._conf_id, text=self._conf_text,
                               fill=config.COLOR_MUTED if sold else self._conf_color)
        self._short = short
        try:
            self.itemconfigure(self._warn_id, state="normal" if short else "hidden")
            self._layout_content()
            self._apply_bg()
        except tk.TclError:
            pass

    def _commit(self) -> None:
        if not self.winfo_exists():
            return
        raw = self.var.get()
        text = normalize_name(raw)
        if not text:
            self.app.root.after_idle(lambda: self.app.delete_item(self.item))
            return
        if text != raw:
            self.var.set(text)
        self.item["text"] = text
        self.app.on_item_text_changed(self.item, committed=True)

    def _on_return(self, _e: tk.Event):
        self._commit()
        self.app.root.focus_set()
        return "break"


def sync_rows(app: ShopNoteApp, parent, rows: list[ItemRow], items: list[dict]) -> None:
    """按对象复用商品行。相同名称也可能代表两件不同商品。"""
    merges = app.catalog.merges(app.items)
    existing = {id(row.item): row for row in rows}
    ordered = []
    for index, item in enumerate(items, 1):
        row = existing.pop(id(item), None)
        if row is not None and (row._conf_pct != _confidence_percent(item.get("score", 1))
                                or row.var.get() != item["text"]):
            row.destroy()
            row = None
        if row is None:
            row = ItemRow(parent, item, index, app)
        elif row.index != index:
            row.index = index
            row.itemconfigure(row._index_id, text=str(index))
        row.update_offer(merges)
        ordered.append(row)
    for obsolete in existing.values():
        obsolete.destroy()

    # 仅调整新增或顺序变化的控件，删除首行时其余控件自动前移。
    packed = iter(parent.pack_slaves())
    moved = set()
    current = next(packed, None)
    for row in ordered:
        if row is current:
            current = next((other for other in packed if other not in moved), None)
            continue
        opts = {"before": current} if current else {}
        row.pack(fill="x", pady=(0, round(4 * app.s)), **opts)
        moved.add(row)
    rows[:] = ordered
