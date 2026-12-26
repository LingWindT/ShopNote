"""共享的 Tk 控件、弹出菜单与圆角图像缓存。"""
from __future__ import annotations

import logging
import tkinter as tk
import tkinter.font as tkfont
from collections import OrderedDict
from typing import Callable

from PIL import Image, ImageDraw, ImageTk

from . import config, winapi
from .publish import PublishFields

logger = logging.getLogger(__name__)


class RoundImageCache:
    """用 PIL 生成抗锯齿的圆角矩形背景图（Canvas 原生圆角多边形的边缘比较毛糙）。"""

    def __init__(self, master: tk.Misc) -> None:
        self.master = master
        self._cache: OrderedDict[tuple, ImageTk.PhotoImage] = OrderedDict()
        self._pixels = 0
        self._max_pixels = 2_000_000

    def get(
        self,
        w: float,
        h: float,
        radius: float,
        fill: str,
        bg: str,
        outline: str = "",
        outline_width: int = 1,
    ) -> ImageTk.PhotoImage:
        w_i, h_i = max(1, int(round(w))), max(1, int(round(h)))
        r_i = max(0, int(round(radius)))
        key = (w_i, h_i, r_i, fill, bg, outline, outline_width)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached
        ss = 4 if max(w_i, h_i) <= 160 else 2
        image = Image.new("RGB", (w_i * ss, h_i * ss), bg)
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle(
            (0, 0, w_i * ss - 1, h_i * ss - 1),
            radius=r_i * ss,
            fill=fill,
            outline=outline or None,
            width=max(1, outline_width * ss) if outline else 0,
        )
        image = image.resize((w_i, h_i), Image.LANCZOS)
        photo = ImageTk.PhotoImage(image, master=self.master)
        # 拖动窗口时尺寸不断变化。控件持有正在显示的图片，只淘汰缓存引用。
        if w_i * h_i > self._max_pixels:
            return photo
        while self._pixels + w_i * h_i > self._max_pixels:
            old, _ = self._cache.popitem(last=False)
            self._pixels -= old[0] * old[1]
        self._cache[key] = photo
        self._pixels += w_i * h_i
        return photo


