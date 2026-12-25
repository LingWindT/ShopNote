"""仅管理本机当前店铺日的成功发布记录。打开窗口不会访问小站。"""

import queue
import threading
import tkinter as tk
from tkinter import messagebox

from . import config as c, winapi
from .shop_api import can_unpublish, unpublish
from .widgets import FlatButton


class ListingsDialog:
    page_size = 6

    def __init__(self, app, store, *, shelf):
        self.app = app
        self.store = store
        self.shelf = shelf
        self.source = "售卖架" if shelf else "商店"
        self.page = 0
        self.busy = False
        self.results = queue.SimpleQueue()
        self.px = lambda n: round(n * app.s)
        px = self.px
        store.ensure_today()
        win = self.win = tk.Toplevel(app.root, bg=c.COLOR_BG)
        win.withdraw()
        win.transient(app.root)
        win.title(f"{self.source} · 管理已上架")
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda e: self.close())
        win.resizable(False, False)
        body = tk.Frame(win, bg=c.COLOR_BG)
        body.pack(fill="both", expand=True, padx=px(20), pady=px(16))
        self.heading = tk.Label(body, font=app.fonts["copy"], bg=c.COLOR_BG, fg=c.COLOR_TEXT)
        self.heading.pack(anchor="w")
        tk.Label(body, text="仅显示本机记录 · 北京时间 06:00 刷新 · 非实时状态",
                 font=app.fonts["small"], bg=c.COLOR_BG, fg=c.COLOR_MUTED).pack(anchor="w", pady=px(5))
        self.rows = tk.Frame(body, bg=c.COLOR_BG)
        self.rows.pack(fill="both", expand=True, pady=px(6))
        self.status = tk.Label(body, bg=c.COLOR_BG, font=app.fonts["small"],
                               fg=c.COLOR_MUTED, wraplength=px(400), anchor="w")
        self.status.pack(fill="x", pady=px(5))
        nav = tk.Frame(body, bg=c.COLOR_BG)
        nav.pack(fill="x")
        self.button(nav, "上一页", lambda: self.turn(-1)).pack(side="left")
        self.number = tk.Label(nav, font=app.fonts["small"], bg=c.COLOR_BG, fg=c.COLOR_MUTED)
        self.number.pack(side="left")
        self.button(nav, "下一页", lambda: self.turn(1)).pack(side="left")
        self.button(nav, "返回", self.close).pack(side="right")
        self.render()
        w, h = px(464), px(508)
        x = max(0, app.root.winfo_rootx() + (app.root.winfo_width() - w) // 2)
        y = max(0, app.root.winfo_rooty() + (app.root.winfo_height() - h) // 2)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.deiconify()
        winapi.set_dark_titlebar(winapi.root_hwnd(win), c.DARK)
        win.grab_set()
        win.focus_set()

    def button(self, parent, text, command):
        return FlatButton(parent, text, command, self.app.fonts["chip"], bg=parent["bg"],
                          fg=c.COLOR_MUTED, hover_bg=c.COLOR_CHIP, hover_fg=c.COLOR_ACCENT)

    def turn(self, delta):
        if not self.busy and 0 <= (self.page + delta) * self.page_size < len(self.store.items):
            self.page += delta
            self.render()

    @staticmethod
    def detail(item):
        account = f"星空码尾号 {item['starSuffix']}" if item.get("starSuffix") else "账号未记录"
        return f"{account}  ·  编号 {item['id'][-8:] or '缺失'}"

    def render(self):
        for child in self.rows.winfo_children():
            child.destroy()
        items = self.store.items[::-1]
        pages = max(1, (len(items) + self.page_size - 1) // self.page_size)
        self.page = min(self.page, pages - 1)
        self.heading.configure(text=f"{self.source}  ·  今日发布记录 {len(items)} 条")
        self.number.configure(text=f"{self.page + 1} / {pages}")
        if not items:
            tk.Label(self.rows, text="今日暂无发布记录", bg=c.COLOR_BG,
                     fg=c.COLOR_MUTED, font=self.app.fonts["item"]).pack(expand=True)
        start = self.page * self.page_size
        for item in items[start:start + self.page_size]:
            row = tk.Frame(self.rows, bg=c.COLOR_ROW, padx=self.px(9), pady=self.px(3))
            row.pack(fill="x", pady=(0, self.px(4)))
            if can_unpublish(item):
                self.button(row, "下架", lambda i=item: self.request(i)).pack(side="right")
            else:
                tk.Label(row, text="凭据不全", bg=c.COLOR_ROW, fg=c.COLOR_FAINT,
                         font=self.app.fonts["small"]).pack(side="right")
            tk.Label(row, text=item["itemName"] or "名称缺失", bg=c.COLOR_ROW,
                     fg=c.COLOR_TEXT, font=self.app.fonts["field"]).pack(anchor="w")
            tk.Label(row, text=self.detail(item), bg=c.COLOR_ROW,
                     fg=c.COLOR_MUTED, font=self.app.fonts["footer"]).pack(anchor="w")

    def request(self, item):
        if self.busy or not can_unpublish(item) or not any(i is item for i in self.store.items):
            return
        if self.store.ensure_today():
            self.render()
            return
        action = "删除整条寄售，包含该条全部数量" if self.shelf else "关闭这条商店商品"
        if not messagebox.askyesno(
            f"确认下架 · {self.source}",
            f"「{item['itemName']}」\n{self.detail(item)}\n\n"
            f"将从星光小站{action}。本地撤回无法恢复。\n确认下架吗？",
            default="no", parent=self.win,
        ):
            return
        if self.store.ensure_today():
            self.render()
            return
        self.busy = True
        self.status.configure(text="正在请求下架，请稍候…", fg=c.COLOR_ACCENT)

        def work():
            try:
                result = unpublish(item, shelf=self.shelf)
            except Exception:
                result = False, "结果未知，请先到小站核实"
            self.results.put(result)

        threading.Thread(target=work, name="ShopNoteUnpublish", daemon=True).start()
        self.win.after(60, self.poll, item)

    def poll(self, item):
        try:
            ok, message = self.results.get_nowait()
        except queue.Empty:
            self.win.after(60, self.poll, item)
            return
        self.busy = False
        if ok:
            try:
                self.store.remove_closed(item)
                message = f"已下架「{item['itemName']}」"
            except OSError:
                ok, message = False, "小站已下架，本地保存失败，请勿重复下架"
            self.render()
        self.status.configure(text=message, fg=c.COLOR_MINT if ok else c.COLOR_AMBER)

    def close(self):
        if not self.busy:
            self.app._listings = None
            self.win.destroy()
