"""星光小站 HTTP 客户端：商店和售卖架批量上架、单件下架。"""

from __future__ import annotations

import json
import logging
import re
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from . import config
from .publish import PublishFields, ShelfItem

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublishResult:
    ok: bool
    message: str
    items: list[dict] = field(default_factory=list)
    count: int = 0
    status: int | None = None


def _decode_json(raw: bytes) -> dict | None:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _server_message(body: dict | None, fallback: str) -> str:
    if isinstance(body, dict):
        message = body.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    return fallback


def _sanitize_items(raw_items: object) -> list[dict]:
    if not isinstance(raw_items, list):
        return []
    items: list[dict] = []
    for raw in raw_items:
        if not isinstance(raw, dict):
            continue
        item = {}
        for key in ("id", "itemName", "ownerToken"):
            value = raw.get(key, "")
            item[key] = value.strip() if isinstance(value, str) else ("" if value is None else str(value))
        if any(item.values()):
            items.append(item)
    return items


def publish_items(
    item_names: list[str],
    fields: PublishFields,
    client_token: str,
    *,
    cookie: str = "",
    timeout: float | None = None,
    url: str | None = None,
) -> PublishResult:
    """把小站商品名批量提交上架。

    不记录请求体、Cookie 或响应中的 ownerToken；网络错误和超时不会自动重试，
    以免用户看到网络失败后立即重复提交造成重复上架。``cookie`` 仅预留给第二
    阶段登录支持，本阶段不传入。
    """
    names = [str(name).strip() for name in item_names if str(name).strip()]
    if not names:
        return PublishResult(False, "没有可发布的商品", [], 0, None)

    payload = {
        "starCode": fields.star_code,
        "authorName": fields.nickname,
        "authorUid": fields.uid,
        "itemNames": names,
        "authorClientToken": client_token,
    }
    return _post_batch(url or config.SHOP_BATCH_URL, payload, cookie, timeout)


def publish_shelf(items: list[ShelfItem], fields: PublishFields, client_token: str) -> PublishResult:
    if not items:
        return PublishResult(False, "没有可寄售的商品")
    entries = []
    for item in items:
        entry = {
            "starCode": fields.star_code,
            "authorName": fields.nickname,
            "authorUid": fields.uid,
            "itemName": item.name,
            "itemCount": item.count,
            "notes": "",
        }
        if item.price is not None:
            entry["sellerPrice"] = str(item.price)
        entries.append(entry)
    payload = {"items": entries, "authorClientToken": client_token}
    return _post_batch(config.SHELF_BATCH_URL, payload, "", 60.0)


def _post_batch(url: str, payload: dict, cookie: str, timeout: float | None) -> PublishResult:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Accept": "application/json",
        "User-Agent": f"ShopNote/{config.APP_VERSION}",
    }
    if cookie:
        headers["Cookie"] = cookie

    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST"
    )
    logger.info("提交批量上架请求：%d 件商品", len(payload.get("itemNames") or payload.get("items", [])))
    try:
        with urllib.request.urlopen(
            request, timeout=timeout if timeout is not None else config.SHOP_PUBLISH_TIMEOUT
        ) as response:
            status = int(getattr(response, "status", 0) or 0)
            raw = response.read(2_000_000)
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        try:
            raw = exc.read(200_000)
        except OSError:
            raw = b""
        body = _decode_json(raw)
        fallback = f"小站返回错误（HTTP {status}）"
        return PublishResult(False, _server_message(body, fallback), [], 0, status)
    except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (TimeoutError, socket.timeout)) or isinstance(
            exc, (TimeoutError, socket.timeout)
        ):
            message = "请求超时。请先确认小站是否已收到，再决定是否重试"
        else:
            message = "无法连接到星光小站，请检查网络后重试"
        logger.warning("批量上架请求失败：%s", message)
        return PublishResult(False, message, [], 0, None)

    body = _decode_json(raw)
    if body is None:
        return PublishResult(False, "小站返回内容无法解析", [], 0, status)
    if not body.get("success"):
        return PublishResult(
            False, _server_message(body, "发布失败"), [], 0, status
        )

    data_obj = body.get("data")
    if not isinstance(data_obj, dict):
        data_obj = {}
    items = _sanitize_items(data_obj.get("items"))
    count_value = data_obj.get("count")
    try:
        count = int(count_value) if count_value is not None else len(items)
    except (TypeError, ValueError):
        count = len(items)
    message = _server_message(body, "发布成功")
    logger.info("批量上架完成：返回 %d 件", count)
    return PublishResult(True, message, items, count, status)


def can_unpublish(item: dict) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,128}", item.get("id", ""))
                and item.get("ownerToken", "").strip() and item.get("itemName", "").strip())


def unpublish(item: dict, *, shelf: bool) -> tuple[bool, str]:
    """只用该条商品的发布凭据。拒绝不确定的响应，不重试、不展示服务端原文。"""
    if not can_unpublish(item):
        return False, "缺少商品信息或发布凭据"
    route = "consignment" if shelf else "shop"
    action = "delete" if shelf else "close"
    url = f"{config.SHOP_API_BASE}/api/shop/{route}/items/{item['id']}/{action}"
    request = urllib.request.Request(
        url, method="POST", data=json.dumps({"ownerToken": item["ownerToken"]}).encode(),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": f"ShopNote/{config.APP_VERSION}"},
    )
    unknown = "下架结果未知，请先到小站核实，避免重复操作"
    try:
        with urllib.request.urlopen(request, timeout=config.SHOP_PUBLISH_TIMEOUT) as response:
            if response.geturl() != url or not 200 <= response.status < 300:
                return False, unknown
            body = _decode_json(response.read(200_000))
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            return False, "小站未授权，请检查发布凭据或到小站处理"
        if exc.code == 404:
            return False, "小站未找到这条记录，请到小站核实"
        return False, f"小站返回 HTTP {exc.code}，请核实商品状态"
    except (OSError, urllib.error.URLError):
        return False, unknown
    if body is None or type(body.get("success")) is not bool:
        return False, unknown
    if not body["success"]:
        return False, "小站未确认下架，请核实商品状态"
    return True, "已下架"
