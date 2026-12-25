"""用户设置的读写（data/settings.json）。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from . import config
from .hotkeys import normalize_hotkey


@dataclass
class Settings:
    capture_hotkey: str = config.DEFAULT_HOTKEY_CAPTURE
    review_hotkey: str = config.DEFAULT_HOTKEY_REVIEW
    topmost: bool = config.DEFAULT_TOPMOST
    dedupe: bool = config.DEFAULT_DEDUPE
    sound: bool = config.DEFAULT_SOUND
    short_limit: int = config.SHORT_NAME_WARN_LENGTH
    repeat_hotkey: str = config.DEFAULT_HOTKEY_REPEAT
    theme: str = "day"


def _settings_path() -> Path:
    return Path(config.SETTINGS_PATH)


def _safe_hotkey(raw, fallback: str) -> str:
    try:
        return normalize_hotkey(str(raw))
    except (TypeError, ValueError):
        return fallback


def _safe_bool(raw, fallback: bool) -> bool:
    return raw if isinstance(raw, bool) else fallback


# 0.2.x 曾经保存的默认快捷键；仅当两个值都仍是旧默认时才迁移，避免覆盖用户自定义的组合。
_LEGACY_DEFAULT_CAPTURE = "Ctrl+Alt+S"
_LEGACY_DEFAULT_REVIEW = "Ctrl+Alt+V"


def load_settings(path: str | Path | None = None) -> Settings:
    """读取设置；文件不存在、损坏或字段不合法时回退到默认值。"""
    target = Path(path) if path is not None else _settings_path()
    defaults = Settings()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return defaults
    if not isinstance(data, dict):
        return defaults
    capture = _safe_hotkey(data.get("capture_hotkey"), defaults.capture_hotkey)
    review = _safe_hotkey(data.get("review_hotkey"), defaults.review_hotkey)
    if capture == review:
        capture, review = defaults.capture_hotkey, defaults.review_hotkey
    if (capture, review) == (_LEGACY_DEFAULT_CAPTURE, _LEGACY_DEFAULT_REVIEW):
        capture, review = defaults.capture_hotkey, defaults.review_hotkey
    repeat = _safe_hotkey(data.get("repeat_hotkey"), defaults.repeat_hotkey)
    # 仅迁移旧版默认组合，用户手动换回旧顺序时尊重其选择。
    if ("hotkey_schema" not in data and capture == "Alt+1" and review == "Alt+2"
            and ("repeat_hotkey" not in data or repeat == "Alt+3")):
        review, repeat = defaults.review_hotkey, defaults.repeat_hotkey
    if repeat in (capture, review):
        repeat = next(f"Alt+{n}" for n in (3, 4, 5) if f"Alt+{n}" not in (capture, review))
    limit = data.get("short_limit")
    if type(limit) is int and limit == 5:  # 旧版的最高档
        limit = config.SHORT_NAME_MAX
    return Settings(
        short_limit=limit if type(limit) is int and 1 <= limit <= config.SHORT_NAME_MAX else defaults.short_limit,
        capture_hotkey=capture,
        review_hotkey=review,
        repeat_hotkey=repeat,
        theme=data.get("theme") if data.get("theme") in ("day", "night", "system") else "day",
        topmost=_safe_bool(data.get("topmost"), defaults.topmost),
        dedupe=_safe_bool(data.get("dedupe"), defaults.dedupe),
        sound=_safe_bool(data.get("sound"), defaults.sound),
    )


def save_settings(settings: Settings, path: str | Path | None = None) -> None:
    """原子写入设置文件；写入失败会抛出 ``OSError``。"""
    target = Path(path) if path is not None else _settings_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps({**asdict(settings), "hotkey_schema": 2}, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
