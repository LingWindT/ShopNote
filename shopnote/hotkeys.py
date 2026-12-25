"""独立线程里注册全局热键（Win32 RegisterHotKey），支持解析和格式化按键组合。"""

from __future__ import annotations

import ctypes
import queue
import threading
from ctypes import wintypes
from typing import Iterable

from . import winapi

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

MOD_NAMES = (
    (MOD_CONTROL, "Ctrl"),
    (MOD_ALT, "Alt"),
    (MOD_SHIFT, "Shift"),
    (MOD_WIN, "Win"),
)

# 支持的按键：F1–F12、A–Z、0–9 以及少量常用功能键。
_KEY_CODES: dict[str, int] = {f"F{n}": 0x6F + n for n in range(1, 13)}
_KEY_CODES.update({chr(code): code for code in range(0x41, 0x5B)})
_KEY_CODES.update({chr(code): code for code in range(0x30, 0x3A)})
_KEY_CODES.update(
    {
        "Insert": 0x2D,
        "Delete": 0x2E,
        "Home": 0x24,
        "End": 0x23,
        "PageUp": 0x21,
        "PageDown": 0x22,
        "Pause": 0x13,
        "PrintScreen": 0x2C,
        "ScrollLock": 0x91,
        "Tab": 0x09,
        "Space": 0x20,
        "Backspace": 0x08,
        "Enter": 0x0D,
        "Left": 0x25,
        "Up": 0x26,
        "Right": 0x27,
        "Down": 0x28,
    }
)
_KEY_LOOKUP = {name.lower(): name for name in _KEY_CODES}
_VK_TO_NAME = {vk: name for name, vk in _KEY_CODES.items()}

# Tk keysym -> 规范按键名（用于设置界面录制快捷键）。
_KEYSYM_SPECIAL = {
    "Prior": "PageUp",
    "Next": "PageDown",
    "Snapshot": "PrintScreen",
    "Esc": "Escape",
}
_MODIFIER_KEYSYMS = {
    "Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R",
    "Win_L", "Win_R", "Super_L", "Super_R", "Meta_L", "Meta_R",
    "Caps_Lock", "Num_Lock", "Scroll_Lock",
}


def is_function_key(name: str) -> bool:
    return len(name) == 2 and name[0] == "F" and name[1].isdigit()


def canonical_key_name(name: str) -> str | None:
    """把按键名规范成表中的写法；未知按键返回 None."""
    key = name.strip()
    if len(key) == 1 and key.isalpha():
        key = key.upper()
    elif key.lower().startswith("f") and key[1:].isdigit():
        key = "F" + key[1:]
    return _KEY_LOOKUP.get(key.lower())


def is_modifier_keysym(keysym: str) -> bool:
    return keysym in _MODIFIER_KEYSYMS


def key_name_from_keysym(keysym: str) -> str | None:
    """把 Tk 的 event.keysym 转成可注册的按键名。"""
    if keysym in _MODIFIER_KEYSYMS:
        return None
    mapped = _KEYSYM_SPECIAL.get(keysym, keysym)
    if mapped == "Escape":
        return None
    return canonical_key_name(mapped)


def normalize_hotkey(text: str, *, require_modifier_for_plain_keys: bool = True) -> str:
    """校验并规范快捷键文本，例如 ``"ctrl + alt + s"`` -> ``"Ctrl+Alt+S"``。

    单个键不做限制；字母、数字和大多数功能键为了避免影响正常打字，必须搭配
    Ctrl 或 Alt（F1–F12 可以单独使用）。
    """
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("快捷键不能为空")
    parts = [part.strip() for part in raw.split("+")]
    if any(not part for part in parts):
        raise ValueError("快捷键格式不正确")
    modifiers = 0
    key: str | None = None
    for part in parts:
        low = part.lower()
        if low in ("ctrl", "control"):
            modifiers |= MOD_CONTROL
        elif low == "alt":
            modifiers |= MOD_ALT
        elif low == "shift":
            modifiers |= MOD_SHIFT
        elif low in ("win", "windows", "super"):
            raise ValueError("暂不支持 Win 键组合，请改用 Ctrl 或 Alt")
        else:
            if key is not None:
                raise ValueError("快捷键只能包含一个主按键")
            canonical = canonical_key_name(part)
            if canonical is None:
                raise ValueError(f"不支持的按键：{part}")
            key = canonical
    if key is None:
        raise ValueError("快捷键缺少主按键")
    if (
        require_modifier_for_plain_keys
        and not is_function_key(key)
        and not (modifiers & (MOD_CONTROL | MOD_ALT))
    ):
        raise ValueError("字母、数字等按键需要搭配 Ctrl 或 Alt，避免影响正常打字")
    pieces = [name for flag, name in MOD_NAMES if modifiers & flag]
    pieces.append(key)
    return "+".join(pieces)