class RoundedContextMenu(tk.Toplevel):
    """自定义圆角右键菜单。

    Tk 原生 Menu 在 Windows 上只能是直角矩形，也无法做出圆角悬停项；这里用
    无边框 Toplevel + Canvas 圆角图片，并把窗口四角做透明处理。
    """

    _active: RoundedContextMenu | None = None

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        items: list[tuple[str, Callable[[], None]] | None],
        font: tkfont.Font,
        *,
        bg: str | None = None,
        fill: str | None = None,
        border: str | None = None,
        hover_fill: str | None = None,
        text_color: str | None = None,
        hover_text_color: str | None = None,
        radius: int | None = None,
    ) -> None:
        super().__init__(master)
        bg = bg or config.COLOR_BG
        fill = fill or config.COLOR_PANEL
        border = border or config.COLOR_BORDER
        hover_fill = hover_fill or config.COLOR_CHIP
        text_color = text_color or config.COLOR_TEXT
        hover_text_color = hover_text_color or config.COLOR_ACCENT
        self.withdraw()
        self.overrideredirect(True)
        self.configure(bg=bg)
        self._host_root = master.winfo_toplevel()
        self._images = images
        self._items = list(items)
        self._font = font
        self._bg = bg
        self._fill = fill
        self._border = border
        self._hover_fill = hover_fill
        self._text_color = text_color
        self._hover_text_color = hover_text_color
        self._closed = False
        self._on_close: Callable[[bool], None] | None = None
        self._root_bindings: list[tuple[str, str]] = []
        self._focus_after: str | None = None
        self._bind_after: str | None = None
        self._hover_index: int | None = None
        self._text_ids: dict[int, int] = {}
        self._hover_id: int | None = None
        self._panel_photo = None
        self._hover_photo = None

        line_h = max(1, int(font.metrics("linespace")))
        row_h = line_h + 2 * max(3, line_h // 5)
        panel_pad = max(4, line_h // 5)
        sep_h = max(6, line_h // 2)
        item_pad_x = max(12, line_h // 2)
        labels = [item[0] for item in self._items if item is not None]
        text_w = max((font.measure(label) for label in labels), default=0)
        width = max(92, text_w + 2 * item_pad_x + 2 * panel_pad)
        self._radius = radius if radius is not None else max(10, int(round(line_h * 0.75)))
        self._panel_pad = panel_pad
        self._row_height = row_h

        y = panel_pad
        layout: list[tuple[str, Callable[[], None], tuple[int, int, int, int]]] = []
        sep_positions: list[int] = []
        for item in self._items:
            if item is None:
                sep_positions.append(y + sep_h // 2)
                y += sep_h
            else:
                label, callback = item
                layout.append(
                    (label, callback, (panel_pad, y, width - panel_pad, y + row_h))
                )
                y += row_h
        self._layout = layout
        self._width = width
        self._height = y + panel_pad

        self.canvas = tk.Canvas(
            self,
            width=self._width,
            height=self._height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            takefocus=True,
            cursor="arrow",
        )
        self.canvas.pack(fill="both", expand=True)
        try:
            self.attributes("-transparentcolor", bg)
        except tk.TclError:
            pass
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass

        self._panel_photo = images.get(
            self._width, self._height, self._radius, fill, bg, border, 1
        )
        self.canvas.create_image(0, 0, anchor="nw", image=self._panel_photo)
        row_w = self._width - 2 * panel_pad
        self._hover_photo = images.get(
            row_w, row_h, max(6, row_h // 2), hover_fill, fill, "", 1
        )
        self._hover_id = self.canvas.create_image(
            panel_pad, 0, anchor="nw", image=self._hover_photo, state="hidden"
        )
        for sep_y in sep_positions:
            self.canvas.create_line(
                panel_pad + item_pad_x,
                sep_y,
                self._width - panel_pad - item_pad_x,
                sep_y,
                fill=border,
            )
        for index, (label, _callback, (_x0, y0, _x1, y1)) in enumerate(layout):
            self._text_ids[index] = self.canvas.create_text(
                panel_pad + item_pad_x,
                (y0 + y1) // 2,
                anchor="w",
                text=label,
                fill=text_color,
                font=font,
            )

        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Escape>", self._on_escape)
        self.canvas.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Escape>", self._on_escape)
        self.bind("<FocusOut>", self._on_focus_out)

    @property
    def labels(self) -> list[str]:
        return [label for label, _callback, _box in self._layout]

    def invoke(self, label: str) -> bool:
        for item_label, callback, _box in self._layout:
            if item_label == label:
                self.close(refocus=True)
                callback()
                return True
        return False

    def popup(
        self,
        x_root: int,
        y_root: int,
        on_close: Callable[[bool], None],
    ) -> None:
        if self._closed:
            return
        active = RoundedContextMenu._active
        if active is not None and active is not self:
            active.close(refocus=False)
        self._on_close = on_close
        x = max(0, min(int(x_root), max(0, self.winfo_screenwidth() - self._width)))
        y = max(0, min(int(y_root), max(0, self.winfo_screenheight() - self._height)))
        self.geometry(f"{self._width}x{self._height}+{x}+{y}")
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.update_idletasks()
        RoundedContextMenu._active = self
        # 等当前右键事件传播完再挂“点击外面关闭”的绑定，避免菜单被同一次事件立即关闭。
        self._bind_after = self.after_idle(self._bind_outside_presses)
        self.canvas.focus_force()
        self._focus_menu_window()

    def _bind_outside_presses(self) -> None:
        self._bind_after = None
        if self._closed:
            return
        for sequence in ("<Button-1>", "<Button-3>"):
            func_id = self._host_root.bind(sequence, self._on_root_press, add="+")
            if func_id:
                self._root_bindings.append((sequence, func_id))

    @classmethod
    def close_active(cls, *, refocus: bool = False) -> None:
        active = cls._active
        if active is not None:
            active.close(refocus=refocus)

    def close(self, *, refocus: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if RoundedContextMenu._active is self:
            RoundedContextMenu._active = None
        for sequence, func_id in self._root_bindings:
            try:
                self._host_root.unbind(sequence, func_id)
            except tk.TclError:
                pass
        self._root_bindings.clear()
        if self._bind_after is not None:
            try:
                self.after_cancel(self._bind_after)
            except tk.TclError:
                pass
            self._bind_after = None
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
            self._focus_after = None
        callback = self._on_close
        self._on_close = None
        try:
            self.destroy()
        except tk.TclError:
            pass
        if callback is not None:
            try:
                callback(refocus)
            except tk.TclError:
                pass

    def _focus_menu_window(self) -> None:
        if self._closed:
            return
        try:
            winapi.focus_window(winapi.root_hwnd(self))
        except (AttributeError, tk.TclError):
            pass

    def _item_at(self, y: int | float) -> int | None:
        for index, (_label, _callback, (_x0, y0, _x1, y1)) in enumerate(self._layout):
            if y0 <= y < y1:
                return index
        return None

    def _set_hover(self, index: int | None) -> None:
        if self._closed:
            return
        self._hover_index = index
        if self._hover_id is None:
            return
        if index is None:
            self.canvas.itemconfigure(self._hover_id, state="hidden")
        else:
            _label, _callback, (x0, y0, _x1, _y1) = self._layout[index]
            self.canvas.coords(self._hover_id, x0, y0)
            self.canvas.itemconfigure(self._hover_id, state="normal")
        for text_index, text_id in self._text_ids.items():
            self.canvas.itemconfigure(
                text_id,
                fill=self._hover_text_color if text_index == index else self._text_color,
            )

    def _on_motion(self, event: tk.Event) -> None:
        index = self._item_at(event.y)
        if index != self._hover_index:
            self._set_hover(index)

    def _on_leave(self, _event: tk.Event) -> None:
        self._set_hover(None)

    def _on_click(self, event: tk.Event) -> str:
        index = self._item_at(event.y)
        if index is None:
            return "break"
        label, callback, _box = self._layout[index]
        self.close(refocus=True)
        try:
            callback()
        except Exception:  # noqa: BLE001 - 菜单点击不应让界面异常退出
            logger.exception("右键菜单操作失败：%s", label)
        return "break"

    def _on_escape(self, _event: tk.Event) -> str:
        self.close(refocus=True)
        return "break"

    def _on_root_press(self, event: tk.Event) -> None:
        if self._closed:
            return
        try:
            widget = event.widget
            if isinstance(widget, tk.Misc) and widget.winfo_toplevel() is self:
                return
        except (AttributeError, tk.TclError):
            pass
        self.close(refocus=False)

    def _on_focus_out(self, _event: tk.Event) -> None:
        if self._closed:
            return
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
        try:
            self._focus_after = self.after(20, self._check_focus)
        except tk.TclError:
            self._focus_after = None

    def _check_focus(self) -> None:
        self._focus_after = None
        if self._closed:
            return
        try:
            focused = self.focus_get()
            if focused is not None and focused.winfo_toplevel() is self:
                return
        except (AttributeError, KeyError, tk.TclError):
            pass
        self.close(refocus=False)


class PresetDropdown(tk.Toplevel):
    """上架页预设下拉：顶部保存当前账号，下面只列出已保存的星空码。"""

    _active: PresetDropdown | None = None
    SAVE_LABEL = "＋  保存预设"
    EMPTY_LABEL = "还没有保存的预设"
    MAX_VISIBLE_ROWS = 8

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        presets: list[PublishFields],
        font: tkfont.Font,
        px: Callable[[float], int],
        *,
        on_save: Callable[[], None],
        on_pick: Callable[[PublishFields], None],
        trigger: tk.Misc | None = None,
        bg: str | None = None,
        fill: str | None = None,
        border: str | None = None,
        hover_fill: str | None = None,
        text_color: str | None = None,
        hover_text_color: str | None = None,
    ) -> None:
        super().__init__(master)
        bg = bg or config.COLOR_BG
        fill = fill or config.COLOR_PANEL
        border = border or config.COLOR_BORDER
        hover_fill = hover_fill or config.COLOR_CHIP
        text_color = text_color or config.COLOR_TEXT
        hover_text_color = hover_text_color or config.COLOR_ACCENT
        self.withdraw()
        self.overrideredirect(True)
        self.configure(bg=bg)
        self._host_root = master.winfo_toplevel()
        self._images = images
        self._presets = list(presets)
        self._font = font
        self._px = px
        self._bg = bg
        self._fill = fill
        self._border = border
        self._hover_fill = hover_fill
        self._text_color = text_color
        self._hover_text_color = hover_text_color
        self._on_save = on_save
        self._on_pick = on_pick
        self._trigger = trigger
        self._closed = False
        self._on_close: Callable[[bool], None] | None = None
        self._root_bindings: list[tuple[str, str]] = []
        self._focus_after: str | None = None
        self._bind_after: str | None = None
        self._hover_index: int | None = None
        self._first = 0
        self._panel_pad = px(6)
        self._item_pad_x = px(10)
        self._row_height = px(30)
        self._visible_rows = (
            min(self.MAX_VISIBLE_ROWS, len(self._presets)) if self._presets else 0
        )
        self._scrollable = len(self._presets) > self.MAX_VISIBLE_ROWS
        list_rows = self._visible_rows if self._visible_rows else 1
        self._list_height = list_rows * self._row_height
        self._row_text_ids: list[int] = []
        self._empty_id: int | None = None
        self._hover_id: int | None = None
        self._thumb_id: int | None = None
        self._panel_photo = None
        self._hover_photo = None
        self._thumb_photo = None

        text_w = max(
            font.measure(self.SAVE_LABEL),
            font.measure(self.EMPTY_LABEL),
            max((font.measure(preset.star_code) for preset in self._presets), default=0),
            px(146),
        )
        self._width = (
            text_w
            + 2 * self._item_pad_x
            + 2 * self._panel_pad
            + (px(8) if self._scrollable else 0)
        )
        self._radius = px(11)
        self._save_y0 = self._panel_pad
        self._save_y1 = self._save_y0 + self._row_height
        self._separator_y = self._save_y1
        self._list_top = self._save_y1 + px(1)
        self._height = self._list_top + self._list_height + self._panel_pad

        self.canvas = tk.Canvas(
            self,
            width=self._width,
            height=self._height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            takefocus=True,
            cursor="arrow",
        )
        self.canvas.pack(fill="both", expand=True)
        try:
            self.attributes("-transparentcolor", bg)
        except tk.TclError:
            pass
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass

        self._panel_photo = images.get(
            self._width, self._height, self._radius, fill, bg, border, 1
        )
        self.canvas.create_image(0, 0, anchor="nw", image=self._panel_photo)
        row_w = self._width - 2 * self._panel_pad - (px(8) if self._scrollable else 0)
        self._hover_photo = images.get(
            row_w, self._row_height, max(6, self._row_height // 2), hover_fill, fill, "", 1
        )
        self._hover_id = self.canvas.create_image(
            self._panel_pad, 0, anchor="nw", image=self._hover_photo, state="hidden"
        )
        self.canvas.create_line(
            self._panel_pad + self._item_pad_x,
            self._separator_y,
            self._width - self._panel_pad - self._item_pad_x,
            self._separator_y,
            fill=border,
        )
        text_x = self._panel_pad + self._item_pad_x
        self._save_text_id = self.canvas.create_text(
            text_x,
            (self._save_y0 + self._save_y1) // 2,
            anchor="w",
            text=self.SAVE_LABEL,
            fill=hover_text_color,
            font=font,
        )
        for slot in range(self._visible_rows):
            preset = self._presets[slot]
            text_id = self.canvas.create_text(
                text_x,
                self._list_top + slot * self._row_height + self._row_height // 2,
                anchor="w",
                text=preset.star_code,
                fill=text_color,
                font=font,
            )
            self._row_text_ids.append(text_id)
        if not self._presets:
            self._empty_id = self.canvas.create_text(
                text_x,
                self._list_top + self._row_height // 2,
                anchor="w",
                text=self.EMPTY_LABEL,
                fill=config.COLOR_FAINT,
                font=font,
            )
        if self._scrollable:
            track_top = self._list_top + px(2)
            track_height = max(1, self._list_height - 2 * px(2))
            thumb_height = max(
                px(20),
                int(round(track_height * self._visible_rows / len(self._presets))),
            )
            self._thumb_photo = images.get(
                px(4), thumb_height, max(1, px(2)), config.COLOR_BORDER, fill, "", 1
            )
            self._thumb_x = self._width - self._panel_pad - px(6)
            self._thumb_track_top = track_top
            self._thumb_track_height = track_height
            self._thumb_height = thumb_height
            self._thumb_id = self.canvas.create_image(
                self._thumb_x, track_top, anchor="nw", image=self._thumb_photo
            )

        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", self._on_leave)
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.bind("<Button-4>", self._on_wheel_up)
        self.canvas.bind("<Button-5>", self._on_wheel_down)
        self.canvas.bind("<Escape>", self._on_escape)
        self.canvas.bind("<FocusOut>", self._on_focus_out)
        self.bind("<Escape>", self._on_escape)
        self.bind("<FocusOut>", self._on_focus_out)

    @property
    def width(self) -> int:
        return self._width

    @property
    def labels(self) -> list[str]:
        return [self.SAVE_LABEL] + [preset.star_code for preset in self._presets]

    def popup(
        self,
        x_root: int,
        y_root: int,
        on_close: Callable[[bool], None],
    ) -> None:
        if self._closed:
            return
        active = PresetDropdown._active
        if active is not None and active is not self:
            active.close(refocus=False)
        RoundedContextMenu.close_active(refocus=False)
        self._on_close = on_close
        x = max(0, min(int(x_root), max(0, self.winfo_screenwidth() - self._width)))
        y = max(0, min(int(y_root), max(0, self.winfo_screenheight() - self._height)))
        self.geometry(f"{self._width}x{self._height}+{x}+{y}")
        self.deiconify()
        self.lift()
        try:
            self.attributes("-topmost", True)
        except tk.TclError:
            pass
        self.update_idletasks()
        PresetDropdown._active = self
        # 等按钮点击事件传播完再挂“点击外面关闭”，避免同一次点击立即把菜单关掉。
        self._bind_after = self.after_idle(self._bind_outside_presses)
        self.canvas.focus_force()
        self._focus_menu_window()

    def _bind_outside_presses(self) -> None:
        self._bind_after = None
        if self._closed:
            return
        for sequence in ("<Button-1>", "<Button-3>"):
            func_id = self._host_root.bind(sequence, self._on_root_press, add="+")
            if func_id:
                self._root_bindings.append((sequence, func_id))

    @classmethod
    def close_active(cls, *, refocus: bool = False) -> None:
        active = cls._active
        if active is not None:
            active.close(refocus=refocus)

    def close(self, *, refocus: bool = False) -> None:
        if self._closed:
            return
        self._closed = True
        if PresetDropdown._active is self:
            PresetDropdown._active = None
        for sequence, func_id in self._root_bindings:
            try:
                self._host_root.unbind(sequence, func_id)
            except tk.TclError:
                pass
        self._root_bindings.clear()
        if self._bind_after is not None:
            try:
                self.after_cancel(self._bind_after)
            except tk.TclError:
                pass
            self._bind_after = None
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
            self._focus_after = None
        callback = self._on_close
        self._on_close = None
        try:
            self.destroy()
        except tk.TclError:
            pass
        if callback is not None:
            try:
                callback(refocus)
            except tk.TclError:
                pass

    def _focus_menu_window(self) -> None:
        if self._closed:
            return
        try:
            winapi.focus_window(winapi.root_hwnd(self))
        except (AttributeError, tk.TclError):
            pass

    def _preset_index_at(self, y: int | float) -> int | None:
        if not self._presets:
            return None
        if not self._list_top <= y < self._list_top + self._list_height:
            return None
        slot = int((y - self._list_top) // self._row_height)
        index = self._first + slot
        if 0 <= slot < self._visible_rows and index < len(self._presets):
            return index
        return None

    def _update_scrollbar(self) -> None:
        if self._thumb_id is None:
            return
        max_first = max(0, len(self._presets) - self._visible_rows)
        fraction = 0.0 if max_first == 0 else self._first / max_first
        available = max(0, self._thumb_track_height - self._thumb_height)
        y = self._thumb_track_top + int(round(available * fraction))
        self.canvas.coords(self._thumb_id, self._thumb_x, y)

    def _render_rows(self) -> None:
        for slot, text_id in enumerate(self._row_text_ids):
            index = self._first + slot
            if index < len(self._presets):
                self.canvas.itemconfigure(
                    text_id, text=self._presets[index].star_code, state="normal"
                )
            else:
                self.canvas.itemconfigure(text_id, text="", state="hidden")
        self._update_scrollbar()
        self._apply_text_colors()

    def _apply_text_colors(self) -> None:
        for slot, text_id in enumerate(self._row_text_ids):
            index = self._first + slot
            fill = self._hover_text_color if index == self._hover_index else self._text_color
            self.canvas.itemconfigure(text_id, fill=fill)

    def _set_hover(self, index: int | None) -> None:
        if self._closed:
            return
        self._hover_index = index
        if self._hover_id is None:
            return
        if index is None:
            self.canvas.itemconfigure(self._hover_id, state="hidden")
        elif index == -1:
            self.canvas.coords(self._hover_id, self._panel_pad, self._save_y0)
            self.canvas.itemconfigure(self._hover_id, state="normal")
        else:
            slot = index - self._first
            if 0 <= slot < self._visible_rows:
                self.canvas.coords(
                    self._hover_id,
                    self._panel_pad,
                    self._list_top + slot * self._row_height,
                )
                self.canvas.itemconfigure(self._hover_id, state="normal")
            else:
                self.canvas.itemconfigure(self._hover_id, state="hidden")
        self._apply_text_colors()

    def _on_motion(self, event: tk.Event) -> None:
        if self._save_y0 <= event.y < self._save_y1:
            target: int | None = -1
        else:
            target = self._preset_index_at(event.y)
        if target != self._hover_index:
            self._set_hover(target)

    def _on_leave(self, _event: tk.Event) -> None:
        self._set_hover(None)

    def _on_click(self, event: tk.Event) -> str:
        if self._save_y0 <= event.y < self._save_y1:
            self._activate_save()
            return "break"
        index = self._preset_index_at(event.y)
        if index is not None:
            self._activate_preset(index)
        return "break"

    def _activate_save(self) -> None:
        callback = self._on_save
        self.close(refocus=True)
        try:
            callback()
        except Exception:  # noqa: BLE001 - 下拉操作不应让界面异常退出
            logger.exception("保存预设失败")

    def _activate_preset(self, index: int) -> None:
        if not 0 <= index < len(self._presets):
            return
        fields = self._presets[index]
        callback = self._on_pick
        self.close(refocus=True)
        try:
            callback(fields)
        except Exception:  # noqa: BLE001 - 下拉操作不应让界面异常退出
            logger.exception("填入预设失败")

    def _scroll_by(self, delta: int) -> str:
        if not self._scrollable:
            return "break"
        max_first = max(0, len(self._presets) - self._visible_rows)
        new_first = max(0, min(max_first, self._first + delta))
        if new_first != self._first:
            self._first = new_first
            self._set_hover(None)
            self._render_rows()
        return "break"

    def _on_mousewheel(self, event: tk.Event) -> str:
        if self._scrollable:
            delta = getattr(event, "delta", 0)
            return self._scroll_by(-3 if delta > 0 else 3)
        return "break"

    def _on_wheel_up(self, _event: tk.Event) -> str:
        return self._scroll_by(-3)

    def _on_wheel_down(self, _event: tk.Event) -> str:
        return self._scroll_by(3)

    def _on_escape(self, _event: tk.Event) -> str:
        self.close(refocus=True)
        return "break"

    def _on_root_press(self, event: tk.Event) -> None:
        if self._closed:
            return
        try:
            widget = event.widget
            if isinstance(widget, tk.Misc):
                if widget.winfo_toplevel() is self:
                    return
                if self._trigger is not None and widget is self._trigger:
                    return
        except (AttributeError, tk.TclError):
            pass
        self.close(refocus=False)

    def _on_focus_out(self, _event: tk.Event) -> None:
        if self._closed:
            return
        if self._focus_after is not None:
            try:
                self.after_cancel(self._focus_after)
            except tk.TclError:
                pass
        try:
            self._focus_after = self.after(20, self._check_focus)
        except tk.TclError:
            self._focus_after = None

    def _check_focus(self) -> None:
        self._focus_after = None
        if self._closed:
            return
        try:
            focused = self.focus_get()
            if focused is not None and focused.winfo_toplevel() is self:
                return
        except (AttributeError, KeyError, tk.TclError):
            pass
        self.close(refocus=False)


class RoundedCard(tk.Canvas):
    """带圆角背景与可选描边的容器，内容放进 ``body``。"""

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        *,
        fill: str,
        bg: str,
        radius: int,
        padding: int,
        outline: str = "",
        outline_width: int = 1,
        height: int = 1,
    ) -> None:
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, height=height)
        self._images = images
        self._fill = fill
        self._bg = bg
        self._radius = radius
        self._outline = outline
        self._outline_width = outline_width
        self._padding = padding
        self._size = (0, 0)
        self._bg_id = self.create_image(0, 0, anchor="nw")
        self.body = tk.Frame(self, bg=fill)
        self._win_id = self.create_window(padding, padding, anchor="nw", window=self.body)
        self.bind("<Configure>", self._on_configure)

    def recolor(self, color):
        self._bg, self._fill, self._outline = map(color, (self._bg, self._fill, self._outline))
        self._size = (0, 0)
        self._layout(self.winfo_width(), self.winfo_height())

    def _on_configure(self, event: tk.Event) -> None:
        self._layout(event.width, event.height)

    def _layout(self, w, h):
        if w < 2 or h < 2:
            return
        if (w, h) != self._size:
            self._size = (w, h)
            photo = self._images.get(
                w, h, self._radius, self._fill, self._bg, self._outline, self._outline_width
            )
            self._bg_photo = photo
            self.itemconfigure(self._bg_id, image=photo)
        pad = self._padding
        self.coords(self._win_id, pad, pad)
        self.itemconfigure(self._win_id, width=max(1, w - 2 * pad), height=max(1, h - 2 * pad))


class RoundedEntry(tk.Canvas):
    """圆角输入框；提示文字可以放在框内右侧并常驻或输入后隐藏。"""

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        textvariable: tk.StringVar,
        font: tkfont.Font,
        *,
        width: int,
        height: int,
        bg: str,
        fill: str,
        border: str,
        focus_border: str,
        placeholder: str,
        placeholder_font: tkfont.Font,
        placeholder_color: str,
        always_show_placeholder: bool = False,
        radius: int | None = None,
        menu_font: tkfont.Font | None = None,
        trailing_width: int = 0,
    ) -> None:
        super().__init__(
            master,
            width=width,
            height=height,
            bg=bg,
            highlightthickness=0,
            bd=0,
            cursor="xterm",
        )
        self._images = images
        self._var = textvariable
        self._font = font
        self._placeholder = placeholder
        self._placeholder_font = placeholder_font
        self._placeholder_color = placeholder_color
        self._always_show_placeholder = bool(always_show_placeholder)
        self._bg = bg
        self._fill = fill
        self._border = border
        self._focus_border = focus_border
        self._radius = radius if radius is not None else max(2, int(round(height * 0.27)))
        self._trailing_width = trailing_width
        self._field_w = max(2, int(width))
        self._field_h = max(2, int(height))
        self._focused = False
        self._ime_position_after: str | None = None
        self._bg_id = self.create_image(0, 0, anchor="nw")
        self.entry = tk.Entry(
            self,
            textvariable=textvariable,
            font=font,
            bg=fill,
            fg=config.COLOR_TEXT,
            insertbackground=focus_border,
            selectbackground=config.COLOR_CHIP,
            selectforeground=config.COLOR_TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            width=1,
            takefocus=True,
        )
        self._entry_id = self.create_window(0, 0, anchor="nw", window=self.entry)
        self._entry_geometry: tuple[int, int, int, int] | None = None
        self.placeholder_label = tk.Label(
            self,
            text=self._placeholder,
            font=self._placeholder_font,
            bg=fill,
            fg=self._placeholder_color,
            bd=0,
            highlightthickness=0,
            padx=0,
            pady=0,
            anchor="e",
            cursor="xterm",
        )
        self.placeholder_label.bind("<Button-1>", self._on_placeholder_click)
        self._menu_font = menu_font or placeholder_font
        self.context_menu: RoundedContextMenu | None = None
        for widget in (self, self.entry, self.placeholder_label):
            widget.bind("<Button-3>", self._on_context_menu, add="+")
        self._trace_id = textvariable.trace_add("write", self._on_text_changed)
        self._last_placeholder_visible = self.placeholder_visible
        self.bind("<Configure>", self._on_configure)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.entry.bind("<FocusIn>", self._on_focus_in, add="+")
        self.entry.bind("<FocusOut>", self._on_focus_out, add="+")
        self.entry.bind("<KeyRelease>", self._on_entry_caret_changed, add="+")
        self.entry.bind("<ButtonRelease-1>", self._on_entry_caret_changed, add="+")
        self._render()

    @property
    def placeholder_visible(self) -> bool:
        return bool(self._placeholder) and (self._always_show_placeholder or not self._var.get())

    def _on_click(self, _event: tk.Event) -> str:
        self._focus_entry_from_mouse()
        return "break"

    def _on_placeholder_click(self, _event: tk.Event) -> str:
        self._focus_entry_from_mouse()
        return "break"

    def _focus_entry_from_mouse(self) -> None:
        """鼠标点到占位文字或外框时，按 Tk 正常的 focus 路径聚焦 Entry。

        不要走 focus_entry()：它的 focus_force + 提前 SetFocus 会让输入法的
        第一个组合窗口在 Tk 的 FocusIn 事件处理之前出现，豆包就会把窗口画到
        屏幕左上角。直接点 Entry 和 Tab 聚焦都只走 Tk 的 focus 命令，由
        FocusIn 回调再设置系统焦点和组合窗口位置。
        """
        try:
            self.entry.focus_set()
        except (AttributeError, tk.TclError):
            pass

    def _build_context_menu(self) -> RoundedContextMenu:
        return RoundedContextMenu(
            self,
            self._images,
            [
                ("剪切", self.cut_selection),
                ("复制", self.copy_selection),
                ("粘贴", self.paste_clipboard),
                None,
                ("全选", self.select_all_text),
                ("清空", self.clear_text),
            ],
            self._menu_font,
        )

    def _on_context_menu(self, event: tk.Event) -> str:
        self.focus_entry()
        menu = self._build_context_menu()
        self.context_menu = menu
        menu.popup(
            int(event.x_root),
            int(event.y_root),
            on_close=lambda refocus: self._on_context_menu_closed(menu, refocus),
        )
        return "break"

    def _on_context_menu_closed(self, menu: RoundedContextMenu, refocus: bool) -> None:
        if self.context_menu is menu:
            self.context_menu = None
        if refocus:
            self.focus_entry()

    def _selection_range(self) -> tuple[int, int] | None:
        try:
            return int(self.entry.index("sel.first")), int(self.entry.index("sel.last"))
        except tk.TclError:
            return None

    def _clipboard_text(self) -> str | None:
        try:
            return str(self.entry.clipboard_get())
        except tk.TclError:
            return None

    def _write_clipboard(self, text: str) -> bool:
        try:
            self.entry.clipboard_clear()
            self.entry.clipboard_append(text)
        except tk.TclError:
            return False
        return True

    def _insert_text(self, text: str) -> bool:
        if not text:
            return False
        try:
            bounds = self._selection_range()
            if bounds is not None:
                start, end = bounds
                self.entry.delete(start, end)
                position = start
            else:
                position = int(self.entry.index("insert"))
            self.entry.insert(position, text)
            self.entry.icursor(position + len(text))
        except tk.TclError:
            return False
        return True

    def copy_selection(self) -> None:
        bounds = self._selection_range()
        if bounds is None:
            return
        try:
            text = self.entry.get()[bounds[0]:bounds[1]]
        except tk.TclError:
            return
        self._write_clipboard(text)

    def cut_selection(self) -> None:
        bounds = self._selection_range()
        if bounds is None:
            return
        try:
            text = self.entry.get()[bounds[0]:bounds[1]]
        except tk.TclError:
            return
        if not self._write_clipboard(text):
            return
        try:
            self.entry.delete(bounds[0], bounds[1])
        except tk.TclError:
            pass

    def paste_clipboard(self) -> bool:
        text = self._clipboard_text()
        if text is None:
            return False
        return self._insert_text(text)

    def select_all_text(self) -> None:
        try:
            self.entry.selection_range(0, "end")
            self.entry.icursor("end")
        except tk.TclError:
            pass

    def clear_text(self) -> None:
        try:
            self.entry.delete(0, "end")
        except tk.TclError:
            pass

    def focus_entry(self) -> None:
        try:
            # Tk 的 focus_force 只改 Tk 焦点，Windows 的系统焦点常常还停在顶层窗口。
            # 豆包等输入法需要 Entry 自身拿到系统焦点，才能在输入框里显示组合预览。
            # 注意：鼠标点占位文字/外框不走这里；那条路径用 Tk 正常 focus，避免
            # 提前 SetFocus 让输入法的第一个组合窗口出现在屏幕左上角。
            self.entry.focus_force()
        except (AttributeError, tk.TclError):
            return
        try:
            winapi.focus_window(int(self.entry.winfo_id()))
        except (AttributeError, tk.TclError):
            pass
        self._schedule_ime_position()

    def _on_entry_caret_changed(self, _event: tk.Event) -> None:
        self._schedule_ime_position()

    def _schedule_ime_position(self) -> None:
        if self._ime_position_after is not None:
            return
        try:
            self._ime_position_after = self.after_idle(self._position_ime)
        except tk.TclError:
            self._ime_position_after = None

    def _position_ime(self) -> None:
        self._ime_position_after = None
        if not self._focused:
            return
        try:
            if self.entry.focus_get() is not self.entry:
                return
            actual = self._font.actual()
            size = int(actual.get("size", 0) or 0)
            if size < 0:
                pixel_height = abs(size)
            else:
                scaling = float(self.tk.call("tk", "scaling"))
                pixel_height = max(1, int(round(size * scaling)))
            weight_text = str(actual.get("weight", "normal")).lower()
            font_weight = 700 if weight_text == "bold" else 400
            font_italic = str(actual.get("slant", "roman")).lower() == "italic"
            winapi.position_ime_composition(
                int(self.entry.winfo_id()),
                font_family=str(actual.get("family", "")),
                font_height=pixel_height,
                font_weight=font_weight,
                font_italic=font_italic,
            )
        except (AttributeError, OSError, tk.TclError, TypeError, ValueError):
            pass

    def _on_configure(self, event: tk.Event) -> None:
        if event.width < 2 or event.height < 2:
            return
        if (event.width, event.height) != (self._field_w, self._field_h):
            self._field_w, self._field_h = event.width, event.height
            self._render()
            if self._focused:
                self._schedule_ime_position()

    def _on_focus_in(self, _event: tk.Event) -> None:
        self._focused = True
        self._render()
        try:
            winapi.focus_window(int(self.entry.winfo_id()))
        except (AttributeError, tk.TclError):
            pass
        self._schedule_ime_position()

    def _on_focus_out(self, _event: tk.Event) -> None:
        self._focused = False
        self._render()

    def _on_text_changed(self, *_args: object) -> None:
        if self._focused:
            self._schedule_ime_position()
        visible = self.placeholder_visible
        if visible == self._last_placeholder_visible:
            return
        self._last_placeholder_visible = visible
        try:
            self._render()
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is not self:
            return
        if self._ime_position_after is not None:
            try:
                self.after_cancel(self._ime_position_after)
            except tk.TclError:
                pass
            self._ime_position_after = None
        if not self._trace_id:
            return
        try:
            self._var.trace_remove("write", self._trace_id)
        except tk.TclError:
            pass
        self._trace_id = ""

    def recolor(self, color):
        self._bg, self._fill = color(self._bg), color(self._fill)
        self._border, self._focus_border = color(self._border), color(self._focus_border)
        self._placeholder_color = color(self._placeholder_color)
        self._render()

    def _render(self) -> None:
        if self._field_w < 2 or self._field_h < 2:
            return
        outline = self._focus_border if self._focused else self._border
        photo = self._images.get(
            self._field_w, self._field_h, self._radius, self._fill, self._bg, outline, 1
        )
        self._bg_photo = photo
        self.itemconfigure(self._bg_id, image=photo)
        pad_x = max(4, int(round(self._field_h * 0.27)))
        pad_y = max(3, int(round(self._field_h * 0.12)))
        show_placeholder = self.placeholder_visible
        self._last_placeholder_visible = show_placeholder
        gap = max(4, int(round(self._field_h * 0.16)))
        if self._always_show_placeholder:
            label_w = self._placeholder_font.measure(self._placeholder)
            entry_w = max(1, self._field_w - 2 * pad_x - label_w - gap)
        else:
            entry_w = max(1, self._field_w - 2 * pad_x)
        entry_w = max(1, entry_w - self._trailing_width)
        entry_h = max(1, self._field_h - 2 * pad_y)
        geometry = (pad_x, pad_y, entry_w, entry_h)
        if geometry != self._entry_geometry:
            self._entry_geometry = geometry
            self.coords(self._entry_id, pad_x, pad_y)
            self.itemconfigure(self._entry_id, width=entry_w, height=entry_h)
        if show_placeholder:
            if self._trailing_width:
                self.placeholder_label.place(x=pad_x + gap, rely=0.5, anchor="w")
            else:
                self.placeholder_label.place(relx=1.0, x=-pad_x, rely=0.5, anchor="e")
            self.placeholder_label.lift()
        else:
            self.placeholder_label.place_forget()


class PillButton(tk.Canvas):
    """金色主按钮（全圆角）。宽高由外部以像素传入。"""

    def _style(self):
        if self._variant == "primary":
            return config.GOLD, config.GOLD_HOVER, config.GOLD_PRESS, config.COLOR_ACCENT_TEXT
        if self._variant == "toggle_on":
            return config.COLOR_TOGGLE, config.COLOR_TOGGLE_HOVER, config.COLOR_TOGGLE_PRESS, config.COLOR_MINT
        if self._variant == "toggle_off":
            return config.COLOR_PANEL, config.COLOR_CHIP, config.COLOR_BG, config.COLOR_MUTED
        return config.COLOR_CHIP, config.COLOR_ROW_HOVER, config.COLOR_BORDER, config.COLOR_ACCENT

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        images: RoundImageCache,
        font: tkfont.Font,
        *,
        height: int,
        bg: str,
        width: int | None = None,
        variant: str = "primary",
    ) -> None:
        super().__init__(
            master, height=height, width=width or 1, bg=bg, highlightthickness=0, bd=0, cursor="hand2"
        )
        self._command = command
        self._images = images
        self._font = font
        self._variant = variant
        self._bg_color = bg
        self._hover = False
        self._pressed = False
        self._enabled = True
        self._bg_id = self.create_image(0, 0, anchor="nw")
        self._text_id = self.create_text(0, 0, text=text, font=font, fill=config.COLOR_ACCENT_TEXT)
        self.bind("<Configure>", lambda _e: self._render())
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)

    def recolor(self, color):
        self._bg_color = color(self._bg_color)
        self._render()

    def set_toggle(self, label: str, enabled: bool) -> None:
        self._variant = "toggle_on" if enabled else "toggle_off"
        self.set_text(f"✓  {label}" if enabled else label)
        self._render()

    def set_text(self, text: str) -> None:
        self.itemconfigure(self._text_id, text=text)

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if not enabled:
            self._hover = False
            self._pressed = False
        try:
            self.configure(cursor="hand2" if enabled else "arrow")
        except tk.TclError:
            pass
        self._render()

    def _colors(self) -> tuple[str, str]:
        fill, hover, pressed, fg = self._style()
        if not self._enabled:
            return config.COLOR_CHIP, config.COLOR_FAINT
        if self._pressed:
            return pressed, fg
        if self._hover:
            return hover, fg
        return fill, fg

    def _render(self) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        if w < 2 or h < 2:
            return
        fill, fg = self._colors()
        outline = {"toggle_on": config.COLOR_TOGGLE_BORDER, "toggle_off": config.COLOR_TRACK}.get(self._variant, "")
        photo = self._images.get(w, h, h / 2, fill, self._bg_color, outline)
        self._bg_photo = photo
        self.itemconfigure(self._bg_id, image=photo)
        self.coords(self._text_id, w / 2, h / 2)
        self.itemconfigure(self._text_id, fill=fg)

    def _on_enter(self, _e: tk.Event) -> None:
        self._hover = True
        self._render()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hover = False
        self._pressed = False
        self._render()

    def _on_press(self, _e: tk.Event) -> None:
        if self._enabled:
            self._pressed = True
            self._render()

    def _on_release(self, event: tk.Event) -> None:
        was_pressed = self._pressed
        self._pressed = False
        self._render()
        if not was_pressed or not self._enabled:
            return
        w, h = self.winfo_width(), self.winfo_height()
        if 0 <= event.x <= w and 0 <= event.y <= h:
            self._command()


class CaptureButton(PillButton):
    """框选图标与热键共享主按钮的点击区域。"""

    def __init__(self, master, app, px):
        super().__init__(
            master, "框选商品", app.start_capture, app.images, app.fonts["button"],
            width=px(224), height=px(68), bg=config.COLOR_PANEL,
        )
        self._s = app.s
        self._key_font = app.fonts["count"]
        self._key_id = self.create_text(0, 0, text=app.capture_hotkey, font=self._key_font, fill="#624511")
        self._corners = [
            self.create_line(0, 0, 0, 0, width=px(2), fill=config.COLOR_ACCENT_TEXT,
                             capstyle="round") for _ in range(4)
        ]

        self._loading = None
        self._load_text = self.create_text(0, 0, font=app.fonts["count"],
                                           fill=config.COLOR_ACCENT_TEXT, state="hidden")
        self._track, self._bar = [
            self.create_line(0, 0, 1, 0, width=px(4), capstyle="round", fill=color, state="hidden")
            for color in ("#FFF1CA", "#845314")
        ]

    def loading(self, phase=None, percent=0):
        self._loading = percent if phase else None
        for part in (self._text_id, self._key_id, *self._corners):
            self.itemconfigure(part, state="hidden" if phase else "normal")
        for part in (self._track, self._bar, self._load_text):
            self.itemconfigure(part, state="normal" if phase else "hidden")
        self.itemconfigure(self._load_text, text=f"{phase}   {percent}%" if phase else "")
        self.set_enabled(not phase)
        self._render()

    def _colors(self):
        if self._loading is not None:
            return config.GOLD, config.COLOR_ACCENT_TEXT
        return super()._colors()

    def set_hotkey(self, key):
        self.itemconfigure(self._key_id, text=key)
        self._render()

    def _render(self):
        super()._render()
        w, h, s = self.winfo_width(), self.winfo_height(), self._s
        if self._loading is not None:
            left, y = 27*s, h/2 + 13*s
            self.coords(self._load_text, w/2, h/2 - 6*s)
            self.coords(self._track, left, y, w-left, y)
            self.coords(self._bar, left, y, left + max(1, (w-2*left)*self._loading/100), y)
            return
        title = self._font.measure("框选商品")
        key = self._key_font.measure(self.itemcget(self._key_id, "text"))
        stacked = title + key + 80*s > w
        total = title + 31*s + (0 if stacked else key + 14*s)
        left = (w - total) / 2
        cy = h / 2 - (10*s if stacked else 0)
        self.coords(self._text_id, left + 31*s + title/2, cy)
        if stacked:
            self.coords(self._key_id, w/2, h/2 + 12*s)
        else:
            self.coords(self._key_id, w - left - key/2, cy)
        for corner, (dx, dy) in zip(self._corners, ((-1, -1), (1, -1), (1, 1), (-1, 1))):
            x, y = left + (1 + dx)*9*s, cy + dy*8*s
            self.coords(corner, x - dx*5*s, y, x, y, x, y - dy*5*s)


class FlatButton(tk.Label):
    """紧凑的文字按钮（工具栏中的开关/清空）。"""

    def __init__(
        self,
        master: tk.Misc,
        text: str,
        command: Callable[[], None],
        font: tkfont.Font,
        *,
        bg: str,
        fg: str,
        hover_bg: str,
        hover_fg: str | None = None,
        padx: int = 10,
        pady: int = 5,
    ) -> None:
        super().__init__(
            master, text=text, font=font, bg=bg, fg=fg, padx=padx, pady=pady, cursor="hand2"
        )
        self._command = command
        self._normal = (bg, fg)
        self._hover = (hover_bg, hover_fg or fg)
        self.bind("<Button-1>", lambda _e: self._command())
        self.bind("<Enter>", lambda _e: self.configure(bg=self._hover[0], fg=self._hover[1]))
        self.bind("<Leave>", lambda _e: self.configure(bg=self._normal[0], fg=self._normal[1]))

    def recolor(self, color):
        self._normal = tuple(map(color, self._normal))
        self._hover = tuple(map(color, self._hover))

    def set_style(self, bg: str, fg: str, hover_bg: str, hover_fg: str | None = None) -> None:
        self._normal = (bg, fg)
        self._hover = (hover_bg, hover_fg or fg)
        self.configure(bg=bg, fg=fg)


class ShortNameSlider(tk.Canvas):
    """点击刻度、拖动或按方向键选择短名提醒字数。"""

    def __init__(self, master, app, value, hint):
        self._px = lambda n: round(n * app.s)
        px = self._px
        super().__init__(master, width=px(176), height=px(44), bg=config.COLOR_PANEL,
                         bd=0, highlightthickness=0, takefocus=True, cursor="hand2")
        self._hint = hint
        self._font = app.fonts["small"]
        self._thumb = app.images.get(px(16), px(16), px(8), config.GOLD,
                                     config.COLOR_PANEL, "#FFE3A4")
        self._padding = px(13)
        self._limit = config.SHORT_NAME_MAX
        self._value = None
        self.set(value)
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, self._draw)
        self.bind("<Button-1>", self._pick)
        self.bind("<B1-Motion>", self._pick)
        for key, delta in (("Left", -1), ("Down", -1), ("Right", 1), ("Up", 1)):
            self.bind(f"<{key}>", lambda e, step=delta: self.set(self.get() + step))

    def get(self):
        return self._value

    def set(self, value):
        value = max(1, min(self._limit, value))
        if value != self._value:
            self._value = value
            self._hint.configure(text=f"商品名不超过 {value} 字时提醒")
            self._draw()

    def _step(self):
        return max(1, self.winfo_width() - 2 * self._padding) / (self._limit - 1)

    def _pick(self, event):
        self.focus_set()
        self.set(1 + round((event.x - self._padding) / self._step()))

    def _draw(self, event=None):
        if self.winfo_width() <= 1:
            return
        self.delete("all")
        px = self._px
        left, y = self._padding, px(12)
        step = self._step()
        x = left + (self._value - 1) * step
        self.create_line(left, y, self.winfo_width() - left, y,
                         fill=config.COLOR_TRACK, width=px(4), capstyle="round")
        self.create_line(left, y, x, y, fill=config.GOLD, width=px(4), capstyle="round")
        for n in range(1, self._limit + 1):
            tick = left + (n - 1) * step
            if n != self._value:
                color = config.GOLD if n < self._value else config.COLOR_MUTED
                self.create_oval(tick-px(3), y-px(3), tick+px(3), y+px(3), fill=color, outline="")
            self.create_text(tick, px(33), text=str(n), font=self._font,
                             fill=config.COLOR_ACCENT if n == self._value else config.COLOR_MUTED)
        self.create_image(x, y, image=self._thumb)
        if self.focus_get() is self:
            r = px(11)
            self.create_oval(x-r, y-r, x+r, y+r, outline=config.COLOR_ACCENT)


class ToggleSwitch(tk.Canvas):
    """设置面板里的滑动开关。"""

    def __init__(
        self,
        master: tk.Misc,
        images: RoundImageCache,
        value: bool,
        *,
        bg: str,
        scale: float,
        command: Callable[[bool], None] | None = None,
    ) -> None:
        self._scale = scale
        self._images = images
        self._bg = bg
        self._command = command
        self._box_w = int(round(42 * scale))
        self._box_h = int(round(24 * scale))
        super().__init__(
            master, width=self._box_w, height=self._box_h, bg=bg, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.value = bool(value)
        self._track_id = self.create_image(0, 0, anchor="nw")
        self._knob_id = self.create_image(0, 0, anchor="nw")
        self.bind("<Button-1>", self._toggle)
        self._draw()

    def _draw(self) -> None:
        track_fill = config.GOLD if self.value else config.COLOR_CHIP
        knob_size = max(6, int(round(self._box_h * 0.72)))
        knob_fill = "#FFF7E2" if self.value else config.COLOR_MUTED
        track = self._images.get(self._box_w, self._box_h, self._box_h / 2, track_fill, self._bg)
        knob = self._images.get(knob_size, knob_size, knob_size / 2, knob_fill, track_fill)
        self._track_photo, self._knob_photo = track, knob
        self.itemconfigure(self._track_id, image=track)
        self.itemconfigure(self._knob_id, image=knob)
        pad = (self._box_h - knob_size) / 2
        x = (self._box_w - pad - knob_size) if self.value else pad
        self.coords(self._knob_id, int(round(x)), int(round(pad)))

    def get(self) -> bool:
        return self.value

    def set(self, value: bool) -> None:
        value = bool(value)
        changed = value != self.value
        self.value = value
        self._draw()
        if changed and self._command is not None:
            self._command(self.value)

    def _toggle(self, _event: tk.Event) -> None:
        self.value = not self.value
        self._draw()
        if self._command is not None:
            self._command(self.value)


class SlimScrollbar(tk.Canvas):
    """细长圆角滚动条；内容不需要滚动时自动隐藏。"""

    def __init__(
        self,
        master: tk.Misc,
        command: Callable[..., None],
        images: RoundImageCache,
        *,
        width: int,
        bg: str,
        thumb: str,
        thumb_hover: str,
    ) -> None:
        super().__init__(master, width=width, bg=bg, highlightthickness=0, bd=0)
        self._command = command
        self._images = images
        self._bg = bg
        self._thumb = thumb
        self._thumb_hover = thumb_hover
        self._width = width
        self._first = 0.0
        self._last = 1.0
        self._visible = True
        self._hover = False
        self._drag_offset: float | None = None
        self._thumb_y0 = 0.0
        self._thumb_h = 24.0
        self._thumb_photo: ImageTk.PhotoImage | None = None
        self._thumb_id: int | None = None
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<ButtonPress-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def recolor(self, color):
        self._bg, self._thumb, self._thumb_hover = map(color, (self._bg, self._thumb, self._thumb_hover))
        self._draw()

    def set(self, first, last) -> None:
        self._first, self._last = float(first), float(last)
        needed = (self._last - self._first) < 0.999
        if needed != self._visible:
            self._visible = needed
            if needed:
                self.grid()
            else:
                self.grid_remove()
        if needed:
            self._draw()

    def _draw(self) -> None:
        w, h = self.winfo_width(), self.winfo_height()
        if self._thumb_id is not None:
            self.delete(self._thumb_id)
            self._thumb_id = None
        if w < 2 or h < 2 or self._last - self._first >= 0.999:
            return
        view = max(1e-6, self._last - self._first)
        thumb_h = max(24.0, h * view)
        y0 = (h - thumb_h) * min(1.0, max(0.0, self._first / max(1e-6, 1.0 - view)))
        color = self._thumb_hover if (self._hover or self._drag_offset is not None) else self._thumb
        if not config.DARK:
            color = config.COLOR_MUTED if self._hover or self._drag_offset is not None else config.COLOR_TRACK
        self._thumb_photo = self._images.get(w, thumb_h, w / 2, color, self._bg)
        self._thumb_id = self.create_image(0, y0, anchor="nw", image=self._thumb_photo)
        self._thumb_y0, self._thumb_h = y0, thumb_h

    def _jump(self, y: float) -> None:
        if self._drag_offset is None:
            return
        span = max(1.0, self.winfo_height() - self._thumb_h)
        frac = max(0.0, min(1.0, (y - self._drag_offset) / span))
        self._command("moveto", frac)

    def _on_press(self, event: tk.Event) -> None:
        if self._last - self._first >= 0.999:
            return
        if self._thumb_y0 <= event.y <= self._thumb_y0 + self._thumb_h:
            self._drag_offset = event.y - self._thumb_y0
        else:
            self._drag_offset = self._thumb_h / 2
            self._jump(event.y)
        self._draw()

    def _on_drag(self, event: tk.Event) -> None:
        if self._drag_offset is not None:
            self._jump(event.y)

    def _on_release(self, _e: tk.Event) -> None:
        if self._drag_offset is not None:
            self._drag_offset = None
            self._draw()

    def _on_enter(self, _e: tk.Event) -> None:
        self._hover = True
        self._draw()

    def _on_leave(self, _e: tk.Event) -> None:
        self._hover = False
        self._draw()
