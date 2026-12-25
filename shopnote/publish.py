"""上架功能：账号字段校验、预设、当日已上架记录和客户端标识。

小站每天北京时间 6:00 随游戏商店一起刷新，因此“已上架”记录只保留当前
店铺日（06:00 至次日 06:00）的数据；预设账号则一直保留。
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config


BEIJING_TZ = timezone(timedelta(hours=8))
_STAR_CODE_RE = re.compile(r"^[A-Z0-9]{8}$")
_UID_RE = re.compile(r"^\d{9}$")


class ValidationError(ValueError):
    """输入的上架账号字段不合法。"""


@dataclass(frozen=True)
class PublishFields:
    star_code: str
    uid: str = ""
    nickname: str = ""


def validate_fields(star_code: str, uid: str = "", nickname: str = "") -> PublishFields:
    """校验并规范化星空码、UID 和昵称。

    星空码必须是 8 位大写字母/数字且至少包含 1 位数字；全数字允许，全字母拒绝。
    UID 和昵称都可留空（匿名上架）；UID 非空时必须是 9 位数字。
    """
    star = ("" if star_code is None else str(star_code)).strip().upper()
    if not _STAR_CODE_RE.fullmatch(star):
        raise ValidationError("星空码需要是 8 位大写字母或数字")
    if not any(ch.isdigit() for ch in star):
        raise ValidationError("星空码不能全是字母，至少需要 1 位数字")

    clean_uid = ("" if uid is None else str(uid)).strip()
    if clean_uid and not _UID_RE.fullmatch(clean_uid):
        raise ValidationError("UID 需要是 9 位数字，留空则匿名上架")

    clean_nickname = ("" if nickname is None else str(nickname)).strip()
    return PublishFields(star_code=star, uid=clean_uid, nickname=clean_nickname)


def beijing_store_day(now: datetime | None = None) -> str:
    """返回北京时间当前“店铺日”（每天 06:00 切换）的 YYYY-MM-DD。"""
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        local = now.replace(tzinfo=BEIJING_TZ)
    else:
        local = now.astimezone(BEIJING_TZ)
    if local.hour < 6:
        local -= timedelta(days=1)
    return local.date().isoformat()


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class PresetStore:
    """保存用户手动添加的账号预设；下拉菜单里只展示星空码。"""

    def __init__(self, path: str | Path | None = None, limit: int | None = None) -> None:
        self.path = Path(path) if path is not None else Path(config.PRESETS_PATH)
        self.limit = max(1, int(limit if limit is not None else config.PRESET_LIMIT))
        self.presets: list[PublishFields] = []
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            self.presets = []
            return
        raw = data.get("presets") if isinstance(data, dict) else data
        if not isinstance(raw, list):
            self.presets = []
            return
        presets: list[PublishFields] = []
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            try:
                fields = validate_fields(
                    entry.get("star_code", ""), entry.get("uid", ""), entry.get("nickname", "")
                )
            except ValidationError:
                continue
            if fields in presets:
                continue
            presets.append(fields)
            if len(presets) >= self.limit:
                break
        self.presets = presets

    def save(self) -> None:
        _write_json(
            self.path,
            {"version": 1, "presets": [asdict(fields) for fields in self.presets[: self.limit]]},
        )

    def add(self, fields: PublishFields) -> bool:
        """把最近保存的预设放到最前面；返回是否发生了变化。"""
        if self.presets and self.presets[0] == fields:
            return False
        if fields in self.presets:
            self.presets.remove(fields)
        self.presets.insert(0, fields)
        del self.presets[self.limit :]
        return True

    def clear(self) -> None:
        self.presets = []


class ClientTokenStore:
    """为本机生成并持久化一个匿名客户端标识，供批量上架/后续通知使用。"""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else Path(config.CLIENT_TOKEN_PATH)
        self._token: str | None = None
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        token = data.get("client_token") if isinstance(data, dict) else None
        if isinstance(token, str) and token.strip():
            self._token = token.strip()

    def get(self) -> str:
        if self._token:
            return self._token
        token = str(uuid.uuid4())
        self._token = token
        try:
            _write_json(self.path, {"version": 1, "client_token": token})
        except OSError:
            # 写不进去也允许本次发布使用内存中的标识；下次启动会换新标识。
            pass
        return token


class PublishedStore:
    """保存当天通过小站成功上架的商品，店铺日按北京时间 06:00 切换。"""

    def __init__(self, path: str | Path | None = None, day: str | None = None) -> None:
        self.path = Path(path) if path is not None else Path(config.PUBLISHED_PATH)
        self.store_day = day or beijing_store_day()
        self.items: list[dict[str, str]] = []
        self.load()

    @staticmethod
    def _clean_item(raw: object) -> dict[str, str] | None:
        if not isinstance(raw, dict):
            return None
        item: dict[str, str] = {}
        for key in ("id", "itemName", "ownerToken"):
            value = raw.get(key, "")
            item[key] = value.strip() if isinstance(value, str) else ("" if value is None else str(value))
        suffix = raw.get("starSuffix")
        if isinstance(suffix, str) and re.fullmatch("[A-Z0-9]{4}", suffix):
            item["starSuffix"] = suffix
        if not any(item.get(k) for k in ("id", "itemName", "ownerToken")):
            return None
        return item

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            self.items = []
            return
        if not isinstance(data, dict):
            self.items = []
            return
        raw_items = data.get("items")
        if data.get("store_day") != self.store_day or not isinstance(raw_items, list):
            self.items = []
            if data.get("store_day") and data.get("store_day") != self.store_day:
                # 隔天数据直接丢弃，并清掉磁盘上的旧记录。
                try:
                    self.save()
                except OSError:
                    pass
            return
        self.items = [
            item
            for item in (self._clean_item(raw) for raw in raw_items)
            if item is not None
        ]

    def save(self) -> None:
        _write_json(
            self.path,
            {"version": 1, "store_day": self.store_day, "items": list(self.items)},
        )

    def ensure_today(self, now: datetime | None = None) -> bool:
        """跨过北京时间 06:00 或隔天时清空旧记录；返回是否清空过。"""
        day = beijing_store_day(now)
        if day == self.store_day:
            return False
        self.store_day = day
        self.items = []
        try:
            self.save()
        except OSError:
            pass
        return True

    def add(self, items: list[dict], star_code: str = "") -> int:
        self.ensure_today()
        added = 0
        for raw in items:
            item = self._clean_item(raw)
            if item is None:
                continue
            if _STAR_CODE_RE.fullmatch(star_code):
                item["starSuffix"] = star_code[-4:]
            self.items.append(item)
            added += 1
        return added

    def remove_closed(self, item: dict) -> None:
        """小站确认成功后，只移除同一发布 ID 的本地记录。"""
        if self.ensure_today() or not any(row is item for row in self.items):
            return
        self.items = [row for row in self.items if row["id"] != item["id"]]
        self.save()

    def clear(self) -> None:
        self.items = []


@dataclass(frozen=True)
class ShelfItem:
    name: str
    count: int
    price: int | None


def validate_shelf(rows: list[tuple[str, str, str]], fields: PublishFields) -> list[ShelfItem]:
    if len(fields.nickname) > 15:
        raise ValidationError("寄售昵称不能超过 15 字")
    items = []
    seen = set()
    for index, row in enumerate(rows, 1):
        name, count, price = (value.strip() for value in row)
        if not name and not price and count in ("", "1"):
            continue
        if not name or len(name) > 15:
            raise ValidationError(f"第 {index} 行请填写 1–15 字商品名")
        if name in seen:
            raise ValidationError(f"第 {index} 行商品重复，请合并数量或修改名称")
        if not re.fullmatch(r"[0-9]{1,2}", count) or int(count) < 1:
            raise ValidationError(f"第 {index} 行数量应为 1–99 的整数")
        if price and (not re.fullmatch(r"[0-9]{1,8}", price) or int(price) < 1):
            raise ValidationError(f"第 {index} 行价格应为 1–99999999 的整数，或留空")
        seen.add(name)
        items.append(ShelfItem(name, int(count), int(price) if price else None))
    if not items:
        raise ValidationError("请至少填写一件商品")
    if len(items) > 200:
        raise ValidationError("单次最多寄售 200 种商品")
    return items
