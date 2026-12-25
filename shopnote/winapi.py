"""用到的少量 Win32 API（显式声明 argtypes，避免 64 位句柄被截断）。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes, c_int
from ctypes.wintypes import HWND, HANDLE, DWORD, LPCWSTR, BOOL

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

gdi = ctypes.WinDLL("gdi32", use_last_error=True)
gdi.CreateRectRgn.argtypes = [c_int] * 4
gdi.CreateRectRgn.restype = HANDLE
gdi.CombineRgn.argtypes = [HANDLE, HANDLE, HANDLE, c_int]
gdi.DeleteObject.argtypes = [HANDLE]
user32.CreateWindowExW.argtypes = [
    DWORD, LPCWSTR, LPCWSTR, DWORD, c_int, c_int, c_int, c_int,
    HWND, HANDLE, HANDLE, ctypes.c_void_p,
]
user32.CreateWindowExW.restype = HWND
user32.SetWindowRgn.argtypes = [HWND, HANDLE, BOOL]
user32.SetLayeredWindowAttributes.argtypes = [HWND, DWORD, wintypes.BYTE, DWORD]
user32.DestroyWindow.argtypes = [HWND]

# 热键消息
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
MOD_NOREPEAT = 0x4000

# 窗口
GA_ROOT = 2
HWND_TOPMOST = wintypes.HWND(-1)
SWP_SHOWWINDOW = 0x0040

user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
user32.UnregisterHotKey.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.PeekMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT
]
user32.PeekMessageW.restype = wintypes.BOOL
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetFocus.argtypes = [wintypes.HWND]
user32.SetFocus.restype = wintypes.HWND
user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.c_void_p]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
user32.MessageBoxW.restype = ctypes.c_int
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.GetCurrentThreadId.argtypes = []
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
dwmapi = ctypes.WinDLL("dwmapi")
dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD]
dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
shell32 = ctypes.WinDLL("shell32")
ERROR_ALREADY_EXISTS = 183

# 输入法组合窗口（IME composition window）
imm32 = ctypes.WinDLL("imm32", use_last_error=True)
CFS_POINT = 0x0002


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class _COMPOSITIONFORM(ctypes.Structure):
    _fields_ = [
        ("dwStyle", wintypes.DWORD),
        ("ptCurrentPos", wintypes.POINT),
        ("rcArea", wintypes.RECT),
    ]


class _LOGFONTW(ctypes.Structure):
    _fields_ = [
        ("lfHeight", wintypes.LONG),
        ("lfWidth", wintypes.LONG),
        ("lfEscapement", wintypes.LONG),
        ("lfOrientation", wintypes.LONG),
        ("lfWeight", wintypes.LONG),
        ("lfItalic", wintypes.BYTE),
        ("lfUnderline", wintypes.BYTE),
        ("lfStrikeOut", wintypes.BYTE),
        ("lfCharSet", wintypes.BYTE),
        ("lfOutPrecision", wintypes.BYTE),
        ("lfClipPrecision", wintypes.BYTE),
        ("lfQuality", wintypes.BYTE),
        ("lfPitchAndFamily", wintypes.BYTE),
        ("lfFaceName", wintypes.WCHAR * 32),
    ]


user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(_GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.GetCaretPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCaretPos.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ScreenToClient.restype = wintypes.BOOL
imm32.ImmGetContext.argtypes = [wintypes.HWND]
imm32.ImmGetContext.restype = wintypes.HANDLE
imm32.ImmSetCompositionWindow.argtypes = [wintypes.HANDLE, ctypes.POINTER(_COMPOSITIONFORM)]
imm32.ImmSetCompositionWindow.restype = wintypes.BOOL
imm32.ImmSetCompositionFontW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_LOGFONTW)]
imm32.ImmSetCompositionFontW.restype = wintypes.BOOL
imm32.ImmReleaseContext.argtypes = [wintypes.HWND, wintypes.HANDLE]
imm32.ImmReleaseContext.restype = wintypes.BOOL


def root_hwnd(widget) -> int:
    """拿到 Tk 顶层窗口真正的 HWND。"""
    return int(user32.GetAncestor(int(widget.winfo_id()), GA_ROOT) or 0)


def get_foreground_window() -> int:
    return int(user32.GetForegroundWindow() or 0)


def key_is_down(virtual_key: int) -> bool:
    """录制快捷键时判断某个键当前是否按下（Ctrl/Alt/Shift）。"""
    return bool(user32.GetAsyncKeyState(virtual_key) & 0x8000)


def set_foreground_window(hwnd: int) -> None:
    if hwnd:
        user32.SetForegroundWindow(wintypes.HWND(hwnd))


def focus_window(hwnd: int) -> None:
    """把系统键盘焦点落到指定控件上。

    Tk 默认只把焦点记在顶层窗口，系统焦点并没有进入 Entry；部分第三方输入法
    （如豆包）因此不会触发语言栏。这里显式调用 SetFocus 让真正的输入控件拿到焦点。
    """
    if not hwnd:
        return
    try:
        user32.SetFocus(wintypes.HWND(hwnd))
    except OSError:
        pass


def _current_caret_client_point(hwnd: int) -> tuple[int, int] | None:
    """当前线程输入光标在指定控件客户区内的坐标。"""
    if not hwnd:
        return None
    info = _GUITHREADINFO()
    info.cbSize = ctypes.sizeof(_GUITHREADINFO)
    if not user32.GetGUIThreadInfo(int(kernel32.GetCurrentThreadId()), ctypes.byref(info)):
        return None
    if not info.hwndCaret:
        return None
    point = wintypes.POINT()
    if not user32.GetCaretPos(ctypes.byref(point)):
        return None
    if not user32.ClientToScreen(info.hwndCaret, ctypes.byref(point)):
        return None
    if not user32.ScreenToClient(wintypes.HWND(hwnd), ctypes.byref(point)):
        return None
    return int(point.x), int(point.y)


def position_ime_composition(
    hwnd: int,
    *,
    font_family: str = "",
    font_height: int = 0,
    font_weight: int = 400,
    font_italic: bool = False,
) -> bool:
    """把输入法组合窗口移到光标处，而不是停在屏幕左上角。

    Tk 8.6 只按顶层窗口的 IME 上下文定位组合窗口；把系统焦点显式交给 Entry 后，
    输入法的预编辑窗口会改用 Entry 自己的上下文，于是退回默认的左上角位置。
    这里直接为该控件设置组合窗口坐标，并尽量同步字号，让预编辑贴着输入内容显示。
    """
    if not hwnd:
        return False
    himc = imm32.ImmGetContext(wintypes.HWND(hwnd))
    if not himc:
        return False
    try:
        point = _current_caret_client_point(hwnd)
        if point is None:
            return False
        form = _COMPOSITIONFORM()
        form.dwStyle = CFS_POINT
        form.ptCurrentPos.x = point[0]
        form.ptCurrentPos.y = point[1]
        moved = bool(imm32.ImmSetCompositionWindow(himc, ctypes.byref(form)))
        if font_family and font_height > 0:
            logfont = _LOGFONTW()
            logfont.lfHeight = -abs(int(font_height))
            logfont.lfWeight = 700 if font_weight >= 700 else 400
            logfont.lfItalic = 1 if font_italic else 0
            logfont.lfCharSet = 1  # DEFAULT_CHARSET
            logfont.lfQuality = 5  # CLEARTYPE_QUALITY
            logfont.lfFaceName = font_family[:31]
            try:
                imm32.ImmSetCompositionFontW(himc, ctypes.byref(logfont))
            except (AttributeError, OSError):
                pass
        return moved
    except OSError:
        return False
    finally:
        imm32.ImmReleaseContext(wintypes.HWND(hwnd), himc)


def activate_window(hwnd: int) -> None:
    """尽量把窗口激活到前台；框选遮罩需要键盘焦点才能可靠收到 Esc。"""
    if not hwnd:
        return
    fg = get_foreground_window()
    if fg == hwnd:
        return
    current_tid = int(kernel32.GetCurrentThreadId())
    fg_tid = int(user32.GetWindowThreadProcessId(wintypes.HWND(fg), None)) if fg else 0
    attached = False
    if fg_tid and fg_tid != current_tid:
        attached = bool(user32.AttachThreadInput(current_tid, fg_tid, True))
    try:
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        user32.SetFocus(wintypes.HWND(hwnd))
    finally:
        if attached:
            user32.AttachThreadInput(current_tid, fg_tid, False)


def set_window_rect(hwnd: int, left: int, top: int, width: int, height: int, topmost: bool = False) -> None:
    insert_after = HWND_TOPMOST if topmost else wintypes.HWND(0)
    # SWP_NOSIZE 不适用于这里：多显示器时需要用 Win32 精确铺满虚拟桌面。
    user32.SetWindowPos(wintypes.HWND(hwnd), insert_after, left, top, width, height, SWP_SHOWWINDOW)


def enable_dpi_awareness() -> None:
    """让 Tk 与截图坐标都使用物理像素，避免高缩放屏幕下窗口发虚、框选偏移。"""
    try:
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness.restype = ctypes.c_long
        shcore.SetProcessDpiAwareness(2)
        return
    except (AttributeError, OSError):
        pass
    try:
        user32.SetProcessDPIAware()
    except (AttributeError, OSError):
        pass


def acquire_single_instance(name: str) -> int | None:
    """创建命名互斥量。已有实例时返回 None，否则返回需要一直持有的句柄。"""
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return int(handle or 0) or None
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return int(handle)


def close_handle(handle: int) -> None:
    if handle:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def set_app_user_model_id(app_id: str) -> bool:
    """让 Windows 任务栏把本程序当成独立应用（图标、分组、固定到任务栏都用这个身份）。"""
    try:
        func = shell32.SetCurrentProcessExplicitAppUserModelID
    except AttributeError:
        return False
    func.argtypes = [wintypes.LPCWSTR]
    func.restype = ctypes.c_long
    try:
        return int(func(app_id)) == 0
    except OSError:
        return False


def system_dark() -> bool:
    """Windows 的应用模式独立于任务栏模式。读取失败时使用日间。"""
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


def set_dark_titlebar(hwnd: int, dark: bool = True) -> None:
    """Windows 10 1809+ / 11：调整系统标题栏颜色，和界面配色统一。"""
    if not hwnd:
        return
    flag = ctypes.c_int(int(dark))
    for attribute in (20, 19):
        try:
            if dwmapi.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), attribute, ctypes.byref(flag), ctypes.sizeof(flag)
            ) == 0:
                return
        except OSError:
            return


def message_box(text: str, title: str, flags: int = 0x40) -> None:
    user32.MessageBoxW(None, text, title, flags)


# 重复识别只显示一个空心、鼠标穿透的系统窗口，不激活主窗口。
def show_capture_frame(left, top, width, height, stroke):
    # WS_EX_NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT
    ex_style = 0x08000000 | 0x80000 | 0x80 | 0x20
    style = 0x80000000 | 0x00800000 | 6  # WS_POPUP | WS_BORDER | SS_WHITERECT
    w, h = width + 2 * stroke, height + 2 * stroke
    x, y = left - stroke, top - stroke
    hwnd = user32.CreateWindowExW(ex_style, "STATIC", "", style, x, y, w, h,
                                  None, None, None, None)
    if not hwnd:
        return None
    outer = gdi.CreateRectRgn(0, 0, w, h)
    inner = gdi.CreateRectRgn(stroke, stroke, w - stroke, h - stroke)
    try:
        if (outer and inner and gdi.CombineRgn(outer, outer, inner, 4)  # RGN_DIFF
                and user32.SetWindowRgn(hwnd, outer, False)):
            outer = None  # 成功后系统接管区域。
            if (user32.SetLayeredWindowAttributes(hwnd, 0, 245, 2)
                    and user32.SetWindowPos(hwnd, HWND_TOPMOST, x, y, w, h,
                                            SWP_SHOWWINDOW | 0x0010)):  # SWP_NOACTIVATE
                return hwnd
        user32.DestroyWindow(hwnd)
        return None
    finally:
        for region in (outer, inner):
            if region:
                gdi.DeleteObject(region)


def hide_capture_frame(hwnd):
    user32.DestroyWindow(wintypes.HWND(hwnd))
