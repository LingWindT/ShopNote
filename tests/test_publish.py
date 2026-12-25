"""上架功能的离线测试：账号字段、预设、当日记录和小站客户端（全部 mock 网络）。"""

from __future__ import annotations

import io
import json
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from shopnote import config
from shopnote.publish import (
    BEIJING_TZ,
    ClientTokenStore,
    PresetStore,
    PublishFields,
    PublishedStore,
    ValidationError,
    beijing_store_day,
    validate_fields,
    validate_shelf,
)
from shopnote.shop_api import PublishResult, publish_items, publish_shelf, unpublish

from tests.test_features import WorkspaceTempDir


def setUpModule():
    # 即使某个用例漏掉接口 mock，真实 HTTP(S) 连接也必须在发送前被拦截。
    guard = mock.patch("socket.create_connection", side_effect=AssertionError("离线测试禁止联网"))
    guard.start()
    unittest.addModuleCleanup(guard.stop)


class UnpublishTests(unittest.TestCase):
    item = {"id": "a-b", "itemName": "商品", "ownerToken": "private-value"}

    @mock.patch("shopnote.shop_api.urllib.request.urlopen")
    def test_routes_and_body(self, send):
        for shelf, route in [(False, "shop/items/a-b/close"), (True, "consignment/items/a-b/delete")]:
            url = config.SHOP_API_BASE + "/api/shop/" + route
            response = FakeResponse(b'{"success":true}')
            response.geturl = lambda: url
            send.return_value = response
            self.assertTrue(unpublish(self.item, shelf=shelf)[0])
            req = send.call_args.args[0]
            self.assertEqual(req.full_url, url)
            self.assertEqual(req.method, "POST")
            self.assertEqual(json.loads(req.data), {"ownerToken": "private-value"})

    @mock.patch("shopnote.shop_api.urllib.request.urlopen")
    def test_bad_record_no_request(self, send):
        for bad in ({"id": "../abc"}, {"ownerToken": ""}, {"itemName": ""}):
            self.assertFalse(unpublish({**self.item, **bad}, shelf=False)[0])
        send.assert_not_called()

    @mock.patch("shopnote.shop_api.urllib.request.urlopen")
    def test_unknown_and_errors_no_retry_or_token_echo(self, send):
        for body in (b'{"success":"false"}', b'{"success":false,"message":"private-value"}', b'bad'):
            resp = FakeResponse(body)
            resp.geturl = lambda: config.SHOP_API_BASE + "/api/shop/shop/items/a-b/close"
            send.return_value = resp
            ok, message = unpublish(self.item, shelf=False)
            self.assertFalse(ok)
            self.assertNotIn("private-value", message)
        send.side_effect = [TimeoutError(), urllib.error.HTTPError("mock", 403, "", {}, io.BytesIO())]
        for _ in range(2):
            self.assertFalse(unpublish(self.item, shelf=False)[0])
        self.assertEqual(send.call_count, 5)


class FakeResponse:
    def __init__(self, raw: bytes, status: int = 200) -> None:
        self.raw = raw
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, _limit: int = -1) -> bytes:
        return self.raw


class ValidationTests(unittest.TestCase):
    def test_valid_fields_are_normalized(self) -> None:
        fields = validate_fields(" ab12cd34 ", " 123456789 ", " 测试昵称 ")
        self.assertEqual(fields, PublishFields("AB12CD34", "123456789", "测试昵称"))
        self.assertEqual(validate_fields("12345678", "", ""), PublishFields("12345678"))
        self.assertEqual(validate_fields("ABCD1234"), PublishFields("ABCD1234"))

    def test_invalid_star_code_or_uid(self) -> None:
        for star in ("ABCDEFGH", "ABC1234", "ABC123456", "AB12CD3!", "", "ab12cd3"):
            with self.subTest(star=star):
                with self.assertRaises(ValidationError):
                    validate_fields(star)
        with self.assertRaisesRegex(ValidationError, "不能全是字母"):
            validate_fields("ABCDEFGH")
        for uid in ("123", "1234567890", "123456789x", "abcdefghi", "1234567890123"):
            with self.subTest(uid=uid):
                with self.assertRaises(ValidationError):
                    validate_fields("AB12CD34", uid)


