"""主窗口原位换色。保留输入框、光标、列表位置和后台任务。"""

import math
import tkinter as tk

from PIL import Image, ImageDraw, ImageTk

from . import config, winapi


def is_dark(mode):
    return winapi.system_dark() if mode == "system" else mode == "night"


def repaint(root, dark):
    if config.DARK == dark:
        return
    mapping = config.set_palette(dark)

    def color(value):
        return mapping.get(value, value)

    def visit(widget):
        if isinstance(widget, tk.Toplevel):
            return
        options = ["background"]
        if isinstance(widget, (tk.Label, tk.Entry)):
            options.append("foreground")
        if isinstance(widget, tk.Entry):
            options.extend(("insertbackground", "selectforeground", "selectbackground"))
        changes = {}
        for key in options:
            value = str(widget.cget(key))
            if value in mapping:
                changes[key] = color(value)
        if changes:
            widget.configure(**changes)
        if isinstance(widget, tk.Canvas):
            for item in widget.find_all():
                if widget.type(item) in ("text", "line", "oval", "rectangle"):
                    value = widget.itemcget(item, "fill")
                    if value in mapping:
                        widget.itemconfigure(item, fill=color(value))
        if hasattr(widget, "recolor"):
            widget.recolor(color)
        for child in widget.winfo_children():
            visit(child)

    visit(root)
    winapi.set_dark_titlebar(winapi.root_hwnd(root), dark)


def _theme_icon(size, dark):
    """用高分辨率绘制日月图标，避免不同系统的符号字体差异。"""
    icon = Image.new("RGBA", (120, 120))
    draw = ImageDraw.Draw(icon)
    if dark:
        gold = "#FFD46C"
        draw.ellipse((31, 31, 89, 89), fill=gold)
        for i in range(8):
            angle = i * math.pi / 4
            dx, dy = math.cos(angle), math.sin(angle)
            ray = [(round(60 + r*dx), round(60 + r*dy)) for r in (42, 53)]
            draw.line(ray, fill=gold, width=10)
            for x, y in ray:
                draw.ellipse((x-5, y-5, x+5, y+5), fill=gold)
    else:
        draw.ellipse((7, 8, 112, 113), fill="#397F7A")
        draw.ellipse((40, -12, 130, 78), fill=(0, 0, 0, 0))
        draw.polygon([(82, 9), (88, 29), (107, 35), (88, 41),
                      (82, 61), (76, 41), (57, 35), (76, 29)], fill="#EAA321")
    return icon.resize((size, size), Image.LANCZOS)


def _gear_icon(size, dark):
    icon = Image.new("RGBA", (120, 120))
    draw = ImageDraw.Draw(icon)
    ink = "#B7C6DC" if dark else "#71665F"
    for i in range(8):
        angle = i * math.pi / 4
        draw.polygon([(60 + r*math.cos(angle+d), 60 + r*math.sin(angle+d))
                      for r, d in [(34,-.28), (55,-.15), (55,.15), (34,.28)]], fill=ink)
    draw.ellipse((18, 18, 102, 102), fill=ink)
    draw.ellipse((40, 40, 80, 80), fill=(0, 0, 0, 0))
    return icon.resize((size, size), Image.LANCZOS)


class HeaderButton(tk.Canvas):
    """标题栏图标共用点击范围、键盘操作和焦点反馈。"""

    def __init__(self, master, app, icon, command):
        side = round(36 * app.s)
        super().__init__(master, width=side, height=side, bd=0, highlightthickness=0,
                         bg=config.COLOR_BG, cursor="hand2", takefocus=True)
        self.icons = [ImageTk.PhotoImage(icon(round(23 * app.s), dark), master=self)
                      for dark in (False, True)]
        self.icon_id = self.create_image(side/2, side/2, image=self.icons[config.DARK])
        self._hover = False
        self._highlight()
        for event in ("<Button-1>", "<space>", "<Return>"):
            self.bind(event, lambda e: command())
        for event in ("<Enter>", "<Leave>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, self._highlight)

    def _highlight(self, event=None):
        if event is not None and event.type in (tk.EventType.Enter, tk.EventType.Leave):
            self._hover = event.type == tk.EventType.Enter
        active = self._hover or self.focus_get() is self
        self.configure(bg=config.COLOR_CHIP if active else config.COLOR_BG)

    def recolor(self, color):
        self.itemconfigure(self.icon_id, image=self.icons[config.DARK])
        self._highlight()


class ThemeSwitch(HeaderButton):
    def __init__(self, master, app):
        super().__init__(master, app, _theme_icon, lambda: app.change_theme(not config.DARK))
        self.bind("<Left>", lambda e: app.change_theme(False))
        self.bind("<Right>", lambda e: app.change_theme(True))


class SettingsButton(HeaderButton):
    def __init__(self, master, app):
        super().__init__(master, app, _gear_icon, app.open_settings)
