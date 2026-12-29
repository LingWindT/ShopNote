"""本地合成成功单音与商品核对提醒双音。"""

from __future__ import annotations

from functools import lru_cache
import io
import logging
import math
import struct
import sys
import threading
import wave

SAMPLE_RATE = 44100
# (频率 Hz, 时长秒)：D5 单音，约 0.20 秒；比之前的 A5→E6 双音更低、更柔和。
CHIME_NOTES = ((587.33, 0.20),)
WARNING_NOTES = ((880.0, 0.13), (440.0, 0.22))
logger = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def build_chime_wav(notes=CHIME_NOTES) -> bytes:
    """按音序生成 WAV，每种音效只合成一次。"""
    frames = bytearray()
    for freq, duration in notes:
        count = int(SAMPLE_RATE * duration)
        for i in range(count):
            t = i / SAMPLE_RATE
            progress = i / max(1, count - 1)
            attack = min(1.0, t / 0.010)  # 10ms 柔和起音，避免“叮”的一声太突兀
            decay = math.exp(-progress * 2.6)
            release = 1.0 - progress ** 6  # 尾部平滑淡出，避免咔哒声
            envelope = attack * decay * release
            sample = math.sin(2 * math.pi * freq * t)
            sample += 0.10 * math.sin(2 * math.pi * freq * 2 * t)  # 轻微泛音，保持温暖
            value = max(-1.0, min(1.0, sample * envelope * 0.30))
            frames.extend(struct.pack("<h", int(value * 32767)))
    out = io.BytesIO()
    with wave.open(out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(bytes(frames))
    return out.getvalue()


def _play_blocking(notes) -> None:
    """在后台线程里同步播放内存中的 WAV。

    winsound 不支持 SND_MEMORY 与 SND_ASYNC 同时使用（会抛
    RuntimeError: Cannot play asynchronously from memory），所以把
    阻塞式播放放进守护线程，主线程和界面都不会被卡住。
    """
    try:
        import winsound

        winsound.PlaySound(build_chime_wav(notes), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
    except Exception as exc:  # noqa: BLE001 - 提示音失败不影响主流程
        logger.warning("提示音播放失败：%s", type(exc).__name__)


def play_success() -> bool:
    return _play(CHIME_NOTES)


def play_warning() -> bool:
    return _play(WARNING_NOTES)


def _play(notes) -> bool:
    """启动后台线程播放提示音；不在 Windows 或启动失败时返回 False。"""
    if sys.platform != "win32":
        return False
    try:
        threading.Thread(
            target=_play_blocking,
            args=(notes,),
            name="ShopNoteChime",
            daemon=True,
        ).start()
        return True
    except Exception as exc:  # noqa: BLE001 - 提示音失败不影响主流程
        logger.warning("无法启动提示音：%s", type(exc).__name__)
        return False
