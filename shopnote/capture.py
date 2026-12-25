"""冻结屏幕 + 压暗遮罩的框选界面。"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable

import mss
from PIL import Image, ImageDraw, ImageTk

from . import config, winapi

PREVIOUS_COLOR = "#DACCA9"
MIN_SELECTION = 6  # 逻辑像素
VK_ESCAPE = 0x1B
VK_RETURN = 0x0D
ESCAPE_POLL_MS = 30


class CaptureOverlay:
    """一次只打开一个框选界面；截图和鼠标事件都在 Tk 主线程。

    截图只保存在内存中，框选结束或取消时释放，不写入磁盘，也不需要手动清理。
    """

    def __init__(
        self,
        root: tk.Misc,
        on_selected: Callable[[Image.Image], None],
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        self.root = root
        self.on_selected = on_selected
        self.on_cancel = on_cancel
        self.padding = config.CAPTURE_PADDING

        self._win: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._full: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None
        self._fonts: list[tkfont.Font] = []
        self._origin = (0, 0)
        self._layout = ()
        self.last_region = None
        self._confirm_box = None
        self._confirm_images = None
        self._confirm_pressed = None
        self._enter_down = False
        self._previous_hwnd = 0
        self._scale = 1.0

        self._drag_start: tuple[int, int] | None = None
        self._selection: tuple[int, int, int, int] | None = None
        self._rect_id: int | None = None
        self._rect_edge_id: int | None = None
        self._handle_ids: list[int] = []
        self._badge_rect_id: int | None = None
        self._badge_text_id: int | None = None
        self._hline_id: int | None = None
        self._vline_id: int | None = None
        self._esc_after: str | None = None
        self._flash_hwnd = self._flash_after = None

    @property
    def is_open(self) -> bool:
        return self._win is not None

    # ------------------------------------------------------------------ open
    def open(self) -> None:
        self.clear_flash()
        if self._win is not None:
            return
        with mss.mss() as sct:
            self._layout = self._monitor_layout(sct.monitors)
            if self.last_region and self.last_region[0] != self._layout:
                self.last_region = None
            monitor = sct.monitors[0]  # 所有显示器的并集；单屏时等于主屏
            shot = sct.grab(monitor)
        # mss 是 BGRA，Pillow 的 BGRX 原始模式刚好丢掉 alpha。
        full = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        self._full = full
        self._origin = (int(monitor["left"]), int(monitor["top"]))
        self._previous_hwnd = winapi.get_foreground_window()
        self._build(full)

    def _build(self, full: Image.Image) -> None:
        win = tk.Toplevel(self.root)
        self._win = win
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        w, h = full.size
        win.geometry(f"{w}x{h}+0+0")

        try:
            self._scale = max(1.0, float(self.root.winfo_fpixels("1i")) / 96.0)
        except tk.TclError:
            self._scale = 1.0
        s = self._scale

        canvas = tk.Canvas(
            win, width=w, height=h, bg="#05080E", highlightthickness=0, bd=0, cursor="crosshair"
        )
        canvas.pack(fill="both", expand=True)
        self._canvas = canvas

        dark = Image.new("RGB", full.size, (7, 11, 19))
        dim = Image.blend(full, dark, 0.56)
        self._photo = ImageTk.PhotoImage(dim)
        canvas.create_image(0, 0, anchor="nw", image=self._photo)

        self._hline_id = canvas.create_line(0, 0, w, 0, fill="#9FB0C8", dash=(4, 6), width=1)
        self._vline_id = canvas.create_line(0, 0, 0, h, fill="#9FB0C8", dash=(4, 6), width=1)

        hint_font = tkfont.Font(family=config.FONT_FAMILY, size=10)
        self._fonts.append(hint_font)
        hint = ("回车或点对勾沿用上次选区   ·   拖动重选   ·   Esc / 右键取消"
                if self.last_region else "拖动框选商品名称或整个商品列表   ·   Esc / 右键取消")
        tw = hint_font.measure(hint)
        th = hint_font.metrics("linespace")
        pad_x, pad_y = 18 * s, 10 * s
        bx1 = max(16 * s, (w - tw) / 2 - pad_x)
        by1 = 30 * s
        bx2 = min(w - 16 * s, (w + tw) / 2 + pad_x)
        by2 = by1 + th + 2 * pad_y
        canvas.create_rectangle(bx1, by1, bx2, by2, fill="#0A1322", outline="#34445F", width=1, tags="hint")
        canvas.create_text(
            (bx1 + bx2) / 2, (by1 + by2) / 2, text=hint, fill="#E6EDF7", font=hint_font, tags="hint"
        )

        self._draw_default()
        win.bind("<Return>", self._accept_default)
        win.bind("<KP_Enter>", self._accept_default)
        win.bind("<Escape>", lambda _e: self.cancel())
        canvas.bind("<ButtonPress-1>", self._on_press)
        canvas.bind("<B1-Motion>", self._on_motion)
        canvas.bind("<ButtonRelease-1>", self._on_release)
        canvas.bind("<Motion>", self._on_hover)
        canvas.bind("<Button-3>", lambda _e: self.cancel())

        win.deiconify()
        win.update_idletasks()

        # 用 Win32 定位整个虚拟桌面，避免 Tk 负坐标（副屏在主屏左侧时）的歧义。
        try:
            hwnd = winapi.root_hwnd(win)
            left, top = self._origin
            winapi.set_window_rect(hwnd, left, top, w, h, topmost=True)
        except Exception:
            pass

        win.lift()
        try:
            winapi.activate_window(winapi.root_hwnd(win))
        except Exception:  # noqa: BLE001 - 拿不到焦点时仍可用全局按键轮询取消
            pass
        win.focus_force()
        try:
            win.grab_set_global()
        except tk.TclError:
            pass
        # overrideredirect 的全屏窗口在部分环境下拿不到键盘焦点，Tk 的 <Escape>
        # 绑定可能收不到。这里每 30ms 查询一次全局按键状态，保证 Esc 始终能取消。
        self._enter_down = winapi.key_is_down(VK_RETURN) if self.last_region else False
        self._poll_escape()

    def _poll_escape(self) -> None:
        if self._esc_after is not None:
            try:
                self.root.after_cancel(self._esc_after)
            except tk.TclError:
                pass
            self._esc_after = None
        if self._win is None:
            return
        try:
            pressed = winapi.key_is_down(VK_ESCAPE)
        except Exception:  # noqa: BLE001 - 查询失败就继续尝试，不影响鼠标框选
            pressed = False
        if pressed:
            self.cancel()
            return
        if self.last_region:
            down = winapi.key_is_down(VK_RETURN)
            if down and not self._enter_down and self._drag_start is None:
                self._accept_default()
                return
            self._enter_down = down
        try:
            self._esc_after = self.root.after(ESCAPE_POLL_MS, self._poll_escape)
        except tk.TclError:
            self._esc_after = None

    # --------------------------------------------------------------- drawing
    def _selection_frame(self, x1, y1, x2, y2, color, tags=()):
        canvas, s = self._canvas, self._scale
        edge = canvas.create_rectangle(x1, y1, x2, y2, outline="#05080E",
                                       width=max(4, int(4*s)), tags=tags)
        border = canvas.create_rectangle(x1, y1, x2, y2, outline=color,
                                         width=max(2, int(2*s)), tags=tags)
        hs = 4.5 * s
        handles = [
            canvas.create_rectangle(x-hs, y-hs, x+hs, y+hs, fill=color, outline="#05080E",
                                    width=max(1, int(s)), tags=tags)
            for x, y in ((x1, y1), (x2, y1), (x1, y2), (x2, y2))
        ]
        return edge, border, handles

    def _confirm_icon(self, size, color):
        # 放大绘制再缩小，避免不同 DPI 下圆形和勾线出现锯齿。
        n = size * 4
        icon = Image.new("RGBA", (n, n))
        draw = ImageDraw.Draw(icon)
        draw.ellipse((1, 1, n-2, n-2), fill=color, outline="#171B22", width=4)
        points = [(round(n*x), round(n*y)) for x, y in ((.28, .51), (.44, .66), (.73, .35))]
        width = round(n * .075)
        draw.line(points, fill="#302919", width=width, joint="curve")
        r = width // 2
        for x, y in points:
            draw.ellipse((x-r, y-r, x+r, y+r), fill="#302919")
        return ImageTk.PhotoImage(icon.resize((size, size), Image.LANCZOS), master=self._canvas)

    def _draw_default(self):
        """预选框只显示用户划出的范围，OCR 的外扩像素在裁剪时添加。"""
        canvas = self._canvas
        if not self.last_region or canvas is None or self._full is None:
            return
        _, (x1, y1, x2, y2) = self.last_region
        s = self._scale
        self._selection_frame(x1, y1, x2, y2, PREVIOUS_COLOR, "previous")
        # 对勾优先放在选区右下方，贴边时移到上方或框内，不跨到另一块屏幕。
        left, top = 0, 0
        right, bottom = self._full.size
        for mx, my, mw, mh in self._layout[1:]:
            x, y = mx - self._origin[0], my - self._origin[1]
            if x < x2 <= x + mw and y < y2 <= y + mh:
                left, top, right, bottom = x, y, x + mw, y + mh
                break
        size, gap = round(36*s), round(8*s)
        x = max(left + gap, min(x2 - size, right - size - gap))
        y = y2 + gap
        if y + size + gap > bottom:
            y = y1 - size - gap if y1 - size - gap >= top + gap else y2 - size - gap
        y = max(top + gap, min(y, bottom - size - gap))
        self._confirm_box = (x, y, x + size, y + size)
        if self._confirm_images is None:
            self._confirm_images = (self._confirm_icon(size, PREVIOUS_COLOR),
                                    self._confirm_icon(size, "#FFD784"))
        canvas.create_image(x, y, anchor="nw", image=self._confirm_images[0],
                            tags=("previous", "confirm"))

    def _over_confirm(self, event):
        if self._confirm_box is None:
            return False
        x, y, right, bottom = self._confirm_box
        return x <= event.x <= right and y <= event.y <= bottom

    def _accept_default(self, _event=None):
        if self.last_region and self._drag_start is None and self._full is not None:
            self.finish(*self.last_region[1])
        return "break"

    def _ensure_selection_items(self, x1: int, y1: int, x2: int, y2: int) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        s = self._scale
        if self._rect_id is None:
            self._rect_edge_id, self._rect_id, self._handle_ids = self._selection_frame(
                x1, y1, x2, y2, config.SELECTION_COLOR
            )
            badge_font = tkfont.Font(family=config.FONT_FAMILY, size=9, weight="bold")
            self._fonts.append(badge_font)
            self._badge_rect_id = canvas.create_rectangle(
                x1, y1, x1, y1, fill="#0A1322", outline="#34445F", width=1
            )
            self._badge_text_id = canvas.create_text(
                x1, y1, text="", fill="#F8FAFC", font=badge_font
            )
        self._update_selection_items(x1, y1, x2, y2)

    def _update_selection_items(self, x1: int, y1: int, x2: int, y2: int) -> None:
        canvas = self._canvas
        if canvas is None or self._rect_id is None:
            return
        s = self._scale
        for item in (self._rect_id, self._rect_edge_id):
            if item is not None:
                canvas.coords(item, x1, y1, x2, y2)
        hs = 4.5 * s
        corners = ((x1, y1), (x2, y1), (x1, y2), (x2, y2))
        for item, (cx, cy) in zip(self._handle_ids, corners):
            canvas.coords(item, cx - hs, cy - hs, cx + hs, cy + hs)

        dims = f"{x2 - x1} × {y2 - y1}"
        if self._badge_rect_id is not None and self._badge_text_id is not None:
            font = self._fonts[-1]
            tw, th = font.measure(dims), font.metrics("linespace")
            bw, bh = tw + 18 * s, th + 10 * s
            w, h = canvas.winfo_width(), canvas.winfo_height()
            bx = x2 + 10 * s
            if bx + bw > w - 6 * s:
                bx = x2 - bw - 10 * s
            bx = max(6 * s, bx)
            by = y2 + 10 * s
            if by + bh > h - 6 * s:
                by = y1 - bh - 10 * s
            by = max(6 * s, by)
            canvas.coords(self._badge_rect_id, bx, by, bx + bw, by + bh)
            canvas.coords(self._badge_text_id, bx + bw / 2, by + bh / 2)
            canvas.itemconfigure(self._badge_text_id, text=dims)

    def _clear_selection_items(self) -> None:
        canvas = self._canvas
        if canvas is None:
            return
        for item in [self._rect_id, self._rect_edge_id, *self._handle_ids,
                     self._badge_rect_id, self._badge_text_id]:
            if item is not None:
                canvas.delete(item)
        self._rect_id = self._rect_edge_id = None
        self._handle_ids = []
        if self._badge_text_id is not None:
            self._fonts.pop()
        self._badge_rect_id = self._badge_text_id = None

    # ---------------------------------------------------------------- events
    def _on_press(self, event: tk.Event) -> None:
        if self._over_confirm(event):
            self._confirm_pressed = (event.x, event.y)
            return
        self._begin_drag(event.x, event.y)

    def _begin_drag(self, x, y):
        if self._canvas is not None:
            self._canvas.delete("previous")
            self._canvas.itemconfigure("hint", state="hidden")
            self._canvas.configure(cursor="crosshair")
            self._confirm_box = None
        self._drag_start = (int(x), int(y))
        self._selection = None
        if self._canvas is not None:
            if self._hline_id is not None:
                self._canvas.itemconfigure(self._hline_id, state="hidden")
            if self._vline_id is not None:
                self._canvas.itemconfigure(self._vline_id, state="hidden")
        self._ensure_selection_items(x, y, x, y)

    def _on_motion(self, event: tk.Event) -> None:
        if self._confirm_pressed and not self._over_confirm(event):
            self._begin_drag(*self._confirm_pressed)
            self._confirm_pressed = None
        if self._drag_start is None or self._canvas is None:
            return
        sx, sy = self._drag_start
        x, y = int(event.x), int(event.y)
        x1, y1 = min(sx, x), min(sy, y)
        x2, y2 = max(sx, x), max(sy, y)
        self._selection = (x1, y1, x2, y2)
        self._update_selection_items(x1, y1, x2, y2)

    def _on_release(self, event: tk.Event) -> None:
        if self._confirm_pressed:
            self._confirm_pressed = None
            if self._over_confirm(event):
                self._accept_default()
            return
        if self._drag_start is None:
            return
        sx, sy = self._drag_start
        x, y = int(event.x), int(event.y)
        x1, y1, x2, y2 = min(sx, x), min(sy, y), max(sx, x), max(sy, y)
        self._drag_start = None
        if x2 - x1 < MIN_SELECTION * self._scale or y2 - y1 < MIN_SELECTION * self._scale:
            # 点一下或拖动太小：停留在框选界面，重新拖。
            self._selection = None
            self._clear_selection_items()
            self._draw_default()
            if self._canvas is not None:
                self._canvas.itemconfigure("hint", state="normal")
                if self._hline_id is not None:
                    self._canvas.itemconfigure(self._hline_id, state="normal")
                if self._vline_id is not None:
                    self._canvas.itemconfigure(self._vline_id, state="normal")
            return
        self.finish(x1, y1, x2, y2)

    def _on_hover(self, event: tk.Event) -> None:
        if self._drag_start is not None or self._canvas is None:
            return
        if self._confirm_box is not None:
            hover = self._over_confirm(event)
            self._canvas.configure(cursor="hand2" if hover else "crosshair")
            self._canvas.itemconfigure("confirm", image=self._confirm_images[int(hover)])
        if self._hline_id is not None:
            self._canvas.coords(self._hline_id, 0, event.y, self._canvas.winfo_width(), event.y)
        if self._vline_id is not None:
            self._canvas.coords(self._vline_id, event.x, 0, event.x, self._canvas.winfo_height())

    # ---------------------------------------------------------------- finish
    def finish(self, x1: int, y1: int, x2: int, y2: int) -> None:
        full = self._full
        if full is None:
            self.cancel()
            return
        self.last_region = (self._layout, (x1, y1, x2, y2))
        crop = full.crop(self._crop_box(full.size))
        previous = self._previous_hwnd
        self._close()
        self._restore_focus(previous)
        self.on_selected(crop)

    def _crop_box(self, size):
        _, (x1, y1, x2, y2) = self.last_region
        pad = round(self.padding * self._scale)
        w, h = size
        return max(0, x1 - pad), max(0, y1 - pad), min(w, x2 + pad), min(h, y2 + pad)

    @staticmethod
    def _monitor_layout(monitors):
        return tuple(tuple(m[k] for k in ("left", "top", "width", "height")) for m in monitors)

    def repeat(self) -> Image.Image | None:
        """只重新截取上次的物理像素区域，不保留上张图。"""
        self.clear_flash()
        if self.last_region is None:
            return None
        layout, region = self.last_region
        with mss.mss() as sct:
            if self._monitor_layout(sct.monitors) != layout:
                self.last_region = None
                return None
            left, top, right, bottom = self._crop_box(layout[0][2:])
            shot = sct.grab({
                "left": self._origin[0] + left, "top": self._origin[1] + top,
                "width": right - left, "height": bottom - top,
            })
        crop = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        # 先完成取图，再沿未加 OCR 留白的原选区外缘闪一下。
        x1, y1, x2, y2 = region
        try:
            self._flash_hwnd = winapi.show_capture_frame(
                self._origin[0] + x1, self._origin[1] + y1, x2-x1, y2-y1,
                max(3, round(3 * self._scale)))
            if self._flash_hwnd:
                self._flash_after = self.root.after(210, self.clear_flash)
        except (OSError, tk.TclError):
            self.clear_flash()
        return crop

    def clear_flash(self):
        if self._flash_after:
            self.root.after_cancel(self._flash_after)
            self._flash_after = None
        if self._flash_hwnd:
            winapi.hide_capture_frame(self._flash_hwnd)
            self._flash_hwnd = None

    def cancel(self) -> None:
        if self._win is None:
            return
        previous = self._previous_hwnd
        self._close()
        self._restore_focus(previous)
        if self.on_cancel is not None:
            self.on_cancel()

    def _close(self) -> None:
        if self._esc_after is not None:
            try:
                self.root.after_cancel(self._esc_after)
            except tk.TclError:
                pass
            self._esc_after = None
        win = self._win
        self._win = None
        self._canvas = None
        self._confirm_box = None
        self._confirm_images = None
        self._confirm_pressed = None
        self._drag_start = None
        self._selection = None
        self._rect_id = self._rect_edge_id = None
        self._handle_ids = []
        self._badge_rect_id = self._badge_text_id = None
        self._hline_id = self._vline_id = None
        self._fonts = []
        self._photo = None
        self._full = None
        if win is not None:
            try:
                win.grab_release()
            except tk.TclError:
                pass
            try:
                win.destroy()
            except tk.TclError:
                pass

    @staticmethod
    def _restore_focus(previous_hwnd: int) -> None:
        if previous_hwnd:
            try:
                winapi.set_foreground_window(previous_hwnd)
            except Exception:
                pass