class StoreDayTests(unittest.TestCase):
    def test_store_day_switches_at_six_beijing_time(self) -> None:
        self.assertEqual(
            beijing_store_day(datetime(2026, 12, 20, 5, 59, 59, tzinfo=BEIJING_TZ)),
            "2026-12-19",
        )
        self.assertEqual(
            beijing_store_day(datetime(2026, 12, 20, 6, 0, 0, tzinfo=BEIJING_TZ)),
            "2026-12-20",
        )
        self.assertEqual(
            beijing_store_day(datetime(2026, 12, 19, 22, 0, tzinfo=timezone.utc)),
            "2026-12-20",
        )
        self.assertEqual(
            beijing_store_day(datetime(2026, 12, 20, 5, 0)), "2026-12-19"
        )


class PresetAndTokenTests(unittest.TestCase):
    def test_presets_order_dedupe_limit_and_persist(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "presets.json"
            first = PublishFields("AB12CD34", "123456789", "甲")
            second = PublishFields("12345678", "", "")
            third = PublishFields("ABCD1234", "", "丙")
            store = PresetStore(path, limit=2)
            self.assertTrue(store.add(first))
            self.assertFalse(store.add(first))
            self.assertTrue(store.add(second))
            self.assertTrue(store.add(third))
            self.assertEqual(store.presets, [third, second])
            store.save()
            self.assertEqual(PresetStore(path, limit=2).presets, [third, second])

            path.write_text(
                json.dumps(
                    [
                        {"star_code": "AB12CD34", "uid": "123456789", "nickname": "甲"},
                        {"star_code": "ABCDEFGH", "uid": "", "nickname": "坏"},
                        {"star_code": "12345678", "uid": "", "nickname": "乙"},
                    ],
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.assertEqual(
                PresetStore(path, limit=2).presets,
                [
                    PublishFields("AB12CD34", "123456789", "甲"),
                    PublishFields("12345678", "", "乙"),
                ],
            )

    def test_client_token_is_generated_persisted_and_reused(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "client.json"
            store = ClientTokenStore(path)
            token = store.get()
            self.assertEqual(len(token), 36)
            self.assertEqual(token.count("-"), 4)
            self.assertEqual(store.get(), token)
            self.assertEqual(ClientTokenStore(path).get(), token)
            self.assertTrue(path.exists())


class PublishedStoreTests(unittest.TestCase):
    def test_today_items_are_saved_and_old_day_is_discarded(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "published.json"
            store = PublishedStore(path, day="2026-12-20")
            items = [
                {"id": 1, "itemName": "星愿水晶", "ownerToken": "own-1"},
                {"id": "2", "itemName": "星愿木", "ownerToken": ""},
                {"id": "", "itemName": "", "ownerToken": ""},
                "bad",
            ]
            # add() 会按真实店铺日清理旧记录；测试冻结到约定的店铺日。
            with mock.patch("shopnote.publish.beijing_store_day", return_value="2026-12-20"):
                self.assertEqual(store.add(items), 2)
            store.save()
            self.assertEqual(
                PublishedStore(path, day="2026-12-20").items,
                [
                    {"id": "1", "itemName": "星愿水晶", "ownerToken": "own-1"},
                    {"id": "2", "itemName": "星愿木", "ownerToken": ""},
                ],
            )
            other_day = PublishedStore(path, day="2026-12-21")
            self.assertEqual(other_day.items, [])
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(saved["store_day"], "2026-12-21")
            self.assertEqual(saved["items"], [])

    def test_ensure_today_clears_at_six_am(self) -> None:
        with WorkspaceTempDir() as tmp:
            path = Path(tmp) / "published.json"
            store = PublishedStore(path, day="2026-12-19")
            # 直接写入合成日期，避免 add() 按真实当前时间自动切到今天的店铺日。
            store.items = [{"id": "1", "itemName": "星愿水晶", "ownerToken": "own-1"}]
            store.save()
            before = datetime(2026, 12, 20, 5, 59, tzinfo=BEIJING_TZ)
            self.assertFalse(store.ensure_today(before))
            self.assertEqual(len(store.items), 1)
            after = datetime(2026, 12, 20, 6, 0, tzinfo=BEIJING_TZ)
            self.assertTrue(store.ensure_today(after))
            self.assertEqual(store.items, [])
            self.assertEqual(store.store_day, "2026-12-20")
            self.assertEqual(
                json.loads(path.read_text(encoding="utf-8"))["store_day"], "2026-12-20"
            )


class ShelfTests(unittest.TestCase):
    def test_payload(self):
        fields = validate_fields("AB12CD34", "123456789", "小星")
        items = validate_shelf([(" 牛奶 ", "99", ""), ("苹果", "1", "250"), ("", "1", "")], fields)
        response = FakeResponse(b'{"success":true,"data":{"count":2}}')
        with mock.patch("shopnote.shop_api.urllib.request.urlopen", return_value=response) as post:
            result = publish_shelf(items, fields, "test-token")
        self.assertEqual(result.count, 2)
        req = post.call_args.args[0]
        self.assertEqual(req.full_url, config.SHOP_API_BASE + "/api/shop/consignment/items/batch")
        body = json.loads(req.data)
        self.assertEqual(body["authorClientToken"], "test-token")
        self.assertEqual(body["items"][0], {
            "itemName": "牛奶", "itemCount": 99, "notes": "", "starCode": "AB12CD34",
            "authorUid": "123456789", "authorName": "小星",
        })
        self.assertEqual(body["items"][1]["sellerPrice"], "250")

    def test_invalid_rows(self):
        for row in [("", "2", ""), ("", "1", "10"), ("鱼", "0", ""), ("鱼", "100", ""),
                    ("鱼", "", ""), ("鱼", "2", "0"), ("鱼", "2", "1.1"), ("鱼", "2", "100000000"),
                    ("星" * 16, "1", ""), (" 苹果 ", "1", "")]:
            with self.subTest(row=row), self.assertRaises(ValidationError):
                validate_shelf([("苹果", "1", ""), row], PublishFields("AB12CD34"))


class ShopApiTests(unittest.TestCase):
    def test_success_request_payload_cookie_and_result(self) -> None:
        fields = PublishFields("AB12CD34", "123456789", "测试昵称")
        body = {
            "success": True,
            "message": "成功发布 2 件",
            "data": {
                "count": 2,
                "items": [
                    {"id": 1, "itemName": "星愿水晶", "ownerToken": "own-1"},
                    {"id": "2", "itemName": "月光花种", "ownerToken": "own-2"},
                ],
            },
        }
        with (
            mock.patch(
                "shopnote.shop_api.urllib.request.urlopen",
                return_value=FakeResponse(json.dumps(body).encode("utf-8")),
            ) as opened,
            self.assertLogs("shopnote.shop_api", level="INFO") as logs,
        ):
            result = publish_items(
                ["星愿水晶", "月光花种", "  "],
                fields,
                "client-token-123",
                cookie="sl-session=secret",
                timeout=3.5,
                url="https://example.test/batch",
            )
        self.assertEqual(
            result,
            PublishResult(
                True,
                "成功发布 2 件",
                [
                    {"id": "1", "itemName": "星愿水晶", "ownerToken": "own-1"},
                    {"id": "2", "itemName": "月光花种", "ownerToken": "own-2"},
                ],
                2,
                200,
            ),
        )
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, "https://example.test/batch")
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(opened.call_args.kwargs["timeout"], 3.5)
        headers = {key.lower(): value for key, value in request.header_items()}
        self.assertIn("application/json", headers["content-type"])
        self.assertEqual(headers["cookie"], "sl-session=secret")
        self.assertEqual(headers["user-agent"], f"ShopNote/{config.APP_VERSION}")
        payload = json.loads(request.data.decode("utf-8"))
        self.assertEqual(
            payload,
            {
                "starCode": "AB12CD34",
                "authorName": "测试昵称",
                "authorUid": "123456789",
                "itemNames": ["星愿水晶", "月光花种"],
                "authorClientToken": "client-token-123",
            },
        )
        text = "\n".join(logs.output)
        self.assertNotIn("secret", text)
        self.assertNotIn("client-token-123", text)
        self.assertNotIn("own-1", text)

    def test_count_falls_back_to_items_and_malformed_items_are_filtered(self) -> None:
        body = {
            "success": True,
            "data": {"items": [{"id": "1", "itemName": "星愿水晶"}, {"bad": "x"}, 3]},
        }
        with mock.patch(
            "shopnote.shop_api.urllib.request.urlopen",
            return_value=FakeResponse(json.dumps(body).encode("utf-8")),
        ):
            result = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertTrue(result.ok)
        self.assertEqual(result.count, 1)
        self.assertEqual(result.message, "发布成功")
        self.assertEqual(result.items, [{"id": "1", "itemName": "星愿水晶", "ownerToken": ""}])

    def test_http_error_uses_server_message(self) -> None:
        error_body = b'{"success":false,"message":"\xe4\xbb\x8a\xe5\xa4\xa9\xe7\x9a\x84\xe6\x95\xb0\xe9\x87\x8f\xe5\xb7\xb2\xe8\xbe\xbe\xe4\xb8\x8a\xe9\x99\x90"}'
        error = urllib.error.HTTPError(
            config.SHOP_BATCH_URL, 429, "Too Many Requests", None, io.BytesIO(error_body)
        )
        with mock.patch("shopnote.shop_api.urllib.request.urlopen", side_effect=error):
            result = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "今天的数量已达上限")
        self.assertEqual(result.status, 429)

    def test_network_timeout_and_connection_errors(self) -> None:
        with mock.patch(
            "shopnote.shop_api.urllib.request.urlopen",
            side_effect=urllib.error.URLError(TimeoutError("timed out")),
        ):
            timed_out = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertFalse(timed_out.ok)
        self.assertIn("请求超时", timed_out.message)
        with mock.patch(
            "shopnote.shop_api.urllib.request.urlopen",
            side_effect=urllib.error.URLError(ConnectionRefusedError("refused")),
        ):
            refused = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertFalse(refused.ok)
        self.assertIn("无法连接", refused.message)

    def test_invalid_json_and_unsuccessful_response(self) -> None:
        with mock.patch(
            "shopnote.shop_api.urllib.request.urlopen",
            return_value=FakeResponse(b"not json"),
        ):
            bad = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertFalse(bad.ok)
        self.assertEqual(bad.message, "小站返回内容无法解析")

        body = {"success": False, "message": "商品名不合法"}
        with mock.patch(
            "shopnote.shop_api.urllib.request.urlopen",
            return_value=FakeResponse(json.dumps(body).encode("utf-8"), status=400),
        ):
            failed = publish_items(["星愿水晶"], PublishFields("12345678"), "token")
        self.assertFalse(failed.ok)
        self.assertEqual(failed.message, "商品名不合法")
        self.assertEqual(failed.status, 400)

    def test_empty_names_do_not_make_a_request(self) -> None:
        with mock.patch("shopnote.shop_api.urllib.request.urlopen") as opened:
            result = publish_items(["", "  "], PublishFields("12345678"), "token")
        self.assertFalse(result.ok)
        self.assertEqual(result.message, "没有可发布的商品")
        opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
