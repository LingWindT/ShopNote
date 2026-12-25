"""离线词库、误识别和只读更新测试。"""

import json
import threading
from urllib.error import HTTPError
from pathlib import Path
import unittest
from unittest import mock

from shopnote.catalog import Catalog, fetch_catalog, key
from tests.test_features import WorkspaceTempDir


class CatalogTests(unittest.TestCase):
    def setUp(self):
        scratch = WorkspaceTempDir()
        self.path = Path(scratch.__enter__()) / "catalog.json"
        self.addCleanup(scratch.__exit__, None, None, None)
        guard = mock.patch("socket.create_connection", side_effect=AssertionError("测试禁止联网"))
        guard.start()
        self.addCleanup(guard.stop)

    def test_every_builtin_exact_match_is_silent(self):
        c = Catalog(self.path)
        self.assertEqual(len(c.names), 870)
        for name in c.names.values():
            self.assertFalse(c.unknown(name))
            self.assertEqual(c.suggest(name), [])
        self.assertFalse(c.unknown("禾夏创想礼盒· 一"))
        self.assertEqual(c.suggest("白色贝雷冒"), ["白色贝雷帽"])

    def test_all_builtin_two_part_splits(self):
        c = Catalog(self.path)
        for name in c.names.values():
            for pos in range(1, len(name)):
                a, b = name[:pos], name[pos:]
                rows = [dict(id=1, text=a, batch="one", position=0),
                        dict(id=2, text=b, batch="one", position=1)]
                actual = c.merges(rows)
                if c.unknown(a) and c.unknown(b):
                    self.assertEqual(actual[1], (name, 2))
                else:
                    self.assertFalse(actual)

    def test_prefix_is_not_an_instruction_to_replace(self):
        c = Catalog(self.path, ["青年长裤", "青年短裤", "青年衬衣", "青年"])
        self.assertEqual(c.suggest("青年"), [])
        self.assertEqual(set(c.suggest("青年上裤")), {"青年长裤", "青年短裤"})
        self.assertEqual(c.suggest("未知新商品"), [])
        self.assertTrue(c.add("青年上裤"))
        self.assertEqual(c.suggest("青年上裤"), [])
        self.assertFalse(c.add("青年 上裤"))
        self.assertTrue(Catalog(self.path).remove("青年上裤"))

    def test_merge_requires_two_unknown_adjacent_parts(self):
        c = Catalog(self.path, ["白色贝雷帽", "白色", "红色贝雷帽"])
        items = [dict(id=1, text="白色", batch="a", position=0),
                 dict(id=2, text="贝雷帽", batch="a", position=1)]
        self.assertEqual(c.merges(items), {})
        items[0]["text"] = "红色"
        self.assertEqual(c.merges(items)[1], ("红色贝雷帽", 2))
        items[1]["position"] = 2
        self.assertFalse(c.merges(items))
        items[1].update(position=1, batch="b")
        self.assertFalse(c.merges(items))

    def test_update_is_additive_and_does_not_persist_sellers(self):
        def response(page, name):
            obj = {"success": True, "data": {"pagination": {"page": page, "totalPages": 2},
                   "items": [{"item_name": name, "catalog_category": "家具", "catalog_price": 12,
                              "codes": ["PRIVATE"]}, {"item_name": "未核实的上架名"}]}}
            result = mock.MagicMock()
            result.__enter__.return_value.read.return_value = json.dumps(obj).encode()
            return result
        c = Catalog(self.path, ["原名称"])
        c.add("本地名称")
        with mock.patch("shopnote.catalog.urllib.request.urlopen",
                        side_effect=[response(1, "新商品甲"), response(2, "新商品乙")]) as request:
            self.assertEqual(c.update(fetch_catalog()), 2)
        for call in request.call_args_list:
            req = call.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertIsNone(req.data)
            self.assertNotIn("本地名称", req.full_url)
        self.assertNotIn("PRIVATE", self.path.read_text(encoding="utf8"))
        self.assertEqual(c.update(["新商品甲"]), 0)
        self.assertEqual(set(c.names), {"原名称", "本地名称", "新商品甲", "新商品乙"})
        before = self.path.read_bytes()
        with mock.patch("shopnote.catalog.urllib.request.urlopen",
                        side_effect=[response(1, "半途失败"), TimeoutError()]):
            with self.assertRaises(TimeoutError):
                c.update(fetch_catalog())
        self.assertEqual(self.path.read_bytes(), before)

    def test_update_persists_and_rejects_overlap(self):
        gate = Catalog(self.path).update_limit
        cancel = threading.Event()
        fetch = mock.Mock(return_value=["商品"])
        with mock.patch("shopnote.catalog.time.time", return_value=1000) as clock:
            with gate.lock:
                self.assertIn("正在更新", gate.run(fetch, cancel)[1])
            self.assertEqual(gate.run(fetch, cancel)[0], ["商品"])
            gate = Catalog(self.path).update_limit
            clock.return_value = 1599
            self.assertIn("1 秒", gate.run(fetch, cancel)[1])
            fetch.assert_called_once()
            clock.return_value = 1600
            self.assertEqual(gate.run(fetch, cancel)[0], ["商品"])

    def test_cancel_or_network_failure_cools_down(self):
        for fetch in [mock.Mock(return_value=None), mock.Mock(side_effect=TimeoutError())]:
            gate = Catalog(self.path).update_limit
            with mock.patch("shopnote.catalog.time.time", return_value=1000):
                self.assertIsNone(gate.run(fetch, threading.Event())[0])
                self.assertEqual(gate.until, 1060)
                self.assertIsNone(gate.run(fetch, threading.Event())[0])
                fetch.assert_called_once()
                gate.path.unlink()

    def test_retry_after_and_no_partial_update(self):
        for value, seconds in [("5", 900), ("1800", 1800), ("invalid", 900),
                               ("Thu, 01 Jan 1970 01:00:00 GMT", 2600)]:
            err = HTTPError("offline", 429, "test", {"Retry-After": value}, None)
            with mock.patch("shopnote.catalog.time.time", return_value=1000), \
                 mock.patch("shopnote.catalog.urllib.request.urlopen", side_effect=err) as request:
                gate = Catalog(self.path).update_limit
                self.assertIsNone(gate.run(fetch_catalog, threading.Event())[0])
                self.assertEqual(gate.until, 1000 + seconds)
                request.assert_called_once()
                gate.path.unlink()
                self.assertFalse(self.path.exists())

    def test_cancel_between_pages(self):
        cancel = mock.Mock()
        cancel.is_set.return_value = False
        cancel.wait.return_value = True
        with mock.patch("shopnote.catalog.urllib.request.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps({
                "success": True, "data": {"pagination": {"page": 1, "totalPages": 2},
                "items": [{"item_name": "未完成"}]}}).encode()
            self.assertIsNone(fetch_catalog(cancel))
            cancel.wait.assert_called_once_with(1.0)
            request.assert_called_once()

    def test_broken_local_file_is_not_overwritten(self):
        self.path.write_text("{")
        c = Catalog(self.path)
        self.assertIn(key("白色贝雷帽"), c.names)
        with self.assertRaises(OSError):
            c.add("新名字")
        self.assertEqual(self.path.read_text(), "{")