def parse_hotkey(text: str) -> tuple[int, int]:
    """返回 (虚拟键码, 修饰键掩码)。文本不合法时抛出 ``ValueError``。"""
    normalized = normalize_hotkey(text)
    parts = normalized.split("+")
    *mod_parts, key_name = parts
    modifiers = 0
    for mod in mod_parts:
        modifiers |= {
            "Ctrl": MOD_CONTROL,
            "Alt": MOD_ALT,
            "Shift": MOD_SHIFT,
            "Win": MOD_WIN,
        }[mod]
    return _KEY_CODES[key_name], modifiers


def format_hotkey(vk: int, modifiers: int) -> str:
    pieces = [name for flag, name in MOD_NAMES if modifiers & flag]
    pieces.append(_VK_TO_NAME.get(vk, f"0x{vk:02X}"))
    return "+".join(pieces)


def _failure_reason(code: int) -> str:
    if code == 1409:  # ERROR_HOTKEY_ALREADY_REGISTERED
        return "已被其他程序占用"
    if code == 8:
        return "系统内存不足"
    if code == 5:
        return "权限不足"
    return f"Win32={code}"


class GlobalHotkeys:
    """注册若干全局热键。

    ``bindings`` 每项为 ``(hotkey_id, vk, modifiers)``。事件从 ``events`` 队列读取，
    值为注册时的 ``hotkey_id``。失败信息放在 ``errors``。
    """

    def __init__(self, bindings: Iterable[tuple[int, int, int]]):
        self.bindings = list(bindings)
        self.events: "queue.Queue[int]" = queue.Queue()
        self.errors: list[str] = []
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready = threading.Event()
        self._stop_event = threading.Event()

    def start(self) -> bool:
        if self._thread is not None:
            return True
        self._thread = threading.Thread(target=self._run, name="shopnote-hotkeys", daemon=True)
        self._thread.start()
        if not self._ready.wait(2.5):
            self.errors.append("热键线程启动超时")
            return False
        return not self.errors and self._thread_id is not None

    def _run(self) -> None:
        msg = wintypes.MSG()
        # 先创建本线程的消息队列，再注册热键，保证 WM_HOTKEY 有处可投递。
        winapi.user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        registered: list[int] = []
        try:
            for hotkey_id, vk, modifiers in self.bindings:
                if winapi.user32.RegisterHotKey(
                    None, hotkey_id, MOD_NOREPEAT | modifiers, vk
                ):
                    registered.append(hotkey_id)
                else:
                    code = ctypes.get_last_error()
                    self.errors.append(
                        f"{format_hotkey(vk, modifiers)} 注册失败（{_failure_reason(code)}）"
                    )
            self._thread_id = int(winapi.kernel32.GetCurrentThreadId())
            self._ready.set()
            while not self._stop_event.is_set():
                ret = winapi.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == winapi.WM_HOTKEY:
                    self.events.put(int(msg.wParam))
        finally:
            for hotkey_id in registered:
                winapi.user32.UnregisterHotKey(None, hotkey_id)
            self._thread_id = None
            self._ready.set()

    def stop(self) -> None:
        self._stop_event.set()
        thread_id = self._thread_id
        if thread_id:
            winapi.user32.PostThreadMessageW(thread_id, winapi.WM_QUIT, 0, 0)
        if self._thread is not None:
            self._thread.join(timeout=1.5)
