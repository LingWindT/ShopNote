"""界面层测试：用假的 OCR / 热键替代真实线程，验证设置、商品列表、提示音与默认置顶。"""

from __future__ import annotations

import queue
import time
import unittest
from pathlib import Path
from unittest import mock

try:
    import tkinter as tk
except ImportError:  # pragma: no cover
    tk = None  # type: ignore[assignment]

from shopnote import config
from shopnote.extract import ExtractedName
from shopnote.ocr import OcrJobResult
from shopnote.publish import PublishFields, PublishedStore, beijing_store_day
from shopnote.settings import Settings, load_settings
from shopnote.shop_api import PublishResult

from tests.test_features import WorkspaceTempDir


def setUpModule():
    # 即使某个用例漏掉接口 mock，真实 HTTP(S) 连接也必须在发送前被拦截。
    guard = mock.patch("socket.create_connection", side_effect=AssertionError("离线测试禁止联网"))
    guard.start()
    unittest.addModuleCleanup(guard.stop)


class FakeHotkeys:
    instances: list["FakeHotkeys"] = []
    fail_bindings: set[tuple[int, int]] = set()

    def __init__(self, bindings):
        self.bindings = list(bindings)
        self.events = queue.Queue()
        self.errors: list[str] = []
        self.started = False
        self.stopped = False
        FakeHotkeys.instances.append(self)

    def start(self) -> bool:
        self.started = True
        for _hotkey_id, vk, mods in self.bindings:
            if (vk, mods) in FakeHotkeys.fail_bindings:
                self.errors.append(f"0x{vk:02X} 注册失败（已被其他程序占用）")
        return not self.errors

    def stop(self) -> None:
        self.stopped = True


class FakeOcr:
    def __init__(self):
        self.results = queue.Queue()
        self.started = False
        self.stopped = False
        self.submitted = []

    def start(self) -> None:
        self.started = True

    def submit(self, image) -> None:
        self.submitted.append(image)

    def stop(self) -> None:
        self.stopped = True


class FakeBox:
    def __init__(self, answer: bool = True):
        self.answer = answer
        self.calls: list[tuple[str, str, str]] = []

    def askyesno(self, title, message, **_kwargs):
        self.calls.append(("ask", title, message))
        return self.answer

    def showwarning(self, title, message, **_kwargs):
        self.calls.append(("warning", title, message))

    def showerror(self, title, message, **_kwargs):
        self.calls.append(("error", title, message))


