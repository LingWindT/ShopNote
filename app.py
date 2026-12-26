# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 LingWindT
"""小站速记 —— 启动入口。"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shopnote import config

LOG_PATH = config.HOME / "shopnote.log"
MUTEX_NAME = "Local\\ShopNoteXingbuGudi.SingleInstance"


LOG_BYTES = 512 * 1024
logger = logging.getLogger("shopnote.app")


class DiagnosticFormatter(logging.Formatter):
    def formatException(self, exc_info):
        # 不包含异常原文、完整路径、调用参数或源代码。
        kind, _, tb = exc_info
        frames = [f"{Path(frame.f_code.co_filename).name}:{line}"
                  for frame, line in traceback.walk_tb(tb)]
        return f"{kind.__name__} {' > '.join(frames[-6:])}"


def _setup_logging() -> None:
    """只接收应用日志。第三方库的诊断输出不进入用户日志。"""
    log = logging.getLogger("shopnote")
    log.setLevel(logging.INFO)
    log.propagate = False
    for old in list(log.handlers):
        log.removeHandler(old)
        old.close()
    try:
        handler = RotatingFileHandler(LOG_PATH, maxBytes=LOG_BYTES, backupCount=1, encoding="utf-8")
        handler.setFormatter(DiagnosticFormatter(
            "%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
        ))
    except OSError:
        handler = logging.NullHandler()
    log.addHandler(handler)


def _log_exception(exc_type, exc_value, exc_tb) -> None:
    logger.error("程序异常", exc_info=(exc_type, exc_value, exc_tb))


def _show_fatal() -> None:
    from shopnote import winapi

    winapi.message_box(
        "小站速记启动失败。\n请检查运行环境，或查看程序目录下的 shopnote.log。",
        "小站速记",
        0x10,
    )


def main() -> int:
    from shopnote import winapi

    winapi.enable_dpi_awareness()
    winapi.set_app_user_model_id(config.APP_USER_MODEL_ID)
    mutex = winapi.acquire_single_instance(MUTEX_NAME)
    if mutex is None:
        from shopnote.settings import load_settings

        review_hotkey = load_settings().review_hotkey
        winapi.message_box(
            f"小站速记已经在运行。\n\n按 {review_hotkey} 可以呼出它的窗口。",
            "小站速记",
            0x40,
        )
        return 0
    try:
        _setup_logging()
        if config.SINGLE:
            from shopnote.installation import migrate
            migrate(config.HOME, Path(os.environ["SHOPNOTE_EXE"]))
        logger.info("启动 v%s · Python %s", config.APP_VERSION, sys.version.split()[0])
        import tkinter as tk

        from shopnote.ui import ShopNoteApp

        root = tk.Tk(className="ShopNote")
        # 启动阶段不要 withdraw：Tk 8.6 会把第一次窗口激活消耗在隐藏窗口上，
        # 导致主窗口看似打开、输入法组合预览却要切出再切回才出现。用透明窗口
        # 避免构建阶段闪屏，再恢复不透明度并正常显示、激活主窗口。
        try:
            root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        root.report_callback_exception = lambda *exc: _log_exception(*exc)
        app = ShopNoteApp(root)
        try:
            root.attributes("-alpha", 1.0)
        except tk.TclError:
            pass
        root.deiconify()
        root.lift()
        try:
            root.update_idletasks()
            hwnd = winapi.root_hwnd(root)
            winapi.set_foreground_window(hwnd)
            logger.info(
                "启动窗口前台化：foreground=%s",
                winapi.get_foreground_window() == hwnd,
            )
        except Exception as exc:  # noqa: BLE001 - 激活失败不阻止启动
            logger.debug("启动窗口前台化失败：%s", type(exc).__name__)
        app.apply_window_icons()
        root.mainloop()
    except Exception:  # noqa: BLE001 - 启动失败时写入日志并弹窗
        _log_exception(*sys.exc_info())
        try:
            _show_fatal()
        except Exception:  # noqa: BLE001
            pass
        return 1
    finally:
        winapi.close_handle(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
