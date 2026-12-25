"""新增基础模块的离线测试：快捷键解析、设置读写、提示音。"""

from __future__ import annotations

import array
import io
import shutil
import sys
import unittest
import uuid
import wave
from pathlib import Path
from unittest import mock

from shopnote import hotkeys
from shopnote.settings import Settings, load_settings, save_settings
from shopnote.sound import SAMPLE_RATE, build_chime_wav, play_success

class WorkspaceTempDir:
    """在项目 .tmp 下建临时目录；普通 mkdir 创建（比 tempfile 的 0o700 目录更适配受限环境）。"""

    def __enter__(self) -> str:
        root = Path(__file__).resolve().parent.parent / ".tmp"
        root.mkdir(parents=True, exist_ok=True)
        self._path = root / f"test_{uuid.uuid4().hex[:10]}"
        self._path.mkdir()
        return str(self._path)

    def __exit__(self, *exc) -> None:  # noqa: ANN002
        shutil.rmtree(self._path, ignore_errors=True)


class DiagnosticTests(unittest.TestCase):
    def test_private_trace_and_rotation(self):
        import logging
        import app
        log = logging.getLogger("shopnote")
        with WorkspaceTempDir() as tmp, mock.patch.object(app, "LOG_PATH", Path(tmp) / "test.log"), \
                mock.patch.object(app, "LOG_BYTES", 512), mock.patch.object(log, "handlers", []), \
                mock.patch.object(log, "propagate", False), mock.patch.object(log, "level", logging.INFO):
            app._setup_logging()
            try:
                for i in range(40):
                    app.logger.info("日志测试 %s", i)
                try:
                    raise ValueError("private-value")
                except ValueError:
                    app._log_exception(*sys.exc_info())
                paths = list(Path(tmp).glob("test.log*"))
                self.assertEqual(len(paths), 2)
                text = "".join(p.read_text("utf8") for p in paths)
                self.assertIn("ValueError", text)
                self.assertNotIn("private-value", text)
                self.assertNotIn(str(Path.cwd()), text)
            finally:
                for handler in log.handlers:
                    handler.close()