@unittest.skipIf(tk is None, "缺少 tkinter")
class UiFeatureTests(unittest.TestCase):
    def setUp(self) -> None:
        from shopnote import ui as ui_module

        self.ui = ui_module
        self.tmp = WorkspaceTempDir()
        tmp_name = self.tmp.__enter__()
        self.addCleanup(lambda: self.tmp.__exit__(None, None, None))
        self.settings_path = Path(tmp_name) / "settings.json"
        self.history_path = Path(tmp_name) / "history.json"
        self.published_path = Path(tmp_name) / "published.json"
        self.client_token_path = Path(tmp_name) / "client.json"
        self.presets_path = Path(tmp_name) / "presets.json"
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover
            self.skipTest(f"无法创建 Tk 窗口：{exc}")
        self.root.withdraw()
        self.box = FakeBox()
        FakeHotkeys.instances.clear()
        FakeHotkeys.fail_bindings = set()
        # 测试绝不访问真实小站：publish_items 默认是 mock，需要时由单个测试设置返回值。
        self.publish_api = mock.MagicMock()
        self.shelf_api = mock.MagicMock(return_value=PublishResult(False, "模拟寄售"))
        self._patchers = [
            mock.patch.object(ui_module, "GlobalHotkeys", FakeHotkeys),
            mock.patch.object(ui_module, "OcrWorker", FakeOcr),
            mock.patch.object(ui_module, "messagebox", self.box),
            mock.patch.object(ui_module, "play_success", return_value=True),
            mock.patch.object(ui_module, "play_warning", return_value=True),
            mock.patch.object(ui_module, "publish_items", self.publish_api),
            mock.patch("shopnote.shelf.publish_shelf", self.shelf_api),
            mock.patch("shopnote.shelf.messagebox", self.box),
            mock.patch("shopnote.catalog_ui.messagebox", self.box),
            mock.patch("shopnote.catalog_ui.fetch_catalog", side_effect=OSError()),
            mock.patch.object(ui_module.winapi, "activate_window", return_value=None),
            mock.patch.object(ui_module.winapi, "focus_window", return_value=None),
            mock.patch.object(ui_module.winapi, "position_ime_composition", return_value=False),
        ]
        for patcher in self._patchers:
            patcher.start()
        self.focus_window = ui_module.winapi.focus_window
        self.position_ime = ui_module.winapi.position_ime_composition
        self.play = ui_module.play_success
        for patcher in self._patchers:
            self.addCleanup(patcher.stop)
        self.app = ui_module.ShopNoteApp(
            self.root,
            settings_path=self.settings_path,
            published_path=self.published_path,
            client_token_path=self.client_token_path,
            presets_path=self.presets_path,
        )
        self.root.update_idletasks()
        self.addCleanup(self._close)

    def _close(self) -> None:
        try:
            self.app._on_close()
        except Exception:  # noqa: BLE001
            pass

    def _result(self, *names: str) -> OcrJobResult:
        return OcrJobResult(
            ok=True,
            names=[ExtractedName(name, 0.99) for name in names],
            line_count=len(names),
            elapsed=0.2,
        )

    def _scored_result(self, *pairs: tuple[str, float]) -> OcrJobResult:
        return OcrJobResult(
            ok=True,
            names=[ExtractedName(name, score) for name, score in pairs],
            line_count=len(pairs),
            elapsed=0.2,
        )

    def _pump(self, seconds: float = 0.2) -> None:
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.root.update()
            time.sleep(0.01)

    def _pump_until(self, predicate, timeout: float = 2.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.root.update()
            if predicate():
                return True
            time.sleep(0.01)
        return bool(predicate())

    def _button_text(self, button) -> str:
        return button.itemcget(button._text_id, "text")

    def _text_widgets(self, parent, needle: str) -> list:
        found = []
        for child in parent.winfo_children():
            try:
                text = child.cget("text")
            except (tk.TclError, AttributeError):
                text = ""
            if isinstance(text, str) and needle in text:
                found.append(child)
            found.extend(self._text_widgets(child, needle))
        return found

    def test_day_night_state_and_geometry(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        self.assertEqual(config.WINDOW_SIZE, (520, 770))
        self.assertEqual(a.settings.theme, "day")
        self.assertEqual(self.root["bg"], "#FFFBF2")
        a.toggle_dedupe()
        a._handle_result(self._result("安全护栏", "安全护栏", "白色贝雷冒"))
        a._star_var.set("AB12CD34")
        self.root.update()
        rows = a.rows.copy()
        switch = a._theme_switch
        self.assertLessEqual(switch.winfo_width(), round(36 * a.s))
        moon = switch.itemcget(switch.icon_id, "image")
        self.assertEqual(moon, str(switch.icons[0]))
        switch.event_generate("<Button-1>", x=switch.winfo_width()//2, y=8)
        self.assertEqual(switch.itemcget(switch.icon_id, "image"), str(switch.icons[1]))
        self.root.update()
        self.assertEqual(self.root["bg"], "#0E1524")
        self.assertEqual(a.settings.theme, "night")
        self.assertEqual(load_settings(self.settings_path).theme, "night")
        self.assertFalse(a.dedupe)
        self.assertEqual(rows, a.rows)
        self.assertEqual(a.rows[0]["bg"], config.COLOR_LIST)
        self.assertEqual(a.rows[0].entry["selectforeground"], "#FFFFFF")
        self.assertEqual(a._capture_btn._bg_color, config.COLOR_PANEL)
        self.assertEqual(a._star_field._fill, config.COLOR_ROW)
        self.assertEqual(a._clear_btn._normal[0], config.COLOR_BG)
        a._show_page("shelf")
        values = a.shelf.rows[0][1]
        for field, value in zip(values, ["白色", "3", "17"]):
            field.set(value)
        switch.event_generate("<Button-1>", x=switch.winfo_width()//2, y=8)
        self.root.update()
        self.assertEqual(switch.itemcget(switch.icon_id, "image"), moon)
        self.assertEqual([v.get() for v in values], ["白色", "3", "17"])
        self.assertEqual(a._star_var.get(), "AB12CD34")
        self.assertEqual(a._current_names(), ["安全护栏", "安全护栏", "白色贝雷冒"])
        self.assertEqual(a.shelf["bg"], config.COLOR_BG)
        self.assertEqual(load_settings(self.settings_path).theme, "day")
        self.publish_api.assert_not_called()
        self.shelf_api.assert_not_called()

    def test_follow_system_and_manual_override(self):
        a = self.app
        self.assertIsNone(a._theme_after)
        a.toggle_dedupe()
        a._handle_result(self._result("安全护栏", "安全护栏"))
        with mock.patch("shopnote.winapi.system_dark", return_value=True) as system:
            a.open_settings()
            dialog = a._settings_dialog
            dialog.system_switch.set(True)
            dialog._save()
            self.assertEqual(load_settings(self.settings_path).theme, "system")
            self.assertTrue(config.DARK)
            self.assertFalse(a.dedupe)
            self.assertEqual(len(a.items), 2)
            self.assertIsNotNone(a._theme_after)
            system.return_value = False
            self.root.after_cancel(a._theme_after)
            a._check_system_theme()
            self.assertFalse(config.DARK)
            a.change_theme(True)
            self.assertEqual(load_settings(self.settings_path).theme, "night")
            self.assertIsNone(a._theme_after)
            a.change_theme(False)

    def test_gear_more_and_back(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        self.assertEqual(a._settings_btn.icons[0].width(), a._theme_switch.icons[0].width())
        a._settings_btn.event_generate("<Button-1>", x=10, y=10)
        d = a._settings_dialog
        d.dedupe_switch.set(False)
        d.more_button._command()
        self.root.update()
        self.assertLessEqual(d._more.winfo_reqheight(), d._more.winfo_height())
        for text in ("© 2026 LingWindT", "星光小站", "发布凭据", "RapidOCR", "AGPL-3.0-only"):
            self.assertTrue(self._text_widgets(d._more, text))
        d._show_license()
        self.root.update()
        panel = self.root.grab_current()
        self.assertIn("AGPL-3.0-only", panel.title())
        self.assertIn("END OF TERMS AND CONDITIONS", self.root.focus_get().get("1.0", "end"))
        panel.event_generate("<Escape>")
        self.root.update()
        self.assertEqual(self.root.grab_current(), d._win)
        d._win.event_generate("<Escape>")
        self.root.update()
        self.assertTrue(d._outer.winfo_ismapped())
        self.assertFalse(d.dedupe_switch.value)
        self.assertTrue(a.settings.dedupe)
        d.close()

    def test_privacy_from_publish_and_shelf(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        self.assertEqual(self.root.title(), "小站速记")
        a._star_var.set("AB12CD34")
        for page in ("publish", "shelf"):
            a._show_page(page)
            self.assertTrue(self._text_widgets(a._publish_form_card.body, "公开商品"))
            a._open_privacy()
            self.root.update()
            d = a._settings_dialog
            for text in ("非官方", "代发", "客户端标识", "发布凭据"):
                self.assertTrue(self._text_widgets(d._more, text))
            d._win.event_generate("<Escape>")
            self.root.update()
            self.assertIsNone(a._settings_dialog)
            self.assertEqual(a._page, page)
            self.assertEqual(a._star_var.get(), "AB12CD34")
        self.publish_api.assert_not_called()
        self.shelf_api.assert_not_called()

    def test_shelf_and_account_colors(self):
        a = self.app
        a._show_page("shelf")
        for dark in (False, True, False):
            a.change_theme(dark)
            self.assertEqual(a.shelf.canvas["bg"], config.COLOR_LIST)
            self.assertEqual(a._publish_form_card.body["bg"], config.COLOR_LIST)
            for field in (a._star_field, a._uid_field, a._nickname_field, *a.shelf.rows[0][2]):
                self.assertEqual(field.entry["bg"], config.COLOR_ROW)
                self.assertEqual(field._bg, config.COLOR_LIST)

    def test_theme_width_and_theme_menu(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.geometry("%dx%d" % tuple(round(n*a.s) for n in config.WINDOW_MIN_SIZE))
        a._show_page("publish")
        self.root.update()
        self.assertGreaterEqual(a._theme_switch.winfo_width(), a._theme_switch.winfo_reqwidth())
        self.assertGreaterEqual(a._settings_btn.winfo_width(), a._settings_btn.winfo_reqwidth())
        for dark in (True, False):
            a.change_theme(dark)
            menu = a._star_field._build_context_menu()
            self.assertEqual(menu._bg, config.COLOR_BG)
            self.assertEqual(menu._text_color, config.COLOR_TEXT)
            menu.destroy()

    def test_defaults_topmost_and_visible_copy(self) -> None:
        self.assertTrue(self.app.topmost)
        self.assertTrue(bool(self.root.attributes("-topmost")))
        self.assertTrue(self.app.dedupe)
        self.assertEqual(self.app.capture_hotkey, "Alt+1")
        self.assertEqual(self.app.review_hotkey, "Alt+3")
        self.assertIn("Alt+1", self.app._capture_btn.itemcget(self.app._capture_btn._key_id, "text"))
        self.assertIn("Alt+1 框选", self.app._footer_label.cget("text"))
        self.assertIn("Alt+2 重复选区", self.app._footer_label.cget("text"))
        self.assertIn("Alt+3 呼出窗口", self.app._footer_label.cget("text"))
        self.assertIn("Alt+1", self.app._empty_hint.cget("text"))
        info_text = self.app._layout_hint_label.cget("text")
        self.assertIn("截图识字", info_text)
        self.assertIn("本机识别不联网", info_text)
        self.assertNotIn("推荐置顶左侧", info_text)
        self.assertNotIn("本地离线", self.app._timing_var.get())
        self.app._handle_ocr_event("ready", None)
        self.assertIn("Alt+1", self.app._status_var.get())
        self.assertNotIn("本地离线", self.app._status_var.get())
        self.assertFalse(self.settings_path.exists())

    def test_manage_listings_only_removes_confirmed_item(self):
        a = self.app
        a._handle_result(self._result("安全护栏"))
        a.prepare_publish()
        store = a._published_store
        store.add([{"id": str(i), "itemName": "同名商品", "ownerToken": "secret"} for i in range(9)],
                  "AB12CD34")
        store.save()
        item = store.items[-1]
        self.assertEqual(PublishedStore(self.published_path).items[-1]["starSuffix"], "CD34")
        with mock.patch("shopnote.listings.unpublish", return_value=(True, "ok")) as remove, \
             mock.patch("shopnote.listings.messagebox", self.box):
            a._manage_btn._command()
            d = a._listings
            d.turn(1)
            self.assertEqual(d.page, 1)
            d.turn(-1)
            self.box.answer = False
            d.request(item)
            remove.assert_not_called()
            self.assertNotIn("secret", self.box.calls[-1][2])
            self.assertIn("CD34", self.box.calls[-1][2])
            self.box.answer = True
            d.request(item)
            d.request(item)
            d.close()
            self.assertIsNotNone(a._listings)
            self.assertTrue(self._pump_until(lambda: not d.busy))
            remove.assert_called_once_with(item, shelf=False)
            self.assertEqual(len(PublishedStore(self.published_path).items), 8)
            self.assertNotIn(item, store.items)
            self.assertEqual(a._current_names(), ["安全护栏"])
            d.close()
        self.publish_api.assert_not_called()

    def test_shelf_unpublish_failure_missing_token_and_rollover(self):
        a = self.app
        a._show_page("shelf")
        store = a.shelf.records
        store.add([{"id": "1", "itemName": "甲"}, {"id": "2", "itemName": "乙", "ownerToken": "test"}])
        with mock.patch("shopnote.listings.unpublish", return_value=(False, "结果未知")) as remove, \
             mock.patch("shopnote.listings.messagebox", self.box):
            a.open_listings()
            d = a._listings
            d.request(store.items[0])
            remove.assert_not_called()
            d.request(store.items[1])
            self.assertTrue(self._pump_until(lambda: not d.busy))
            remove.assert_called_once_with(store.items[1], shelf=True)
            self.assertEqual(len(store.items), 2)
            self.assertIn("全部数量", self.box.calls[-1][2])
            store.store_day = "2000-01-01"
            d.request(store.items[1])
            self.assertEqual(store.items, [])
            self.assertEqual(remove.call_count, 1)
            d.close()
        self.shelf_api.assert_not_called()

    def test_result_adds_item_plays_sound_without_history(self) -> None:
        self.app.catalog.add("星愿水晶")
        self.app.catalog.add("月光花种")
        self.app._handle_result(self._result("星愿水晶", "月光花种"))
        self.assertEqual([item["text"] for item in self.app.items], ["星愿水晶", "月光花种"])
        self.play.assert_called_once()
        self.assertFalse(self.history_path.exists())  # 识别结果不实时写历史

        # 去重：只含重复项时既不新增也不播放提示音
        self.app._handle_result(self._result("星愿水晶"))
        self.assertEqual(len(self.app.items), 2)
        self.assertEqual(self.play.call_count, 1)

        self.app._handle_result(self._result("星愿水晶", "琥珀木"))
        self.assertEqual(len(self.app.items), 3)
        self.assertEqual(self.play.call_count, 1)
        self.ui.play_warning.assert_called_once()

        # 编辑、删除同样不触发历史写入
        first = self.app.rows[0]
        first.var.set(" 星愿  水晶 ")
        first._commit()
        self.app.delete_item(self.app.items[2])
        self.assertEqual([item["text"] for item in self.app.items], ["星愿水晶", "月光花种"])
        self.assertFalse(self.history_path.exists())

        # 复制只写入剪贴板
        self.app.copy_all()
        names = ["星愿水晶", "月光花种"]
        self.assertEqual(self.root.clipboard_get(), "\n".join(names))
        self.assertFalse(self.history_path.exists())

    def test_copy_and_prepare_leave_legacy_history_untouched(self):
        self.history_path.write_bytes(b"old history")
        self.app._handle_result(self._result("安全护栏"))
        self.app.copy_all()
        self.app.prepare_publish()
        self.assertEqual(self.history_path.read_bytes(), b"old history")
        self.assertFalse(hasattr(self.app, "_history_store"))
        self.publish_api.assert_not_called()

    def test_confidence_colors_follow_yellow_and_red_thresholds(self) -> None:
        self.app._handle_result(
            self._scored_result(
                ("百分之九十五", 0.95),
                ("百分之九十四", 0.94),
                ("百分之九十四点四", 0.944),
                ("百分之九十", 0.90),
                ("百分之八十九", 0.89),
            )
        )
        self.root.update_idletasks()
        rows = {row.item["text"]: row for row in self.app.rows}
        expected = {
            "百分之九十五": ("95%", config.COLOR_MINT, "normal", config.COLOR_ROW),
            "百分之九十四": ("94%", config.COLOR_AMBER, "yellow", config.COLOR_ROW_LOW),
            "百分之九十四点四": ("94%", config.COLOR_AMBER, "yellow", config.COLOR_ROW_LOW),
            "百分之九十": ("90%", config.COLOR_AMBER, "yellow", config.COLOR_ROW_LOW),
            "百分之八十九": ("89%", config.COLOR_RED, "red", config.COLOR_ROW_SHORT),
        }
        for text, (conf_text, conf_color, level, row_color) in expected.items():
            row = rows[text]
            with self.subTest(text=text):
                self.assertEqual(row._conf_text, conf_text)
                self.assertEqual(row._conf_level, level)
                self.assertEqual(row.itemcget(row._conf_id, "fill"), conf_color)
                self.assertEqual(row._fill(), row_color)
                self.assertFalse(row._short)

    def test_duplicate_rescan_raises_confidence_and_refreshes_rows(self) -> None:
        self.app.catalog.add("低置信商品")
        self.app._handle_result(self._scored_result(("低置信商品", 0.60)))
        self.root.update_idletasks()
        self.assertEqual(len(self.app.items), 1)
        self.assertEqual(self.app.items[0]["score"], 0.60)
        self.assertEqual(self.app.rows[0]._conf_pct, 60)
        self.assertEqual(self.app.rows[0]._conf_level, "red")
        self.app._show_page("publish")
        self.assertEqual(self.app._publish_rows[0]._conf_pct, 60)
        self.app._show_page("capture")

        # 再次识别出同名商品且准确率更高：更新原条目的置信度，不新增行。
        self.app._handle_result(self._scored_result(("低置信商品", 0.96)))
        self.root.update_idletasks()
        self.assertEqual(len(self.app.items), 1)
        self.assertEqual(self.app.items[0]["score"], 0.96)
        self.assertEqual(self.app.rows[0]._conf_pct, 96)
        self.assertEqual(self.app.rows[0]._conf_text, "96%")
        self.assertEqual(self.app.rows[0]._conf_level, "normal")
        self.app._show_page("publish")
        self.assertEqual(self.app._publish_rows[0]._conf_pct, 96)
        self.assertEqual(self.app._publish_rows[0]._conf_text, "96%")
        self.app._show_page("capture")
        self.assertIn("已更新 1 件置信度", self.app._status_var.get())
        self.assertEqual(self.play.call_count, 1)

        # 更低或相同的准确率不能把已经提高的置信度覆盖回去。
        self.app._handle_result(self._scored_result(("低置信商品", 0.80)))
        self.root.update_idletasks()
        self.assertEqual(self.app.items[0]["score"], 0.96)
        self.assertEqual(self.app.rows[0]._conf_pct, 96)
        self.assertEqual(self.app.rows[0]._conf_level, "normal")
        self.assertEqual(self.play.call_count, 1)

    def test_duplicate_within_one_result_keeps_highest_confidence(self) -> None:
        self.app._handle_result(
            self._scored_result(("星愿水晶", 0.60), ("星愿水晶", 0.95))
        )
        self.root.update_idletasks()
        self.assertEqual(len(self.app.items), 1)
        self.assertEqual(self.app.items[0]["score"], 0.95)
        self.assertEqual(self.app.rows[0]._conf_pct, 95)
        self.assertEqual(self.app.rows[0]._conf_level, "normal")

    def test_sold_out_is_reviewable_but_excluded_from_output(self):
        a = self.app
        a.settings.short_limit = 1
        a._handle_result(self._scored_result(("灰格地板", .99), ("已售罄", .40),
                                             ("已 售 罄", .99), ("毛绒天空茶几", 1)))
        self.ui.play_warning.assert_called_once()
        self.assertEqual(len(a.rows), 4)
        self.assertTrue(a.fonts["sold"].actual("overstrike"))
        self.assertEqual(str(a.rows[1].entry["font"]), str(a.fonts["sold"]))
        self.assertFalse(a.catalog.unknown("已售罄"))
        self.assertTrue(a._needs_check(a.items[1]))
        self.assertFalse(any("售罄" in w for w in a._publish_warnings()))
        a.toggle_dedupe()
        a.toggle_dedupe()
        self.assertEqual(len(a.items), 4)
        a.copy_all()
        self.assertEqual(self.root.clipboard_get().splitlines(), ["灰格地板", "毛绒天空茶几"])
        a.prepare_publish()
        self.assertEqual([row.var.get() for row in a._publish_rows], ["灰格地板", "毛绒天空茶几"])
        self.assertEqual(a._publish_count_label["text"], "共 2 件")
        a._show_page("capture")
        a.rows[1].var.set("田园木隔板")
        self.assertEqual(str(a.rows[1].entry["font"]), str(a.fonts["item"]))
        self.assertEqual(a._current_names(), ["灰格地板", "田园木隔板", "毛绒天空茶几"])

    def test_all_sold_out_leaves_clipboard_untouched(self):
        a = self.app
        a._handle_result(self._result("已售罄", "售罄"))
        with mock.patch.object(self.root, "clipboard_clear") as clear:
            a.copy_all()
            clear.assert_not_called()
        a.prepare_publish()
        self.assertFalse(a._publish_rows)
        self.assertFalse(a._current_names())
        self.assertFalse(a._publish_warnings())
        self.assertIn("售罄", a._publish_empty_hint["text"])

    def test_enabling_dedupe_merges_and_keeps_highest_confidence(self) -> None:
        self.app.toggle_dedupe()
        self.assertFalse(self.app.dedupe)
        self.app._handle_result(
            self._scored_result(("星愿水晶", 0.70), ("星愿水晶", 0.95))
        )
        self.assertEqual(len(self.app.items), 2)
        self.app.toggle_dedupe()
        self.assertTrue(self.app.dedupe)
        self.assertEqual(len(self.app.items), 1)
        self.assertEqual(self.app.items[0]["score"], 0.95)
        self.assertEqual(self.app.rows[0]._conf_pct, 95)

    def test_recognition_always_scrolls_to_bottom(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        names = [f"星辉长名字商品{index:02d}" for index in range(1, 31)]
        self.app._handle_result(self._result(*names))
        self._pump(0.25)
        self.assertGreaterEqual(self.app.list_canvas.yview()[1], 0.999)

        # 用户手动滚回上方后，本次识别即使全部是重复项，也要让最后一行重新可见。
        # 模拟手动滚动恰好落在两次布局校正之间。
        self.app._schedule_scroll_bottom_followups()
        self.app.list_canvas.yview_moveto(0.0)
        self._pump(0.15)
        self.assertLess(self.app.list_canvas.yview()[0], 0.5)
        self.app._handle_result(self._result(names[0]))
        self._pump(0.3)
        self.assertGreaterEqual(self.app.list_canvas.yview()[1], 0.999)

    def test_short_names_are_marked_red_and_update_when_edited(self) -> None:
        self.app._handle_result(self._result("星愿水晶", "小星"))
        self.root.update_idletasks()
        long_row, short_row = self.app.rows
        self.assertFalse(long_row._short)
        self.assertTrue(short_row._short)
        self.assertEqual(short_row._fill(), config.COLOR_ROW_SHORT)
        self.assertEqual(short_row.itemcget(short_row._warn_id, "state"), "normal")
        self.assertEqual(long_row.itemcget(long_row._warn_id, "state"), "hidden")
        self.assertEqual(self.app._short_label.winfo_manager(), "pack")
        self.assertIn("偏短 1", self.app._short_label.cget("text"))

        # 改成 4 字后红色警告自动消失
        short_row.var.set("四字商品")
        short_row._commit()
        self.assertFalse(short_row._short)
        self.assertEqual(short_row._fill(), config.COLOR_ROW)
        self.assertEqual(short_row.itemcget(short_row._warn_id, "state"), "hidden")
        self.assertEqual(self.app._short_label.winfo_manager(), "")

        # 长名称改短后立刻标红并出现警告计数
        long_row.var.set("三元")
        long_row._commit()
        self.assertTrue(long_row._short)
        self.assertEqual(long_row._fill(), config.COLOR_ROW_SHORT)
        self.assertEqual(long_row.itemcget(long_row._warn_id, "state"), "normal")
        self.assertIn("偏短 1", self.app._short_label.cget("text"))

    def test_added_delta_next_to_count_is_accent_text_without_background(self) -> None:
        self.app._handle_result(self._result("小星", "星愿水晶"))
        self.root.update_idletasks()
        count = self.app._count_label
        delta = self.app._delta_label
        short = self.app._short_label
        self.assertEqual(delta.cget("text"), "+2 件")
        self.assertEqual(delta.winfo_manager(), "pack")
        self.assertEqual(delta.cget("fg"), config.COLOR_ACCENT)
        self.assertEqual(delta.cget("bg"), delta.master.cget("bg"))
        self.assertEqual(int(delta.cget("bd")), 0)
        self.assertEqual(int(delta.cget("highlightthickness")), 0)
        # 收录与新增同排，短名提醒在下一行替换操作提示。
        slaves = count.master.pack_slaves()
        self.assertEqual(slaves.index(delta), slaves.index(count) + 1)
        self.assertGreater(delta.winfo_x(), count.winfo_x())
        self.assertEqual(short.winfo_rootx(), count.winfo_rootx())
        self.assertGreater(short.winfo_rooty(), delta.winfo_rooty())
        self.assertFalse(self.app._capture_hint.winfo_manager())
        self.assertEqual(count.cget("bg"), config.COLOR_PANEL)
        self.assertEqual(int(count.cget("bd")), 0)

        self.app._handle_result(self._result("星愿水晶", "琥珀木"))
        self.assertEqual(delta.cget("text"), "+1 件")
        self.app._handle_result(self._result("星愿水晶"))
        self.assertEqual(delta.cget("text"), "+0 件")

        # 识别失败或没有匹配到名称时不留下上一次的 +N
        self.app._handle_result(
            OcrJobResult(ok=False, names=[], line_count=0, elapsed=0.1, error="boom")
        )
        self.assertEqual(delta.winfo_manager(), "")

        self.app._handle_result(self._result("云朵面包"))
        self.assertEqual(delta.cget("text"), "+1 件")
        self.app.clear_items()
        self.assertEqual(delta.winfo_manager(), "")

    def test_overlay_escape_poll_cancels_without_tk_focus(self) -> None:
        from shopnote import capture as capture_module

        overlay = self.app.overlay
        overlay._win = tk.Toplevel(self.root)
        with mock.patch.object(
            capture_module.winapi, "key_is_down", return_value=False
        ) as key:
            overlay._poll_escape()
        key.assert_called_once_with(capture_module.VK_ESCAPE)
        self.assertTrue(overlay.is_open)
        self.assertIsNotNone(overlay._esc_after)

        with mock.patch.object(
            capture_module.winapi, "key_is_down", return_value=True
        ) as key:
            overlay._poll_escape()
        key.assert_called_once_with(capture_module.VK_ESCAPE)
        self.assertFalse(overlay.is_open)
        self.assertIsNone(overlay._esc_after)
        self.assertIn("已取消框选", self.app._status_var.get())

    def test_settings_dialog_rebinds_hotkeys_and_persists(self) -> None:
        self.app.open_settings()
        self.root.update_idletasks()
        dialog = self.app._settings_dialog
        self.assertIsNotNone(dialog)
        dialog._set_entry("capture", "ctrl + alt + q")
        dialog._set_entry("review", "Alt+Shift+F10")
        dialog.topmost_switch.set(False)
        dialog.dedupe_switch.set(False)
        dialog.sound_switch.set(False)
        dialog._save()
        self.root.update_idletasks()

        self.assertIsNone(self.app._settings_dialog)
        self.assertEqual(self.app.capture_hotkey, "Ctrl+Alt+Q")
        self.assertEqual(self.app.review_hotkey, "Alt+Shift+F10")
        self.assertFalse(self.app.topmost)
        self.assertFalse(self.app.dedupe)
        self.assertFalse(bool(self.root.attributes("-topmost")))
        self.assertIn("Ctrl+Alt+Q", self.app._capture_btn.itemcget(self.app._capture_btn._key_id, "text"))
        self.assertIn("Alt+Shift+F10 呼出窗口", self.app._footer_label.cget("text"))
        self.assertEqual(
            load_settings(self.settings_path),
            Settings(
                capture_hotkey="Ctrl+Alt+Q",
                review_hotkey="Alt+Shift+F10",
                topmost=False,
                dedupe=False,
                sound=False,
            ),
        )
        self.assertEqual(
            self.app.hotkeys.bindings,
            [
                (1, ord("Q"), self.ui.parse_hotkey("Ctrl+Alt+Q")[1]),
                (2, 0x79, self.ui.parse_hotkey("Alt+Shift+F10")[1]),
                (3, *self.ui.parse_hotkey("Alt+2")),
            ],
        )
        self.assertFalse(any(call[0] == "warning" for call in self.box.calls))

    def test_settings_reject_same_or_occupied_hotkey(self) -> None:
        self.app.open_settings()
        self.root.update_idletasks()
        dialog = self.app._settings_dialog
        dialog._set_entry("capture", "Ctrl+Alt+Q")
        dialog._set_entry("review", "Ctrl+Alt+Q")
        dialog._save()
        self.assertIn("不能相同", dialog._error_var.get())
        self.assertIs(self.app._settings_dialog, dialog)

        dialog._set_entry("review", "Ctrl+Alt+W")
        dialog._set_entry("capture", "Ctrl+Alt+E")
        FakeHotkeys.fail_bindings = {(ord("E"), self.ui.parse_hotkey("Ctrl+Alt+E")[1])}
        old_bindings = [
            (1, *self.ui.parse_hotkey("Alt+1")),
            (2, *self.ui.parse_hotkey("Alt+3")),
            (3, *self.ui.parse_hotkey("Alt+2")),
        ]
        dialog._save()
        self.assertIn("注册失败", dialog._error_var.get())
        self.assertIn("原快捷键保持不变", dialog._error_var.get())
        self.assertEqual(self.app.capture_hotkey, "Alt+1")
        self.assertEqual(self.app.review_hotkey, "Alt+3")
        self.assertEqual(self.app.hotkeys.bindings, old_bindings)
        self.assertFalse(self.settings_path.exists())
        dialog.close()

    def test_settings_description_wraps_and_sound_preview_works(self) -> None:
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        self.app.open_settings()
        self.root.update()
        dialog = self.app._settings_dialog
        self.assertIsNotNone(dialog)

        descriptions = self._text_widgets(
            dialog._win, "正常一声，短名、词库外或售罄两声"
        )
        self.assertEqual(len(descriptions), 1)
        label = descriptions[0]
        self.assertGreater(int(label.cget("wraplength")), 0)
        row = label.master.master
        card_body = row.master
        card = card_body.master
        self.assertIsInstance(card, tk.Canvas)
        # 卡片高度按内容实际请求高度计算，说明文字不会被固定高度上下裁掉。
        self.assertGreaterEqual(int(card.cget("height")), card_body.winfo_reqheight())
        self.assertFalse(self._text_widgets(dialog._win, "自动记录使用历史"))
        self.assertTrue(self._text_widgets(dialog._win, "商品名过短提醒"))
        self.assertLess(dialog.capture_entry.winfo_rooty(), dialog.repeat_entry.winfo_rooty())
        self.assertLess(dialog.repeat_entry.winfo_rooty(), dialog.review_entry.winfo_rooty())
        self.assertEqual(len(self._text_widgets(dialog._win, "试听")), 1)

        self.play.return_value = False
        dialog._preview_sound()
        self.assertIn("提示音播放失败", dialog._error_var.get())
        self.play.return_value = True
        with mock.patch.object(dialog._win, "after", wraps=dialog._win.after) as after:
            dialog._preview_sound()
            self.assertEqual(after.call_args.args[0], 900)
        self.assertEqual(dialog._error_var.get(), "")
        dialog.close()

    def test_sound_switch_takes_effect(self) -> None:
        settings = Settings(
            capture_hotkey="Alt+1",
            review_hotkey="Alt+3",
            topmost=True,
            dedupe=True,
            sound=False,
        )
        ok, _warning = self.app.apply_settings(settings)
        self.assertTrue(ok)
        self.app._handle_result(self._result("星愿水晶"))
        self.play.assert_not_called()
        self.app.copy_all()
        self.assertEqual(self.root.clipboard_get(), "星愿水晶")
        self.assertFalse(self.history_path.exists())

        self.app.apply_settings(
            Settings(
                capture_hotkey="Alt+1",
                review_hotkey="Alt+3",
                topmost=True,
                dedupe=True,
                sound=True,
            )
        )
        self.ui.play_warning.assert_not_called()
        self.app._handle_result(self._result("白色贝雷帽"))
        self.play.assert_called_once()
        self.app.copy_all()
        self.assertFalse(self.history_path.exists())

    def test_v6_undo_batch_scores_edits_clear_and_branch(self):
        a = self.app
        a._handle_result(self._scored_result(("完整商品", 0.71)))
        a._handle_result(self._scored_result(("完整商品", 0.99), ("水果", 0.98), ("其他商品", 0.98)))
        a.undo()
        self.assertEqual(a._current_names(), ["完整商品"])
        a._show_page("publish")
        self.assertEqual(a._publish_rows[0]._conf_pct, 71)
        a._show_page("capture")
        a.redo()
        self.assertEqual(a.rows[0]._conf_pct, 99)
        a._show_page("publish")
        self.assertEqual(len(a._publish_rows), 3)
        a._show_page("capture")
        a.rows[1].var.set("新")
        a.rows[1].var.set("新名称")
        a.rows[1]._commit()
        a.undo()
        self.assertEqual(a.items[1]["text"], "水果")
        a.redo()
        a.clear_items()
        self.assertFalse(a.items)
        a.undo()
        self.assertEqual(a.items[1]["text"], "新名称")
        a.delete_item(a.items[1])
        a.redo()
        self.assertEqual(a._current_names(), ["完整商品", "其他商品"])
        a.undo()
        self.assertEqual(len(a.items), 3)
        self.publish_api.assert_not_called()
        self.shelf_api.assert_not_called()

    def test_v6_filtered_edits_do_not_truncate_list(self):
        a = self.app
        a.catalog.add("正常商品")
        a.catalog.add("巧克力奶")
        a._handle_result(self._scored_result(("正常商品", 0.95), ("牛", 0.85), ("低分商品", 0.94), ("奶", 0.98)))
        self.assertEqual(a._check_btn.cget("text"), "待检查 3")
        a.toggle_check()
        self.assertEqual([r.var.get() for r in a.rows], ["牛", "低分商品", "奶"])
        a.rows[2].var.set("巧克力奶")
        self.assertEqual(len(a.rows), 3)
        a.rows[2]._commit()
        self.assertEqual(len(a.rows), 2)
        a.copy_all()
        self.assertEqual(self.root.clipboard_get().splitlines(), ["正常商品", "牛", "低分商品", "巧克力奶"])
        a.prepare_publish()
        self.assertEqual(len(a._publish_rows), 4)
        a._show_page("capture")
        a.delete_item(a.rows[0].item)
        a.delete_item(a.rows[0].item)
        self.assertFalse(a._filtered)
        self.assertEqual(a._current_names(), ["正常商品", "巧克力奶"])
        self.assertEqual(len(a.rows), 2)

    def test_v6_drafts_and_restore(self):
        a = self.app
        a._handle_result(self._scored_result(("手工清单", 0.81)))
        a._star_var.set("ABC12345")
        a._show_page("shelf")
        shelf = a.shelf
        for v, text in zip(shelf.rows[0][1], ("果汁", "9", "123")):
            v.set(text)
        shelf.add()
        shelf.rows[1][1][0].set("鲜花")
        self.assertTrue(self._pump_until(lambda: a._draft.path.exists()))
        self.assertNotIn("ABC12345", a._draft.path.read_text(encoding="utf8"))
        items, rows = a._draft.load()
        self.assertEqual(items, [{"text": "手工清单", "score": 0.81, "batch": a.items[0]["batch"], "position": 0}])
        self.assertEqual(rows, [["果汁", "9", "123"], ["鲜花", "1", ""]])
        a._show_page("capture")
        a.copy_all()
        self.assertEqual(a._draft.load(), ([], rows))
        shelf.remove(shelf.rows[1])
        shelf.remove(shelf.rows[0])
        a._flush_draft()
        self.assertFalse(a._draft.path.exists())
        self.shelf_api.assert_not_called()

    def test_v6_offer_restore_and_discard(self):
        a = self.app
        a._draft.save([{"text": "短名", "score": 0.9}], [("橘子", "3", "")])
        a._offer_draft()
        self.assertEqual(a.rows[0]._conf_pct, 90)
        self.assertFalse(a._star_var.get())
        self.assertIsNone(a.shelf)
        a._handle_result(self._result("其他商品"))
        self.assertNotEqual(a.items[0]["id"], a.items[1]["id"])
        a._flush_draft()
        self.assertEqual(a._draft.load()[1], [["橘子", "3", ""]])
        a._show_page("shelf")
        self.assertEqual(a.shelf.values(), [("橘子", "3", "")])
        self.publish_api.assert_not_called()
        self.shelf_api.assert_not_called()

    def test_v6_decline_draft(self):
        a = self.app
        a._draft.save([{"text": "短名", "score": 0.9}], [])
        self.box.answer = False
        a._offer_draft()
        self.assertFalse(a.items)
        self.assertFalse(a._draft.path.exists())

    def test_v6_close_flushes_pending_changes(self):
        a = self.app
        a._handle_result(self._result("未完成的商品"))
        a._on_close()
        self.assertEqual(a._draft.load()[0][0]["text"], "未完成的商品")

    def test_v81_toolbar_and_count(self):
        a = self.app
        a._handle_result(self._result("安全护栏"))
        self.assertEqual(a._count_label.cget("text"), "本次已收录 1 件")
        for toggle in (a._dedupe_btn, a._topmost_btn):
            self.assertIn("✓", self._button_text(toggle))
            toggle._command()
            self.assertNotIn("✓", self._button_text(toggle))
        for _ in range(2):
            self.assertEqual(a._undo_btn.cget("bg"), a._clear_btn.cget("bg"))
            self.assertEqual(a._undo_btn.cget("fg"), a._clear_btn.cget("fg"))
            a._toggle_undo()
        self.assertEqual(a._current_names(), ["安全护栏"])

    def test_v8_lazy_publish_rows_and_hidden_changes(self):
        a = self.app
        a._handle_result(self._result("安全护栏", "白色贝雷帽"))
        self.assertEqual(a._publish_rows, [])
        self.assertFalse(a._check_btn.winfo_manager())
        a._show_page("publish")
        self.assertEqual(len(a._publish_rows), 2)
        a._show_page("capture")
        a.rows[0].var.set("白色贝雷冒")
        a.rows[0]._commit()
        a._handle_result(self._result("蓝色", "贝雷帽"))
        self.assertTrue(a._check_btn.winfo_manager())
        self.assertEqual(len(a._publish_rows), 2)
        a._show_page("publish")
        self.assertEqual([row.var.get() for row in a._publish_rows], a._current_names())
        self.assertIsNotNone(a._publish_rows[0]._offer)
        a._show_page("capture")
        a.clear_items()
        self.assertEqual(a._publish_rows, [])
        self.publish_api.assert_not_called()

    def test_v8_reuse_rows_after_delete_and_filter(self):
        a = self.app
        a._handle_result(self._result("白色贝雷帽", "牛", "安全护栏", "白色贝雷冒"))
        rest = a.rows[1:]
        a.delete_item(a.items[0])
        self.assertEqual(a.rows, rest)
        a.toggle_check()
        self.assertEqual(a.rows, [rest[0], rest[-1]])
        a.toggle_check()
        self.assertIs(a.rows[-1], rest[-1])
        self.assertEqual(a.inner.pack_slaves(), a.rows)
        self.assertEqual([r.itemcget(r._index_id, "text") for r in a.rows], ["1", "2", "3"])

    def test_v8_resize_cache_keeps_visible_images(self):
        a = self.app
        self.root.deiconify()
        a._handle_result(self._result("安全护栏"))
        self.root.update()
        cache = a.images
        photo_name = a.rows[0].itemcget(a.rows[0]._bg_id, "image")
        self.assertTrue(photo_name)
        for width in range(400, 416):
            cache.get(width, 360, 8, config.COLOR_PANEL, config.COLOR_BG)
        self.assertLessEqual(cache._pixels, cache._max_pixels)
        self.assertNotIn(photo_name, [str(pic) for pic in cache._cache.values()])
        self.assertIn(photo_name, self.root.tk.call("image", "names"))

    def test_confirm_catalog_resets_only_selected_scores(self):
        a = self.app
        a._handle_result(self._scored_result(("白色贝雷冒", .49), ("红色", .63), ("贝雷帽", .67)))
        a.rows[0]._offer.action("白色贝雷帽")
        self.assertEqual(a.rows[0]._conf_pct, 100)
        self.assertEqual(a.items[1]["score"], .63)
        a.rows[1]._offer.action("红色贝雷帽")
        self.assertEqual(a._publish_warnings(), [])
        self.assertEqual([x["score"] for x in a.items], [1., 1.])
        a.undo()
        self.assertEqual([x["score"] for x in a.items], [1., .63, .67])
        self.publish_api.assert_not_called()

    def test_v7_inline_suggestions_only_apply_on_click(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        a._handle_result(self._result("白色贝雷帽", "白色贝雷冒", "红色", "贝雷帽"))
        self.root.update()
        self.assertIsNone(a.rows[0]._offer)
        self.assertEqual(a._current_names(), ["白色贝雷帽", "白色贝雷冒", "红色", "贝雷帽"])
        self.assertEqual(a.rows[2]._offer.options, ("合并下行", "红色贝雷帽"))
        a.rows[2]._offer.winfo_children()[1].event_generate("<Button-1>")
        self.root.update()
        self.assertEqual(a._current_names(), ["白色贝雷帽", "白色贝雷冒", "红色贝雷帽"])
        a._show_page("publish")
        self.assertEqual(len(a._publish_rows), 3)
        a._show_page("capture")
        a.undo()
        self.assertEqual(a._current_names()[-2:], ["红色", "贝雷帽"])
        a.redo()
        self.root.update()
        a.rows[1]._offer.winfo_children()[1].event_generate("<Button-1>")
        self.root.update()
        self.assertEqual(a.items[1]["text"], "白色贝雷帽")
        a.undo()
        self.assertEqual(a.items[1]["text"], "白色贝雷冒")
        self.publish_api.assert_not_called()

    def test_v7_no_merge_across_captures_and_draft_restore(self):
        a = self.app
        a._handle_result(self._result("白色"))
        a._handle_result(self._result("贝雷帽"))
        self.assertFalse(a.catalog.merges(a.items))
        a.clear_items()
        a._handle_result(self._result("白色", "贝雷帽"))
        a._flush_draft()
        a._offer_draft()
        self.assertEqual(a.rows[0]._offer.options, ("合并下行", "白色贝雷帽"))
        a.rows[1].var.set("创可贴")
        self.assertEqual(a.rows[0]._offer.options, ("合并下行", "白色创可贴"))
        a.accept_name(a.items[0], "白色", "白色贝雷帽", a.items[1]["id"])
        self.assertEqual(len(a.items), 2)

    def test_product_list_and_current_candidates(self):
        a = self.app
        self.assertFalse(hasattr(a, "_history_btn"))
        a._handle_result(self._result("未来道具乙"))
        a.open_settings()
        a._settings_dialog.catalog_button._command()
        d = a._catalog_dialog
        self.root.update()
        self.assertEqual(len(d.entries), 870)
        self.assertLessEqual(len(d.rows), d.page_size)
        d.select("待确认")
        self.assertEqual(d.entries, ["未来道具乙"])
        self.box.answer = False
        d.change("未来道具乙")
        self.assertTrue(a.catalog.unknown("未来道具乙"))
        self.box.answer = True
        d.change("未来道具乙")
        self.assertFalse(a.catalog.unknown("未来道具乙"))
        self.assertEqual(a._check_btn.cget("text"), "待检查 0")
        self.assertNotIn("使用历史", d.tabs)
        self.assertIn("未来道具乙", a.catalog.names)
        d.select("全部")
        d.query.set("白色贝雷帽")
        self.assertTrue(self._pump_until(lambda: len(d.entries) == 1))
        self.assertEqual(d.entries[0], "白色贝雷帽")
        d.close()
        self.assertEqual(self.root.grab_current(), a._settings_dialog._win)

    def test_v7_manual_update_offline_fallback(self):
        a = self.app
        with mock.patch("shopnote.catalog_ui.fetch_catalog", side_effect=[OSError(), ["小站新商品"]]) as get:
            a.open_settings()
            a.open_catalog()
            d = a._catalog_dialog
            get.assert_not_called()
            d.update_site()
            d.update_site()
            self.assertTrue(self._pump_until(lambda: d._update_after is None))
            get.assert_called_once()
            self.assertEqual(len(a.catalog.names), 870)
            d.update_site()
            self.assertTrue(self._pump_until(lambda: d._update_after is None))
            get.assert_called_once()
            self.assertIn("后再更新", d._toast_var.get())
            with mock.patch("shopnote.catalog.time.time", return_value=a.catalog.update_limit.until + 1):
                d.update_site()
                self.assertTrue(self._pump_until(lambda: d._update_after is None))
            self.assertIn("小站新商品", a.catalog.names)
        self.publish_api.assert_not_called()
        self.shelf_api.assert_not_called()

    def test_v7_shelf_manual_completion(self):
        from shopnote.suggestions import OfferBar
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        a._show_page("shelf")
        self.root.update()
        row, variables, fields = a.shelf.rows[0]
        fields[0].entry.focus_force()
        self.root.update()
        variables[1].set("2")
        variables[2].set("100")
        variables[0].set("白色贝雷")
        self.root.update()
        bar = next(w for w in row.winfo_children() if isinstance(w, OfferBar))
        self.assertTrue(bar.winfo_ismapped())
        bar.winfo_children()[1].event_generate("<Button-1>")
        self.root.update()
        self.assertEqual(a.shelf.values(), [("白色贝雷帽", "2", "100")])
        self.assertFalse(bar.winfo_ismapped())
        self.shelf_api.assert_not_called()

    def test_v61_one_button_tracks_affected_items(self):
        a = self.app
        b = a._undo_btn
        self.assertEqual(b.cget("text"), "撤回本次（0 件）")
        a._handle_result(self._scored_result(("原有商品", 0.80)))
        a._handle_result(self._result("原有商品", "短", "新增商品", "新增商品"))
        self.assertEqual(b.cget("text"), "撤回本次（2 件）")
        b._command()
        self.assertEqual(a._current_names(), ["原有商品"])
        self.assertEqual(a.rows[0]._conf_pct, 80)
        self.assertEqual(b.cget("text"), "取消撤回（2 件）")
        b._command()
        self.assertEqual(len(a.items), 3)
        self.assertEqual(a.rows[0]._conf_pct, 99)
        self.assertEqual(b.cget("text"), "撤回本次（2 件）")
        a.clear_items()
        self.assertEqual(b.cget("text"), "撤回本次（3 件）")
        b._command()
        a._handle_result(self._result("另一商品"))
        self.assertEqual(b.cget("text"), "撤回本次（1 件）")
        self.assertFalse(a.journal.future)
        self.assertFalse(hasattr(a, "_repeat_btn"))
        self.assertFalse(hasattr(a, "_redo_btn"))

    def test_manual_requires_check_before_review(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.update()
        a._add_btn.event_generate("<Button-1>")
        self.root.update()
        field = a._manual_field
        with mock.patch.object(a.catalog, "suggest", wraps=a.catalog.suggest) as suggest:
            field.entry.insert(0, "白色贝雷冒")
            self.root.focus_set()
            self.root.update()
            a._add_manual()
            self.assertIs(a._manual_field, field)
            self.assertFalse(a.items)
            self.assertFalse(a.journal.past)
            self.assertFalse(a._publish_warnings())
            self.play.assert_not_called()
            suggest.assert_not_called()
        a._show_page("publish")
        self.assertFalse(a._current_names())
        a._show_page("capture")
        a.change_theme(True)
        self.root.update()
        self.assertEqual(field.entry.get(), "白色贝雷冒")
        a._manual_ok.event_generate("<Button-1>")
        self.root.update()
        self.assertIsNone(a._manual_field)
        self.assertEqual(a._current_names(), ["白色贝雷冒"])
        self.assertIn("白色贝雷帽", a.rows[0]._offer.options)
        self.assertIn("词库外", a._publish_warnings()[0])
        a.rows[0]._offer.action("白色贝雷帽")
        self.assertFalse(a._publish_warnings())
        self.assertEqual(a.items[0]["score"], 1)
        a._flush_draft()
        self.assertEqual(a._draft.load()[0][0]["text"], "白色贝雷帽")
        a.undo()
        self.assertEqual(a._current_names(), ["白色贝雷冒"])
        a.undo()
        self.assertFalse(a.items)
        a.redo()
        self.assertEqual(a._current_names(), ["白色贝雷冒"])
        self.publish_api.assert_not_called()

    def test_manual_cancel_duplicate_and_ocr(self):
        a = self.app
        a._add_manual()
        a._manual_name.set("  ")
        a._confirm_manual()
        self.assertFalse(a.items)
        self.assertIsNotNone(a._manual_field)
        a._cancel_manual()
        self.assertFalse(a.journal.past)
        self.assertEqual(a.list_canvas.itemcget(a._empty_id, "state"), "normal")
        a._add_manual()
        a._manual_name.set("安全 护栏")
        a._handle_result(self._scored_result(("安全护栏", .52)))
        self.assertEqual(a.items[0]["score"], .52)
        a._confirm_manual()
        self.assertEqual(a._current_names(), ["安全护栏"])
        self.assertEqual(a.items[0]["score"], 1.)
        a.dedupe = False
        a._add_manual()
        a._manual_name.set("安全护栏")
        a._confirm_manual()
        self.assertEqual(len(a.items), 2)
        a._add_manual()
        a._manual_name.set("红色")
        a._confirm_manual()
        self.assertTrue(a.rows[-1]._short)
        self.assertTrue(self.ui.play_warning.called)
        self.assertIn("偏短", a._publish_warnings()[-1])
        a.toggle_check()
        a._add_manual()
        a._manual_name.set("白色贝雷帽")
        a._confirm_manual()
        self.assertFalse(a._filtered)
        self.assertEqual(len(a.rows), 4)
        self.publish_api.assert_not_called()

    def test_v61_toolbar_order_and_counts_at_minimum_width(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        self.root.geometry("%dx%d" % tuple(round(n*a.s) for n in config.WINDOW_MIN_SIZE))
        a._handle_result(self._result(*(f"货{i}" for i in range(25))))
        self.root.update()
        for group in [(a._dedupe_btn, a._topmost_btn, a._undo_btn, a._clear_btn, a._add_btn),
                      (a._count_label, a._delta_label)]:
            end = 0
            for widget in group:
                self.assertGreaterEqual(widget.winfo_x(), end)
                self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth())
                end = widget.winfo_x() + widget.winfo_width()

        self.assertGreaterEqual(a._short_label.winfo_width(), a._short_label.winfo_reqwidth())
        self.assertGreaterEqual(a._capture_btn.winfo_width(), round(224 * a.s))
        self.assertGreaterEqual(a._capture_btn.winfo_height(), round(68 * a.s))
        self.assertLessEqual(a._delta_label.winfo_rootx() + a._delta_label.winfo_width(),
                             self.root.winfo_rootx() + self.root.winfo_width() - round(37 * a.s))

    def test_capture_summary_hint_and_long_hotkey(self):
        a = self.app
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        a._handle_result(self._result("星愿水晶"))
        self.root.update()
        self.assertTrue(a._capture_hint.winfo_ismapped())
        self.assertFalse(a._short_label.winfo_ismapped())
        self.assertIn("0.20s", a._timing_var.get())
        self.assertNotIn("0.20s", a._status_var.get())
        a.capture_hotkey = "Ctrl+Alt+Shift+F10"
        a._update_hotkey_texts()
        button = a._capture_btn
        x, y, right, bottom = button.bbox(button._key_id)
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(right, button.winfo_width())
        self.assertGreaterEqual(y, button.bbox(button._text_id)[3])
        self.assertLessEqual(bottom, button.winfo_height())

    def test_v61_overlay_default_confirm_redraw_and_cancel(self):
        from shopnote import capture
        from PIL import Image

        a = self.app
        overlay = a.overlay
        overlay.padding = 3
        monitor = {"left": -100, "top": 0, "width": 640, "height": 360}
        overlay._layout = overlay._monitor_layout([monitor, monitor])
        overlay._full = Image.new("RGB", (640, 360))
        overlay.finish(300, 200, 400, 245)
        original = overlay.last_region
        with (mock.patch.object(capture.winapi, "activate_window"),
              mock.patch.object(capture.winapi, "set_window_rect"),
              mock.patch.object(capture.winapi, "key_is_down", return_value=False),
              mock.patch.object(tk.Toplevel, "deiconify"),
              mock.patch.object(tk.Toplevel, "focus_force"),
              mock.patch.object(tk.Toplevel, "grab_set_global")):
            def show():
                overlay._full = Image.new("RGB", (640, 360), "red")
                overlay._build(overlay._full)
                previous = overlay._canvas.find_withtag("previous")
                self.assertEqual(len(previous), 7)
                self.assertEqual(overlay._canvas.itemcget(previous[1], "dash"), "")
                self.assertEqual(overlay._canvas.itemcget(previous[1], "outline"), capture.PREVIOUS_COLOR)
                self.assertEqual(overlay._canvas.type(previous[-1]), "image")
                self.assertTrue(overlay._win.bind("<Return>"))
                self.assertTrue(overlay._win.bind("<KP_Enter>"))

            show()
            pad = round(overlay.padding * overlay._scale)
            overlay._accept_default()
            self.assertEqual(a.ocr.submitted[-1].size, (100 + 2*pad, 45 + 2*pad))
            self.assertEqual(a.ocr.submitted[-1].getpixel((0, 0)), (255, 0, 0))
            self.assertEqual(overlay.last_region, original)
            show()
            x, y, x2, y2 = overlay._confirm_box
            event = mock.Mock(x=(x+x2)//2, y=(y+y2)//2)
            overlay._on_press(event)
            overlay._on_release(event)
            self.assertEqual(len(a.ocr.submitted), 3)
            self.assertEqual(a.ocr.submitted[-1].size, a.ocr.submitted[-2].size)
            show()
            press = mock.Mock(x=340, y=225)
            overlay._on_press(press)
            self.assertFalse(overlay._canvas.find_withtag("previous"))
            overlay._on_release(press)
            self.assertTrue(overlay._canvas.find_withtag("previous"))
            overlay._on_press(press)
            drag = mock.Mock(x=20, y=50)
            overlay._on_motion(drag)
            self.assertEqual(overlay._canvas.itemcget(overlay._rect_id, "outline"), config.SELECTION_COLOR)
            overlay._accept_default()
            self.assertTrue(overlay.is_open)
            overlay._on_release(drag)
            self.assertEqual(overlay.last_region[1], (20, 50, 340, 225))
            show()
            overlay.cancel()
            self.assertEqual(overlay.last_region[1], (20, 50, 340, 225))
            self.assertEqual(len(a.ocr.submitted), 4)

    def test_v6_repeat_real_coordinates_mock_screen(self):
        from shopnote import capture
        a = self.app
        a.repeat_capture()
        self.assertFalse(a.ocr.submitted)
        monitor = {"left": -100, "top": -50, "width": 300, "height": 200}
        with mock.patch.object(capture.mss, "mss") as factory, mock.patch.object(a.overlay, "_build"):
            sct = factory.return_value.__enter__.return_value
            sct.monitors = [monitor]
            sct.grab.return_value = mock.Mock(size=(300, 200), bgra=bytes(300 * 200 * 4))
            a.overlay.open()
            a.overlay.padding = 2
            a.overlay.finish(10, 20, 50, 60)
            self.assertEqual(a.ocr.submitted[0].size, (44, 44))
            sct.grab.return_value = mock.Mock(size=(44, 44), bgra=b"\x00\x00\xff\xff" * 44 * 44)
            a.hotkeys.events.put(3)
            self.assertTrue(self._pump_until(lambda: len(a.ocr.submitted) == 2))
            sct.grab.assert_called_with({"left": -92, "top": -32, "width": 44, "height": 44})
            self.assertEqual(a.ocr.submitted[1].getpixel((0, 0)), (255, 0, 0))
            self.assertTrue(a.overlay._flash_hwnd)
            self.assertFalse(a.overlay.is_open)
            self.assertTrue(self._pump_until(lambda: a.overlay._flash_hwnd is None))
            sct.monitors = [dict(monitor, left=0)]
            a.repeat_capture()
            self.assertIsNone(a.overlay.last_region)
            self.assertEqual(sct.grab.call_count, 2)

    def test_v6_publish_result_does_not_clear_later_changes(self):
        a = self.app
        a._star_var.set("ABC12345")
        a._handle_result(self._result("初始商品"))
        self.publish_api.return_value = PublishResult(True, "ok", [], 1)
        a.start_publish()
        a._handle_result(self._result("后续商品"))
        self.assertTrue(self._pump_until(lambda: not a._publish_in_flight))
        a._flush_draft()
        self.assertEqual(len(a._draft.load()[0]), 2)
        self.publish_api.return_value = PublishResult(True, "ok", [], 2)
        a.start_publish()
        self.assertTrue(self._pump_until(lambda: not a._publish_in_flight))
        self.assertFalse(a._draft.path.exists())
        a.clear_items()
        a._handle_result(self._result("初始商品", "后续商品"))
        a._flush_draft()
        self.assertEqual(len(a._draft.load()[0]), 2)

    def test_v6_shortcuts_skip_account_and_shelf(self):
        a = self.app
        a._handle_result(self._result("初始商品"))
        a._show_page("publish")
        self.assertIsNone(a._history_key(mock.Mock(widget=a._uid_entry, keysym="z")))
        self.assertEqual(len(a.items), 1)
        a._show_page("shelf")
        self.assertIsNone(a._history_key(mock.Mock(widget=a.shelf.rows[0][2][0].entry, keysym="z")))
        self.assertEqual(len(a.items), 1)
        a._show_page("capture")
        self.assertEqual(a._history_key(mock.Mock(widget=self.root, keysym="z")), "break")
        self.assertFalse(a.items)
        a._history_key(mock.Mock(widget=self.root, keysym="y"))
        self.assertEqual(len(a.items), 1)

    def test_v6_invalid_draft_and_old_hotkey(self):
        a = self.app
        a._draft.path.write_text('{"version": 1, "items": [null, {}], "shelf": [1]}')
        self.assertEqual(a._draft.load(), ([], []))
        self.settings_path.write_text('{"capture_hotkey":"Alt+3","review_hotkey":"Alt+4"}')
        saved = load_settings(self.settings_path)
        self.assertEqual((saved.capture_hotkey, saved.review_hotkey, saved.repeat_hotkey),
                         ("Alt+3", "Alt+4", "Alt+2"))

    def test_v6_repeat_hotkey_conflict_and_persist(self):
        a = self.app
        a.open_settings()
        dialog = a._settings_dialog
        dialog._set_entry("repeat", "Alt+1")
        dialog._save()
        self.assertIn("不能相同", dialog._error_var.get())
        dialog._set_entry("repeat", "F8")
        dialog._save()
        self.assertEqual(load_settings(self.settings_path).repeat_hotkey, "F8")
        self.assertEqual(a.repeat_hotkey, "F8")
        self.assertEqual(a.hotkeys.bindings[-1], (3, *self.ui.parse_hotkey("F8")))

    def test_short_slider_click_drag_keys_and_save(self):
        self.root.deiconify()
        self.app.open_settings()
        self.root.update()
        dialog = self.app._settings_dialog
        slider = dialog.short_limit
        self.assertEqual(slider.get(), 3)
        slider.event_generate("<Button-1>", x=1, y=12)
        self.assertEqual(slider.get(), 1)
        slider.event_generate("<B1-Motion>", x=slider.winfo_width() + 10, y=12)
        self.assertEqual(slider.get(), 4)
        slider.focus_force()
        self.root.update()
        slider.event_generate("<Left>")
        self.assertEqual(slider.get(), 3)
        slider.event_generate("<Right>")
        self.assertTrue(self._text_widgets(dialog._win, "商品名不超过 4 字时提醒"))
        dialog._save()
        self.assertEqual(load_settings(self.settings_path).short_limit, 4)
        self.app._handle_result(self._result("白色贝雷帽"))
        self.assertFalse(self.app.rows[0]._short)
        self.play.assert_called_once()
        self.app._handle_result(self._result("安全护栏"))
        self.assertTrue(self.app.rows[1]._short)
        self.ui.play_warning.assert_called_once()

    def test_short_warning_and_row_reuse(self):
        self.app._handle_result(self._result("星愿水晶", "月", "木头", "三字名"))
        self.ui.play_warning.assert_called_once()
        self.play.assert_not_called()
        self.assertIn("请检查", self.app._status_var.get())
        first = self.app.rows[0]
        self.app._handle_result(self._result("木头"))
        self.ui.play_warning.assert_called_once()
        self.app.open_settings()
        dialog = self.app._settings_dialog
        dialog.short_limit.set(2)
        dialog._save()
        self.assertEqual(load_settings(self.settings_path).short_limit, 2)
        self.assertFalse(self.app.rows[-1]._short)
        self.app._show_page("publish")
        self.assertFalse(self.app._publish_rows[-1]._short)
        self.app._show_page("capture")
        self.app.catalog.add("月光花")
        self.app._handle_result(self._result("月光花"))
        self.play.assert_called_once()
        self.assertIs(first, self.app.rows[0])
        self.app.settings.sound = False
        self.app._handle_result(self._result("花"))
        self.ui.play_warning.assert_called_once()

    def test_shelf_shared_account_and_isolated_submission(self):
        self.app._handle_result(self._result("星愿水晶"))
        self.app._show_page("shelf")
        shelf = self.app.shelf
        self.app._apply_preset(PublishFields("AB12CD34", "123456789", "星"))
        self.app._account_return(None)
        self.publish_api.assert_not_called()
        values = shelf.rows[0][1]
        values[0].set("苹果")
        values[1].set("2")
        shelf.add()
        shelf.remove(shelf.rows[-1])
        self.app._show_page("publish")
        self.assertEqual(self.app._nickname_var.get(), "星")
        self.app._show_page("shelf")
        self.assertEqual(values[0].get(), "苹果")
        post = self.shelf_api
        self.box.answer = False
        shelf.publish()
        post.assert_not_called()
        self.box.answer = True
        post.return_value = PublishResult(False, "超时")
        shelf.publish()
        shelf.publish()
        self.assertTrue(self._pump_until(lambda: not shelf.busy))
        post.assert_called_once()
        self.assertEqual(values[0].get(), "苹果")
        post.return_value = PublishResult(True, "ok", [{"id": "s1"}], 1)
        shelf.publish()
        self.app._show_page("capture")
        self.assertTrue(self._pump_until(lambda: not shelf.busy))
        self.assertEqual(shelf.rows[0][1][0].get(), "")
        self.assertEqual(shelf.records.items[0]["id"], "s1")
        self.assertEqual(self.app._published_store.items, [])
        self.assertEqual(self.app._current_names(), ["星愿水晶"])
        self.publish_api.assert_not_called()

    def test_prepare_publish_opens_second_page_and_keeps_items_in_sync(self) -> None:
        self.assertEqual(self.app._page, "capture")
        self.assertIn("去上架", self._button_text(self.app._prepare_btn))
        self.app._handle_result(self._result("星愿水晶", "小星", "月光花种"))
        self.app.prepare_publish()
        self.root.update_idletasks()
        self.assertEqual(self.app._page, "publish")
        self.assertFalse(bool(self.app._page1.winfo_manager()))
        self.assertTrue(bool(self.app._page2.winfo_manager()))
        self.assertEqual(
            [row.item["text"] for row in self.app._publish_rows],
            ["星愿水晶", "小星", "月光花种"],
        )
        self.assertEqual(self.app._publish_count_label.cget("text"), "共 3 件")
        self.assertIn("偏短 1", self.app._publish_short_label.cget("text"))
        self.assertTrue(self.app._publish_btn._enabled)
        self.app._show_page("capture")
        self.root.update_idletasks()
        self.assertEqual(self.app._page, "capture")
        self.assertTrue(bool(self.app._page1.winfo_manager()))
        self.assertEqual(
            [row.item["text"] for row in self.app.rows],
            ["星愿水晶", "小星", "月光花种"],
        )

    def test_publish_form_is_compact_single_row_with_inline_hints(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.root.update_idletasks()

        star_field = self.app._star_field
        self.assertIsInstance(star_field, self.ui.RoundedEntry)
        self.assertTrue(star_field.itemcget(star_field._bg_id, "image"))
        for field in (star_field, self.app._uid_field, self.app._nickname_field):
            self.assertEqual(int(field.grid_info()["row"]), 0)
        self.assertFalse(hasattr(self.app, "_publish_hint_label"))
        self.assertTrue(hasattr(self.app, "_preset_btn"))
        self.assertIsInstance(self.app._preset_store, self.ui.PresetStore)
        self.assertTrue(hasattr(self.app, "_open_preset_menu"))
        self.assertEqual(self._button_text(self.app._preset_btn), "预设 ▾")
        self.assertGreater(int(self.app._preset_btn.cget("width")), 40)

        self.assertGreater(
            star_field._font.actual("size"), self.app._uid_field._font.actual("size")
        )
        self.assertTrue(self.app._star_field.placeholder_visible)
        self.assertTrue(self.app._uid_field.placeholder_visible)
        self.assertTrue(self.app._nickname_field.placeholder_visible)
        self.assertEqual(
            self.app._uid_field.placeholder_label.cget("text"),
            "UID (可选)",
        )
        self.assertEqual(
            self.app._nickname_field.placeholder_label.cget("text"),
            "昵称 (可选)",
        )
        uid_entry_width = self.app._uid_field.itemcget(self.app._uid_field._entry_id, "width")
        nickname_entry_width = self.app._nickname_field.itemcget(
            self.app._nickname_field._entry_id, "width"
        )

        self.app._star_var.set("AB12CD34")
        self.app._uid_var.set("123456789")
        self.app._nickname_var.set("测试昵称")
        self.root.update_idletasks()
        self.assertTrue(self.app._star_field.placeholder_visible)
        self.assertFalse(self.app._uid_field.placeholder_visible)
        self.assertFalse(self.app._nickname_field.placeholder_visible)
        self.assertEqual(
            self.app._uid_field.itemcget(self.app._uid_field._entry_id, "width"),
            uid_entry_width,
        )
        self.assertEqual(
            self.app._nickname_field.itemcget(
                self.app._nickname_field._entry_id, "width"
            ),
            nickname_entry_width,
        )

        self.app._uid_var.set("")
        self.assertTrue(self.app._uid_field.placeholder_visible)

    def test_preset_dropdown_saves_current_account_and_refills_it(self) -> None:
        self.root.geometry("520x690+100+100")
        self.root.attributes("-alpha", 0.0)
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.1)
        self.app._star_var.set("AB12CD34")
        self.app._uid_var.set("123456789")
        self.app._nickname_var.set("测试昵称")

        self.app._open_preset_menu()
        self.root.update_idletasks()
        menu = self.app._preset_menu
        self.assertIsNotNone(menu)
        self.assertEqual(menu.labels, [menu.SAVE_LABEL])

        menu._activate_save()
        self.root.update_idletasks()
        self.assertEqual(
            self.ui.PresetStore(self.presets_path).presets,
            [PublishFields("AB12CD34", "123456789", "测试昵称")],
        )
        self.assertEqual(self.app._preset_note.cget("text"), "已保存预设：AB12CD34")

        for var in (self.app._star_var, self.app._uid_var, self.app._nickname_var):
            var.set("")
        self.app._open_preset_menu()
        self.root.update_idletasks()
        menu = self.app._preset_menu
        self.assertIsNotNone(menu)
        self.assertEqual(menu.labels, [menu.SAVE_LABEL, "AB12CD34"])

        menu._activate_preset(0)
        self.root.update_idletasks()
        self.assertEqual(self.app._star_var.get(), "AB12CD34")
        self.assertEqual(self.app._uid_var.get(), "123456789")
        self.assertEqual(self.app._nickname_var.get(), "测试昵称")
        self.assertEqual(self.app._preset_note.cget("text"), "已填入预设：AB12CD34")
        self.assertNotIn("预设", self.app._publish_msg_var.get())
        self.app._nickname_var.set("新昵称")
        self.assertEqual(self.app._preset_note.cget("text"), "")

    def test_preset_without_uid_or_nickname_only_fills_star_code(self) -> None:
        self.root.geometry("520x690+100+100")
        self.root.attributes("-alpha", 0.0)
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.app._star_var.set("ZX98VG76")
        self.app._uid_var.set("")
        self.app._nickname_var.set("")
        self.app._save_preset()
        self.root.update_idletasks()
        self.assertEqual(
            self.ui.PresetStore(self.presets_path).presets,
            [PublishFields("ZX98VG76", "", "")],
        )

        self.app._star_var.set("QQ12WW34")
        self.app._uid_var.set("987654321")
        self.app._nickname_var.set("之前的昵称")
        self.app._toggle_preset_menu()
        self.root.update_idletasks()
        menu = self.app._preset_menu
        self.assertIsNotNone(menu)
        self.assertEqual(menu.labels, [menu.SAVE_LABEL, "ZX98VG76"])

        menu._activate_preset(0)
        self.root.update_idletasks()
        self.assertEqual(self.app._star_var.get(), "ZX98VG76")
        self.assertEqual(self.app._uid_var.get(), "987654321")
        self.assertEqual(self.app._nickname_var.get(), "之前的昵称")

    def test_invalid_account_fields_cannot_be_saved_as_preset(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.app._star_var.set("ABCDEFGH")
        self.app._save_preset()

        warnings = [call for call in self.box.calls if call[0] == "warning"]
        self.assertTrue(warnings)
        self.assertEqual(warnings[-1][1], "无法保存预设")
        self.assertIn("星空码", warnings[-1][2])
        self.assertEqual(self.ui.PresetStore(self.presets_path).presets, [])

    def test_preset_dropdown_scrolls_when_many_are_saved(self) -> None:
        star_codes = [f"A{index:02d}BCDEFG" for index in range(10)]
        for star_code in star_codes:
            self.app._preset_store.add(PublishFields(star_code, "", ""))
        self.app._preset_store.save()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.app._toggle_preset_menu()
        self.root.update_idletasks()
        menu = self.app._preset_menu
        self.assertIsNotNone(menu)
        self.assertEqual(menu.labels, [menu.SAVE_LABEL] + list(reversed(star_codes)))
        self.assertEqual(menu._visible_rows, 8)
        self.assertEqual(menu._first, 0)

        menu._scroll_by(3)
        self.assertEqual(menu._first, 2)
        menu._scroll_by(-3)
        self.assertEqual(menu._first, 0)

    def test_publish_fields_fit_eight_star_letters_and_nine_uid_digits(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.root.attributes("-alpha", 0.0)
        self.root.deiconify()
        self.root.geometry(
            f"{config.WINDOW_MIN_SIZE[0]}x{config.WINDOW_MIN_SIZE[1]}"
        )
        self.root.update()

        star_field = self.app._star_field
        self.assertGreaterEqual(
            int(star_field.itemcget(star_field._entry_id, "width")),
            star_field._font.measure("WWWWWWWW"),
        )
        uid_field = self.app._uid_field
        self.assertGreaterEqual(
            int(uid_field.itemcget(uid_field._entry_id, "width")),
            uid_field._font.measure("999999999"),
        )

    def test_prepare_publish_focuses_star_code_entry(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.focus_window.reset_mock()
        with mock.patch.object(self.app._star_entry, "focus_force") as focus:
            self.app.prepare_publish()
            self._pump(0.05)
        focus.assert_called()
        self.focus_window.assert_any_call(int(self.app._star_entry.winfo_id()))

    def test_entry_accepts_typing_before_validation_and_warns_on_submit(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        star = self.app._star_entry
        star.focus_force()
        self.root.update()
        for ch in "abc":
            star.event_generate("<KeyPress>", keysym=ch)
            self.root.update()
        self.assertEqual(self.app._star_var.get(), "ABC")
        self.assertFalse(any(call[0] == "warning" for call in self.box.calls))

        self.app.start_publish()
        warnings = [call for call in self.box.calls if call[0] == "warning"]
        self.assertEqual(warnings[-1][1], "账号信息有误")
        self.assertIn("星空码需要是 8 位大写字母或数字", warnings[-1][2])
        self.assertIn("星空码需要是 8 位大写字母或数字", self.app._publish_msg_var.get())
        self.publish_api.assert_not_called()

    def test_clicking_field_or_entry_focuses_that_entry(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        uid_field = self.app._uid_field
        uid_field.event_generate(
            "<Button-1>", x=uid_field.winfo_width() - 8, y=uid_field.winfo_height() // 2
        )
        self.root.update()
        self.assertIs(self.root.focus_get(), self.app._uid_entry)

        star_entry = self.app._star_entry
        star_entry.focus_set()
        self.root.update()
        uid_field.placeholder_label.event_generate("<Button-1>", x=5, y=5)
        self.root.update()
        self.assertIs(self.root.focus_get(), self.app._uid_entry)
        for ch in "123":
            self.app._uid_entry.event_generate("<KeyPress>", keysym=ch)
            self.root.update()
        self.assertEqual(self.app._uid_var.get(), "123")
        self.assertFalse(uid_field.placeholder_visible)

        star_entry.event_generate("<Button-1>", x=5, y=5)
        self.root.update()
        self.assertIs(self.root.focus_get(), star_entry)

        star_entry.event_generate("<KeyPress>", keysym="a")
        self.root.update()
        self.assertEqual(self.app._star_var.get(), "A")

    def test_star_code_lowercase_input_is_uppercased_and_cursor_is_preserved(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        star = self.app._star_entry
        star.focus_force()
        self.root.update()
        for ch in "ab12cd34":
            star.event_generate("<KeyPress>", keysym=ch)
            self.root.update()
        self.assertEqual(self.app._star_var.get(), "AB12CD34")
        self.assertEqual(star.get(), "AB12CD34")
        self.assertEqual(star.index("insert"), 8)

        star.icursor(2)
        self.root.update()
        star.event_generate("<KeyPress>", keysym="x")
        self.root.update()
        self.assertEqual(self.app._star_var.get(), "ABX12CD34")
        self.assertEqual(star.index("insert"), 3)

    def test_rounded_entry_placeholders_use_ibeam_cursor(self) -> None:
        for field in (
            self.app._star_field,
            self.app._uid_field,
            self.app._nickname_field,
        ):
            self.assertEqual(field.cget("cursor"), "xterm")
            self.assertEqual(field.entry.cget("cursor"), "xterm")
            self.assertEqual(field.placeholder_label.cget("cursor"), "xterm")

    def test_publish_validation_success_and_today_record(self) -> None:
        self.app._handle_result(self._result("星愿水晶", "星愿木"))
        self.app.prepare_publish()
        self.app._star_var.set("ABCDEFGH")
        self.app.start_publish()
        self.assertIn("不能全是字母", self.app._publish_msg_var.get())
        warnings = [call for call in self.box.calls if call[0] == "warning"]
        self.assertEqual(warnings[-1][2], "星空码不能全是字母，至少需要 1 位数字")
        self.publish_api.assert_not_called()

        self.app._star_var.set("AB12CD34")
        self.app._uid_var.set("123")
        self.app.start_publish()
        self.assertIn("UID 需要是 9 位数字", self.app._publish_msg_var.get())
        warnings = [call for call in self.box.calls if call[0] == "warning"]
        self.assertEqual(warnings[-1][2], "UID 需要是 9 位数字，留空则匿名上架")
        self.publish_api.assert_not_called()

        self.app._uid_var.set("123456789")
        self.app._nickname_var.set("测试昵称")
        self.publish_api.return_value = PublishResult(
            True,
            "成功发布 2 件",
            [
                {"id": "1", "itemName": "星愿水晶", "ownerToken": "own-1"},
                {"id": "2", "itemName": "星愿木", "ownerToken": "own-2"},
            ],
            2,
            200,
        )
        self.app.start_publish()
        self.assertTrue(self.app._publish_in_flight)
        self.assertEqual(self._button_text(self.app._publish_btn), "正在发布…")
        self.assertFalse(self.app._publish_btn._enabled)
        self.assertTrue(
            self._pump_until(
                lambda: self.publish_api.called and not self.app._publish_in_flight
            )
        )
        self.publish_api.assert_called_once()
        names, fields, token = self.publish_api.call_args.args
        self.assertEqual(names, ["星愿水晶", "星愿木"])
        self.assertEqual(
            fields,
            PublishFields(star_code="AB12CD34", uid="123456789", nickname="测试昵称"),
        )
        self.assertTrue(token)
        self.assertEqual(self.app._publish_msg_var.get(), "✓ 成功发布 2 件")
        self.assertTrue(self.app._publish_btn._enabled)
        published = PublishedStore(self.published_path)
        self.assertEqual(
            [item["itemName"] for item in published.items], ["星愿水晶", "星愿木"]
        )

    def test_unknown_warning_once_for_new_items_only(self):
        a = self.app
        a._handle_result(self._result("安全护栏", "白色贝雷冒", "未收录测试商品"))
        self.ui.play_warning.assert_called_once()
        self.play.assert_not_called()
        self.assertIn("2 件商品不在词库", a._status_var.get())
        a._handle_result(self._result("白色贝雷冒"))
        self.ui.play_warning.assert_called_once()
        a._handle_result(self._result("未收录测试商品", "灰格地板"))
        self.ui.play_warning.assert_called_once()
        self.play.assert_called_once()
        self.assertFalse(self.box.calls)

    def test_unknown_manual_warning_and_corrected_exports_are_clean(self):
        a = self.app
        a._add_manual()
        a._manual_name.set("白色贝雷冒")
        self.ui.play_warning.assert_not_called()
        a._confirm_manual()
        self.ui.play_warning.assert_called_once()
        self.play.assert_not_called()
        a.rows[0]._offer.action("白色贝雷帽")
        with mock.patch.object(self.root, "clipboard_clear"), mock.patch.object(self.root, "clipboard_append") as put:
            a.copy_all()
            put.assert_called_once_with("白色贝雷帽")
        a.prepare_publish()
        self.assertEqual(a._page, "publish")
        self.assertFalse(self.box.calls)
        self.ui.play_warning.assert_called_once()
        self.publish_api.assert_not_called()

    def test_review_cancel_blocks_copy_ctrl_c_and_both_publish_entries(self):
        a = self.app
        a._handle_result(self._scored_result(("安全护栏", .94), ("白色", .99), ("贝雷帽", .99),
                                             ("未收录测试商品", .99), ("已售罄", .30)))
        a._flush_draft()
        draft = a._draft.path.read_bytes()
        self.box.answer = False
        with mock.patch.object(self.root, "clipboard_clear") as clear, \
                mock.patch.object(self.root, "clipboard_append") as put, \
                mock.patch.object(self.root, "focus_get", return_value=None):
            a._copy_btn._command()
            self.assertEqual(a._on_ctrl_c(None), "break")
            clear.assert_not_called()
            put.assert_not_called()
        a._prepare_btn._command()
        a._tab_buttons["publish"]._command()
        self.assertEqual(a._page, "capture")
        self.assertFalse(a._draft_finished)
        self.assertEqual(a._draft.path.read_bytes(), draft)
        self.assertEqual([call[1] for call in self.box.calls], ["复制前确认"] * 2 + ["去上架前确认"] * 2)
        for _, _, text in self.box.calls:
            for reason in ("共 4 件，其中 4 件", "94%", "偏短", "词库外", "疑似拆分", "白色贝雷帽", "未收录测试商品"):
                self.assertIn(reason, text)
            self.assertNotIn("已售罄", text)
        self.assertEqual(self.ui.play_warning.call_count, 5)
        self.assertFalse(self.client_token_path.exists())
        self.publish_api.assert_not_called()

    def test_copy_and_prepare_only_low_confidence_and_muted(self):
        a = self.app
        a.settings.sound = False
        a._handle_result(self._scored_result(("安全护栏", .94), ("灰格地板", .95), ("已售罄", .4)))
        a.toggle_check()
        with mock.patch.object(self.root, "clipboard_clear"), mock.patch.object(self.root, "clipboard_append") as put:
            a.copy_all()
            put.assert_called_once_with("安全护栏\n灰格地板")
        a.prepare_publish()
        self.assertEqual(a._page, "publish")
        self.assertEqual([row.var.get() for row in a._publish_rows], ["安全护栏", "灰格地板"])
        self.assertEqual(len(self.box.calls), 2)
        for _, _, text in self.box.calls:
            self.assertIn("安全护栏（置信度 94%）", text)
            self.assertNotIn("灰格地板", text)
            self.assertNotIn("已售罄", text)
        self.ui.play_warning.assert_not_called()
        self.play.assert_not_called()
        self.publish_api.assert_not_called()

    def test_review_rechecks_list_after_dialog(self):
        a = self.app
        a._handle_result(self._result("未收录测试商品"))
        with mock.patch.object(self.root, "clipboard_clear") as clear, \
                mock.patch.object(self.box, "askyesno", side_effect=lambda *args, **kw:
                                  (a._handle_result(self._result("安全护栏")), True)[1]) as ask:
            a.copy_all()
            self.assertEqual(ask.call_args.kwargs["default"], "no")
            clear.assert_not_called()
            self.assertIn("清单已变化", a._status_var.get())
        with mock.patch.object(self.box, "askyesno", side_effect=lambda *args, **kw:
                               (a.catalog.add("未收录测试商品"), True)[1]):
            a.prepare_publish()
            self.assertEqual(a._page, "capture")
            self.assertIn("清单已变化", a._status_var.get())
        self.publish_api.assert_not_called()

    def test_v91_clean_publish_has_no_extra_prompt(self):
        a = self.app
        a._handle_result(self._scored_result(("安全护栏", 0.95), ("白色贝雷帽", 0.99)))
        a.prepare_publish()
        a._star_var.set("AB12CD34")
        self.box.answer = False
        self.publish_api.return_value = PublishResult(True, "ok", [], 2)
        a.start_publish()
        self.assertTrue(self._pump_until(lambda: not a._publish_in_flight))
        self.publish_api.assert_called_once()
        self.assertFalse(self.box.calls)

    def test_v91_combined_warning_and_cancel(self):
        a = self.app
        a._handle_result(self._scored_result(("安全护栏", .99), ("白色", .99),
                         ("贝雷帽", .91), ("未知的新商品", .99)))
        a.toggle_check()
        a.prepare_publish()
        self.assertEqual(len(self.box.calls), 1)
        self.assertEqual(self.box.calls[0][1], "去上架前确认")
        self.assertIn("疑似拆分", self.box.calls[0][2])
        self.box.calls.clear()
        a._star_var.set("AB12CD34")
        self.box.answer = False
        a.start_publish()
        self.assertEqual(len(self.box.calls), 1)
        msg = self.box.calls[0][2]
        for text in ("共 4 件，其中 3 件", "偏短", "词库外", "疑似拆分", "白色贝雷帽", "91%", "未知的新商品"):
            self.assertIn(text, msg)
        self.assertNotIn("安全护栏", msg)
        self.assertFalse(self.client_token_path.exists())
        self.publish_api.assert_not_called()
        self.assertEqual(len(a.items), 4)
        self.box.answer = True
        self.publish_api.return_value = PublishResult(True, "ok", [], 4)
        a.start_publish()
        self.assertTrue(self._pump_until(lambda: not a._publish_in_flight))
        self.assertEqual(self.publish_api.call_args.args[0], ["安全护栏", "白色", "贝雷帽", "未知的新商品"])
        self.assertEqual(len(self.box.calls), 2)

    def test_v91_short_known_and_changed_list(self):
        a = self.app
        a.catalog.add("小椅")
        a._handle_result(self._result("小椅"))
        a._star_var.set("AB12CD34")
        self.assertEqual(a._publish_warnings(), ["· 小椅（偏短）"])
        with mock.patch.object(self.box, "askyesno",
                               side_effect=lambda *args, **kw: (a._handle_result(self._result("安全护栏")), True)[1]) as ask:
            a.start_publish()
            self.assertEqual(ask.call_args.kwargs["default"], "no")
        self.publish_api.assert_not_called()
        self.assertIn("清单已变化", a._publish_msg_var.get())

    def test_manual_updates_only_from_settings(self):
        from shopnote import updates
        with mock.patch.object(updates, "check", return_value=None) as check:
            self.app.open_settings()
            dlg = self.app._settings_dialog
            self.root.update()
            check.assert_not_called()
            self.assertEqual(dlg.update_button["text"], "检查更新")
            dlg.update_button._command()
            dlg.update_button._command()
            self.assertTrue(self._pump_until(lambda: not dlg._update_busy))
            check.assert_called_once()
            self.assertEqual(dlg.update_button["text"], "已是最新版")
            dlg.close()

    def test_loading_hint_only_for_fresh_engine(self):
        bundle = self.settings_path.parent
        for prepared in (False, True):
            if prepared:
                (bundle / "engine").mkdir()
                (bundle / "engine/ready").touch()
            with mock.patch.object(config, "SINGLE", True), mock.patch(
                    "shopnote.installation.bundle", return_value=bundle):
                root = tk.Tk()
                root.withdraw()
                other = self.ui.ShopNoteApp(root, settings_path=self.settings_path,
                                            presets_path=self.presets_path,
                                            client_token_path=self.client_token_path,
                                            published_path=self.published_path)
                try:
                    self.assertEqual("首次使用需要加载" in other._status_var.get(), not prepared)
                finally:
                    other._on_close()

    def test_first_run_progress_and_manual_add(self):
        a = self.app
        with mock.patch.object(config, "SINGLE", True), mock.patch("shopnote.installation.confirm_start"):
            a._handle_ocr_event("progress", ("准备识别环境", 36))
            self.assertFalse(a._capture_btn._enabled)
            self.assertEqual(a._capture_btn._loading, 36)
            a._add_manual()
            self.assertIsNotNone(a._manual_field)
            a._handle_ocr_event("ready", None)
            self.assertTrue(a._capture_btn._enabled)
            self.assertIsNone(a._capture_btn._loading)

    def test_v91_settings_version_and_private_errors(self):
        a = self.app
        a.open_settings()
        self.assertTrue(self._text_widgets(a._settings_dialog._win,
                        f"小站速记 v{config.APP_VERSION}   ·   设置保存在本机"))
        a._settings_dialog.close()
        with self.assertLogs("shopnote.ui", "WARNING") as logs:
            a._handle_publish_result(PublishResult(False, "secret-account", status=400))
        self.assertNotIn("secret-account", str(logs.output))
        self.assertIn("400", str(logs.output))

    def test_low_confidence_prompt_before_publish(self) -> None:
        self.app._handle_result(
            self._scored_result(("安全护栏", 0.99), ("低置信商品", 0.94))
        )
        self.app.prepare_publish()
        self.app._star_var.set("AB12CD34")

        self.box.answer = False
        self.app.start_publish()
        self.publish_api.assert_not_called()
        self.assertFalse(self.app._publish_in_flight)
        self.assertIn("已取消上架", self.app._publish_msg_var.get())
        asks = [call for call in self.box.calls if call[0] == "ask"]
        self.assertEqual(asks[-1][1], "上架前确认")
        self.assertIn("低置信商品", asks[-1][2])
        self.assertIn("94%", asks[-1][2])
        self.assertIn("确认这些商品都在售吗？", asks[-1][2])
        self.assertNotIn("安全护栏", asks[-1][2])

        self.box.answer = True
        self.publish_api.return_value = PublishResult(True, "成功发布 2 件", [], 2)
        self.app.start_publish()
        self.assertTrue(
            self._pump_until(
                lambda: self.publish_api.called and not self.app._publish_in_flight
            )
        )
        self.publish_api.assert_called_once()
        self.assertIn(
            "上架前确认",
            [call[1] for call in self.box.calls if call[0] == "ask"],
        )

    def test_publish_all_digit_code_anonymous_failure_reenables_button(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self.app._star_var.set("12345678")
        self.publish_api.return_value = PublishResult(
            False, "今天的商品数量已达上限", [], 0, 400
        )
        self.app.start_publish()
        self.assertEqual(self._button_text(self.app._publish_btn), "正在发布…")
        self.assertFalse(self.app._publish_btn._enabled)
        self.assertTrue(
            self._pump_until(
                lambda: self.publish_api.called and not self.app._publish_in_flight
            )
        )
        names, fields, _token = self.publish_api.call_args.args
        self.assertEqual(names, ["星愿水晶"])
        self.assertEqual(fields, PublishFields(star_code="12345678", uid="", nickname=""))
        self.assertEqual(
            self.app._publish_msg_var.get(), "发布失败：今天的商品数量已达上限"
        )
        self.assertTrue(self.app._publish_btn._enabled)
        self.assertEqual(self.app._page, "publish")

    def test_publish_list_syncs_edits_deletes_and_clear(self) -> None:
        self.app._handle_result(self._result("星愿水晶", "小星"))
        self.app.prepare_publish()
        self.root.update_idletasks()
        row = self.app._publish_rows[1]
        row.var.set(" 小星  改名 ")
        row._commit()
        self.root.update_idletasks()
        self.assertEqual(self.app.items[1]["text"], "小星改名")

        self.app._handle_result(self._result("云朵面包"))
        self._pump(0.1)
        self.assertEqual(
            [item["text"] for item in self.app.items], ["星愿水晶", "小星改名", "云朵面包"]
        )
        self.assertEqual(
            [row.item["text"] for row in self.app._publish_rows],
            ["星愿水晶", "小星改名", "云朵面包"],
        )
        self.assertEqual(self.app._publish_count_label.cget("text"), "共 3 件")

        self.app.delete_item(self.app.items[1])
        self._pump(0.1)
        self.assertEqual(
            [row.item["text"] for row in self.app._publish_rows], ["星愿水晶", "云朵面包"]
        )
        self.assertEqual(self.app._publish_count_label.cget("text"), "共 2 件")

        self.app.clear_items()
        self._pump(0.1)
        self.assertEqual(self.app.items, [])
        self.assertEqual(self.app._publish_rows, [])
        self.assertEqual(self.app._publish_count_label.cget("text"), "共 0 件")
        self.assertEqual(
            self.app._publish_canvas.itemcget(self.app._publish_empty_id, "state"),
            "normal",
        )
        self.assertEqual(self._button_text(self.app._publish_btn), "上架至星光小站")
        self.assertFalse(self.app._publish_btn._enabled)

    def test_rounded_entry_is_aligned_and_typing_works(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        for field in (self.app._star_field, self.app._uid_field, self.app._nickname_field):
            entry = field.entry
            field_top = field.winfo_rooty()
            entry_top = entry.winfo_rooty()
            self.assertGreaterEqual(entry_top, field_top)
            self.assertLessEqual(entry_top + entry.winfo_height(), field_top + field.winfo_height())
            self.assertGreaterEqual(entry.winfo_rootx(), field.winfo_rootx())
            self.assertLessEqual(
                entry.winfo_rootx() + entry.winfo_width(),
                field.winfo_rootx() + field.winfo_width(),
            )

        uid_entry = self.app._uid_entry
        uid_entry.focus_force()
        self.root.update()
        uid_entry.event_generate("<KeyPress>", keysym="1")
        self.root.update()
        self.assertEqual(self.app._uid_var.get(), "1")
        self.assertFalse(self.app._uid_field.placeholder_visible)
        uid_entry.event_generate("<KeyPress>", keysym="BackSpace")
        self.root.update()
        self.assertEqual(self.app._uid_var.get(), "")
        self.assertTrue(self.app._uid_field.placeholder_visible)

    def test_rounded_entry_context_menu_labels_and_paste_variants(self) -> None:
        expected = ["剪切", "复制", "粘贴", "全选", "清空"]
        self.assertFalse(hasattr(self.app._star_field, "paste_clipboard_cleaned"))
        for field in (
            self.app._star_field,
            self.app._uid_field,
            self.app._nickname_field,
        ):
            menu = field._build_context_menu()
            try:
                self.assertIsInstance(menu, self.ui.RoundedContextMenu)
                self.assertIsInstance(menu, tk.Toplevel)
                self.assertEqual(menu.labels, expected)
                self.assertNotIn("粘贴并清理空白", menu.labels)
                self.assertGreater(menu._radius, 0)
                self.assertIsNotNone(menu._panel_photo)
                self.assertIsNotNone(menu._hover_photo)
            finally:
                menu.close()
            for widget in (field, field.entry, field.placeholder_label):
                self.assertTrue(widget.bind("<Button-3>"))
            for sequence in ("<Control-v>", "<Control-V>", "<BackSpace>", "<Delete>"):
                self.assertEqual(field.entry.bind(sequence), "")
            self.assertFalse(hasattr(field, "paste_clipboard_cleaned"))

        with mock.patch.object(
            self.app._uid_entry, "clipboard_get", return_value="123 456\n7890123"
        ):
            self.assertTrue(self.app._uid_field.paste_clipboard())
        self.assertEqual(self.app._uid_var.get(), "123 456\n7890123")

        with mock.patch.object(
            self.app._star_entry, "clipboard_get", return_value=" ab12 cd34 "
        ):
            self.assertTrue(self.app._star_field.paste_clipboard())
        self.assertEqual(self.app._star_var.get(), " AB12 CD34 ")

        nickname_field = self.app._nickname_field
        nickname_entry = self.app._nickname_entry
        with mock.patch.object(
            nickname_entry, "clipboard_get", return_value="测试 昵称"
        ):
            self.assertTrue(nickname_field.paste_clipboard())
        self.assertEqual(self.app._nickname_var.get(), "测试 昵称")

        nickname_entry.selection_range(0, 2)
        with mock.patch.object(nickname_entry, "clipboard_get", return_value="新名"):
            self.assertTrue(nickname_field.paste_clipboard())
        self.assertEqual(self.app._nickname_var.get(), "新名 昵称")

        nickname_entry.selection_range(0, 2)
        clipboard_clear = mock.Mock()
        clipboard_append = mock.Mock()
        with mock.patch.object(
            nickname_entry, "clipboard_clear", clipboard_clear
        ), mock.patch.object(nickname_entry, "clipboard_append", clipboard_append):
            nickname_field.copy_selection()
        clipboard_clear.assert_called_once_with()
        clipboard_append.assert_called_once_with("新名")
        clipboard_clear.reset_mock()
        clipboard_append.reset_mock()
        with mock.patch.object(
            nickname_entry, "clipboard_clear", clipboard_clear
        ), mock.patch.object(nickname_entry, "clipboard_append", clipboard_append):
            nickname_field.cut_selection()
        clipboard_append.assert_called_once_with("新名")
        self.assertEqual(self.app._nickname_var.get(), " 昵称")

        self.app._uid_field.clear_text()
        self.assertEqual(self.app._uid_var.get(), "")

    def test_right_click_opens_rounded_menu_and_paste_works(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        field = self.app._uid_field
        entry = self.app._uid_entry
        self.addCleanup(self.ui.RoundedContextMenu.close_active, refocus=False)
        self.focus_window.reset_mock()
        field.event_generate(
            "<Button-3>",
            x=max(5, field.winfo_width() // 2),
            y=max(5, field.winfo_height() // 2),
        )
        self.root.update()
        menu = field.context_menu
        self.assertIsInstance(menu, self.ui.RoundedContextMenu)
        self.assertTrue(menu.winfo_ismapped())
        self.assertEqual(menu.labels, ["剪切", "复制", "粘贴", "全选", "清空"])
        self.assertEqual(menu.cget("bg"), config.COLOR_BG)
        self.assertGreater(menu._radius, 0)
        paste_box = next(box for label, _callback, box in menu._layout if label == "粘贴")
        click_x = (paste_box[0] + paste_box[2]) // 2
        click_y = (paste_box[1] + paste_box[3]) // 2
        with mock.patch.object(entry, "clipboard_get", return_value="123 456"):
            menu.canvas.event_generate("<Motion>", x=click_x, y=click_y)
            menu.canvas.event_generate("<Button-1>", x=click_x, y=click_y)
            self.root.update()
        self.assertEqual(self.app._uid_var.get(), "123 456")
        self.assertIsNone(field.context_menu)
        self.assertIs(self.root.focus_get(), entry)
        entry_hwnd = int(entry.winfo_id())
        self.assertTrue(
            any(
                call.args and call.args[0] == entry_hwnd
                for call in self.focus_window.call_args_list
            )
        )

        field.event_generate(
            "<Button-3>",
            x=max(5, field.winfo_width() // 2),
            y=max(5, field.winfo_height() // 2),
        )
        self.root.update()
        menu = field.context_menu
        self.assertIsInstance(menu, self.ui.RoundedContextMenu)
        self.assertIsNotNone(menu)
        self.root.event_generate("<Button-1>", x=5, y=5)
        self.root.update()
        self.assertIsNone(field.context_menu)

    def test_backspace_uses_default_tk_binding(self) -> None:
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        uid_entry = self.app._uid_entry
        uid_entry.focus_force()
        self.root.update()
        self.app._uid_var.set("123 456")
        uid_entry.icursor("end")
        self.root.update()
        uid_entry.event_generate("<BackSpace>")
        self.root.update()
        self.assertEqual(self.app._uid_var.get(), "123 45")

    def test_publish_entries_are_in_main_window_and_use_tk_controls(self) -> None:
        self.assertFalse(self.root.overrideredirect())
        for field in (
            self.app._star_field,
            self.app._uid_field,
            self.app._nickname_field,
        ):
            self.assertIs(field.winfo_toplevel(), self.root)
            self.assertIs(field.entry.winfo_toplevel(), self.root)
            self.assertIsInstance(field.entry, tk.Entry)
            for sequence in ("<Control-v>", "<Control-V>", "<BackSpace>", "<Delete>"):
                self.assertEqual(field.entry.bind(sequence), "")

    def test_focus_entry_sets_entry_native_focus_without_focus_loop(self) -> None:
        winapi = self.ui.winapi
        self.assertFalse(hasattr(winapi, "suspend_ime"))
        self.assertFalse(hasattr(winapi, "resume_ime"))
        self.assertFalse(hasattr(self.app, "_sync_ime_state"))
        self.root.geometry("520x690+100+100")
        try:
            self.root.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        self.root.deiconify()
        self.root.update()
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.15)

        self.focus_window.reset_mock()
        self.position_ime.reset_mock()
        field_hwnds = []
        for field in (
            self.app._star_field,
            self.app._uid_field,
            self.app._nickname_field,
        ):
            self.assertFalse(hasattr(field, "_native_focus_after"))
            self.assertFalse(hasattr(field, "_schedule_native_focus"))
            self.assertFalse(hasattr(field, "_ensure_native_focus"))
            field.focus_entry()
            self.root.update()
            self.assertIs(self.root.focus_get(), field.entry)
            field_hwnd = int(field.entry.winfo_id())
            field_hwnds.append(field_hwnd)
            self.assertTrue(
                any(
                    call.args and call.args[0] == field_hwnd
                    for call in self.focus_window.call_args_list
                )
            )
        self._pump(0.12)
        for hwnd in field_hwnds:
            self.assertTrue(
                any(
                    call.args and call.args[0] == hwnd
                    for call in self.position_ime.call_args_list
                )
            )

        self.focus_window.reset_mock()
        self.app._star_var.set("ABC")
        self.app.start_publish()
        self.root.update()
        star_hwnd = int(self.app._star_entry.winfo_id())
        self.assertTrue(
            any(
                call.args and call.args[0] == star_hwnd
                for call in self.focus_window.call_args_list
            )
        )

        self.focus_window.reset_mock()
        self.app._show_page("capture")
        self.root.update()
        self.app.prepare_publish()
        self._pump(0.1)
        self.assertTrue(
            any(
                call.args and call.args[0] == star_hwnd
                for call in self.focus_window.call_args_list
            )
        )

    def test_mouse_focus_from_placeholder_and_frame_uses_tk_focus(self) -> None:
        self.app._handle_result(self._result("星愿水晶"))
        self.app.prepare_publish()
        self._pump(0.05)
        field = self.app._uid_field
        self.focus_window.reset_mock()
        with mock.patch.object(field.entry, "focus_force") as focus_force, mock.patch.object(
            field.entry, "focus_set"
        ) as focus_set:
            self.assertEqual(field._on_placeholder_click(mock.Mock()), "break")
            self.assertEqual(field._on_click(mock.Mock()), "break")
        focus_force.assert_not_called()
        self.assertEqual(focus_set.call_count, 2)
        self.focus_window.assert_not_called()


if __name__ == "__main__":
    unittest.main()