class HotkeyParsingTests(unittest.TestCase):
    def test_normalize_orders_modifiers_and_uppercases_key(self) -> None:
        self.assertEqual(hotkeys.normalize_hotkey("alt + ctrl + s"), "Ctrl+Alt+S")
        self.assertEqual(hotkeys.normalize_hotkey("shift+F8"), "Shift+F8")
        self.assertEqual(hotkeys.normalize_hotkey("F8"), "F8")
        self.assertEqual(hotkeys.normalize_hotkey("control + alt + v"), "Ctrl+Alt+V")

    def test_parse_and_format_round_trip(self) -> None:
        vk, mods = hotkeys.parse_hotkey("ctrl+alt+s")
        self.assertEqual(vk, ord("S"))
        self.assertEqual(mods, hotkeys.MOD_CONTROL | hotkeys.MOD_ALT)
        self.assertEqual(hotkeys.format_hotkey(vk, mods), "Ctrl+Alt+S")
        vk, mods = hotkeys.parse_hotkey("F9")
        self.assertEqual(vk, 0x78)
        self.assertEqual(mods, 0)

    def test_plain_letter_or_digit_is_rejected_unless_function_key(self) -> None:
        for text in ("s", "1", "shift+s", "ctrl+alt", "ctrl+a+b", "win+s", "ctrl+alt+?"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    hotkeys.normalize_hotkey(text)
        self.assertEqual(hotkeys.normalize_hotkey("F1"), "F1")

    def test_keysym_conversion(self) -> None:
        self.assertEqual(hotkeys.key_name_from_keysym("Prior"), "PageUp")
        self.assertEqual(hotkeys.key_name_from_keysym("Next"), "PageDown")
        self.assertEqual(hotkeys.key_name_from_keysym("s"), "S")
        self.assertIsNone(hotkeys.key_name_from_keysym("Control_L"))
        self.assertIsNone(hotkeys.key_name_from_keysym("Escape"))
        self.assertTrue(hotkeys.is_modifier_keysym("Alt_R"))


class SettingsTests(unittest.TestCase):
    def test_theme_fallback_and_round_trip(self):
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            for raw in ('{}', '{"theme":null}', '{"theme":"invalid"}'):
                path.write_text(raw, encoding="utf-8")
                self.assertEqual(load_settings(path).theme, "day")
            for mode in ("day", "night", "system"):
                save_settings(Settings(theme=mode), path)
                self.assertEqual(load_settings(path).theme, mode)

    def test_old_five_character_limit_becomes_four(self):
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"short_limit":5}', encoding="utf-8")
            self.assertEqual(load_settings(path).short_limit, 4)
            path.write_text('{"short_limit":0}', encoding="utf-8")
            self.assertEqual(load_settings(path).short_limit, 3)

    def test_missing_or_broken_file_returns_defaults(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            self.assertEqual(load_settings(path), Settings())
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(load_settings(path), Settings())
            path.write_text("[]", encoding="utf-8")
            self.assertEqual(load_settings(path), Settings())

    def test_round_trip_and_invalid_fields_fallback(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            custom = Settings(
                capture_hotkey="Ctrl+Alt+Q",
                review_hotkey="Alt+Shift+F10",
                topmost=False,
                dedupe=False,
                sound=False,
            )
            save_settings(custom, path)
            self.assertEqual(load_settings(path), custom)

            path.write_text(
                '{"capture_hotkey":"F8","review_hotkey":"F8","topmost":false,'
                '"dedupe":"no","sound":false,"history":true}',
                encoding="utf-8",
            )
            loaded = load_settings(path)
            self.assertEqual(loaded.capture_hotkey, Settings().capture_hotkey)
            self.assertEqual(loaded.review_hotkey, Settings().review_hotkey)
            self.assertFalse(loaded.topmost)
            self.assertTrue(loaded.dedupe)
            self.assertFalse(loaded.sound)
            self.assertFalse(hasattr(loaded, "history"))

    def test_bad_hotkey_text_falls_back_individually(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(
                '{"capture_hotkey":"ctrl+alt+z","review_hotkey":"not-a-key"}',
                encoding="utf-8",
            )
            loaded = load_settings(path)
            self.assertEqual(loaded.capture_hotkey, "Ctrl+Alt+Z")
            self.assertEqual(loaded.review_hotkey, Settings().review_hotkey)

    def test_hotkey_schema(self):
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text('{"capture_hotkey":"Alt+1","review_hotkey":"Alt+2","repeat_hotkey":"Alt+3"}')
            self.assertEqual(load_settings(path), Settings())
            custom = Settings(review_hotkey="Alt+2", repeat_hotkey="Alt+3")
            save_settings(custom, path)
            self.assertEqual(load_settings(path), custom)

    def test_old_default_hotkey_pair_migrates_but_custom_pair_is_kept(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text(
                '{"capture_hotkey":"Ctrl+Alt+S","review_hotkey":"Ctrl+Alt+V"}',
                encoding="utf-8",
            )
            migrated = load_settings(path)
            self.assertEqual(migrated.capture_hotkey, "Alt+1")
            self.assertEqual(migrated.review_hotkey, "Alt+3")

            path.write_text(
                '{"capture_hotkey":"Ctrl+Alt+S","review_hotkey":"Ctrl+Alt+W"}',
                encoding="utf-8",
            )
            custom = load_settings(path)
            self.assertEqual(custom.capture_hotkey, "Ctrl+Alt+S")
            self.assertEqual(custom.review_hotkey, "Ctrl+Alt+W")


class SoundTests(unittest.TestCase):
    def test_generated_wav_is_short_mono_pcm(self) -> None:
        from shopnote import sound as sound_module

        data = build_chime_wav()
        self.assertTrue(data.startswith(b"RIFF"))
        with wave.open(io.BytesIO(data), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertEqual(wav.getframerate(), SAMPLE_RATE)
            duration = wav.getnframes() / SAMPLE_RATE
            samples = array.array("h")
            samples.frombytes(wav.readframes(wav.getnframes()))
        # 高频操作只用一个较轻的单音，且音高不过分高昂
        self.assertEqual(len(sound_module.CHIME_NOTES), 1)
        self.assertLess(sound_module.CHIME_NOTES[0][0], 700.0)
        self.assertGreater(duration, 0.15)
        self.assertLess(duration, 0.30)
        peak = max(abs(value) for value in samples) / 32768
        self.assertGreater(peak, 0.20)  # 听得见，但不突出
        self.assertLess(peak, 0.42)

    @unittest.skipUnless(sys.platform == "win32", "winsound 仅在 Windows 上可用")
    def test_warning_is_distinct_and_cached(self):
        from shopnote.sound import WARNING_NOTES

        warning = build_chime_wav(WARNING_NOTES)
        self.assertIs(warning, build_chime_wav(WARNING_NOTES))
        self.assertNotEqual(warning, build_chime_wav())
        with wave.open(io.BytesIO(warning)) as wav:
            self.assertAlmostEqual(wav.getnframes() / wav.getframerate(), 0.35, places=3)

    def test_play_success_plays_memory_sound_in_background_thread(self) -> None:
        import winsound

        from shopnote import sound as sound_module

        started: dict[str, object] = {}

        class ImmediateThread:
            def __init__(self, *, target, args, name=None, daemon=None):
                started["name"] = name
                started["daemon"] = daemon
                self._target = target
                self._args = args

            def start(self) -> None:
                self._target(*self._args)

        with (
            mock.patch("winsound.PlaySound") as play,
            mock.patch.object(sound_module.threading, "Thread", ImmediateThread),
        ):
            self.assertTrue(play_success())
        args = play.call_args.args
        self.assertIsInstance(args[0], bytes)
        # winsound 不支持 SND_MEMORY | SND_ASYNC，必须用阻塞方式在后台线程播放
        self.assertEqual(args[1], winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        self.assertEqual(args[1] & winsound.SND_ASYNC, 0)
        self.assertIs(started["daemon"], True)

    @unittest.skipUnless(sys.platform == "win32", "winsound 仅在 Windows 上可用")
    def test_play_blocking_logs_failure_instead_of_crashing(self) -> None:
        from shopnote import sound as sound_module

        with (
            mock.patch("winsound.PlaySound", side_effect=RuntimeError("boom")),
            self.assertLogs("shopnote.sound", level="WARNING") as logs,
        ):
            sound_module._play_blocking(b"fake")
        self.assertTrue(any("提示音播放失败" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()
