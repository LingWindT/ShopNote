"""本地商品词库。联网更新只读取公开商品名称，不接触账号或识别结果。"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import json
import math
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError
from pathlib import Path
import urllib.request

from . import config
from .extract import is_sold_out
from .publish import _write_json


def key(text: str) -> str:
    return "".join(text.split()).casefold()


def valid_name(name):
    return isinstance(name, str) and 1 <= len(name.strip()) <= 40 and name.isprintable()


_MAX_TIMESTAMP = 253402300799  # UTC 9999-12-31 23:59:59


class UpdateLimit:
    """只在手动更新时读写时间戳。一个应用中的所有词库窗口共用。"""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.until = 0

    def _defer(self, seconds):
        self.until = time.time() + seconds
        try:
            _write_json(self.path, {"next_update": self.until})
        except OSError:
            # 数据目录只读时，本次运行内仍限频。
            pass

    @staticmethod
    def _wait_text(seconds):
        seconds = math.ceil(seconds)
        return f"{seconds} 秒" if seconds <= 60 else f"{math.ceil(seconds / 60)} 分钟"

    def run(self, fetch, cancel):
        if not self.lock.acquire(blocking=False):
            return None, "商品列表正在更新，请稍后再试"
        try:
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                until = saved.get("next_update") if isinstance(saved, dict) else None
                if type(until) in (int, float) and 0 < until <= _MAX_TIMESTAMP:
                    self.until = max(self.until, until)
            except (OSError, ValueError):
                pass
            remaining = self.until - time.time()
            if remaining > 0:
                return None, f"请在 {self._wait_text(remaining)}后再更新，当前词库仍可用"
            if cancel.is_set():
                return None, ""
            self._defer(60)
            try:
                names = fetch(cancel)
            except HTTPError as error:
                delay = _retry_delay(error)
                error.close()
                self._defer(delay)
                if delay > 60:
                    return None, f"小站暂时限制访问，{self._wait_text(delay)}后再试"
                return None, "更新失败，1 分钟后可重试"
            except Exception:
                self._defer(60)
                return None, "更新失败，1 分钟后可重试，原有词库不变"
            if not names or cancel.is_set():
                self._defer(60)
                return None, "已停止更新，原有词库不变"
            self._defer(600)
            return names, ""
        finally:
            self.lock.release()


def _retry_delay(error):
    minimum = 900 if error.code == 429 else 60
    value = (error.headers or {}).get("Retry-After", "").strip()
    try:
        delay = int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp() - time.time()
        return max(minimum, min(_MAX_TIMESTAMP - math.ceil(time.time()), math.ceil(float(delay))))
    except (TypeError, ValueError, OverflowError, OSError):
        return minimum


class Catalog:
    def __init__(self, path: Path, builtin=None):
        self.path = path
        self.update_limit = UpdateLimit(path.with_name("catalog_update.json"))
        if builtin is None:
            try:
                builtin = (config.ROOT_DIR / "assets/catalog.txt").read_text(encoding="utf-8-sig").splitlines()
            except OSError:
                builtin = []
        self.builtin = {key(n): n.strip() for n in builtin if valid_name(n)}
        self.read_only = False
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(doc, dict) or doc.get("version") != 1:
                raise ValueError
            for field in ("site", "local"):
                if not isinstance(doc.get(field), list) or not all(map(valid_name, doc[field])):
                    raise ValueError
        except FileNotFoundError:
            doc = {}
        except (OSError, ValueError):
            doc = {}
            self.read_only = True
        self.site = {key(n): n for n in doc.get("site", [])}
        self.local = {key(n): n for n in doc.get("local", [])}
        self.suggest = lru_cache(maxsize=512)(self._suggest)
        self._index()

    def _index(self):
        self.suggest.cache_clear()
        self.names = self.local | self.site | self.builtin
        self.by_char = defaultdict(list)
        for k in self.names:
            for ch in set(k):
                self.by_char[ch].append(k)

    def _save(self, site, local):
        if self.read_only:
            raise OSError("无法读取原有用户词库")
        _write_json(self.path, {"version": 1, "site": list(site.values()), "local": list(local.values())})
        self.site, self.local = site, local
        self._index()

    def add(self, text):
        if not valid_name(text) or key(text) in self.names:
            return False
        self._save(self.site, self.local | {key(text): text.strip()})
        return True

    def remove(self, text):
        if key(text) not in self.local:
            return False
        updated = self.local.copy()
        del updated[key(text)]
        self._save(self.site, updated)
        return True

    def update(self, names):
        # 站点只展示当日有货的商品，因此只增补，不删除缺席条目。
        additions = {key(n): n for n in names if valid_name(n) and key(n) not in self.builtin}
        new = len(additions.keys() - self.names.keys())
        if additions.keys() - self.site.keys():
            self._save(additions | self.site, self.local)
        return new

    def unknown(self, text):
        return bool(text.strip() and not is_sold_out(text) and key(text) not in self.names)

    def merges(self, items):
        """只考虑同一次识别中原本相邻、各自未命中、拼接后精确命中的两行。"""
        result = {}
        for first, second in zip(items, items[1:]):
            if (not first.get("batch") or first.get("batch") != second.get("batch")
                    or first.get("position", -2) + 1 != second.get("position")
                    or first["id"] in result):
                continue
            a, b = key(first["text"]), key(second["text"])
            if not a or not b or a in self.names or b in self.names or is_sold_out(a) or is_sold_out(b):
                continue
            name = self.names.get(a + b)
            if name:
                result[first["id"]] = (name, second["id"])
                result[second["id"]] = None
        return result

    def _suggest(self, text, limit=3):
        """前缀、包含和近似匹配。已有更接近的候选时省略相差两字的结果。"""
        q = key(text)
        if not q or q in self.names:
            return []
        nearby = dict.fromkeys(k for c in dict.fromkeys(q) for k in self.by_char.get(c, ()))
        matches = []
        for k in nearby:
            if k.startswith(q):
                rank = 0
            elif q in k:
                rank = 1
            elif len(q) >= 3 and _one_edit(q, k):
                rank = 2
            elif len(q) == len(k) and len(q) >= 5 and sum(a != b for a, b in zip(k, q)) == 2:
                rank = 3
            else:
                continue
            matches.append((rank, abs(len(k) - len(q)), k))
        matches.sort()
        return [self.names[k] for rank, _, k in matches[:limit] if rank < 3 or matches[0][0] == 3]


def _one_edit(a, b):
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y:
            return a[i:] == b[i+1:]
    return True


def fetch_catalog(cancel=None):
    """分页只读，整轮成功后才交给 UI 合并。"""
    cancel = cancel or threading.Event()
    names = {}
    page = 1
    while True:
        if cancel.is_set() or (page > 1 and cancel.wait(1.0)):
            return None
        url = f"{config.SHOP_API_BASE}/api/shop/shop/items?groupBy=item&limit=100&page={page}"
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"ShopNote/{config.APP_VERSION}"}, method="GET")
        with urllib.request.urlopen(req, timeout=10) as res:
            body = json.loads(res.read(4_000_000))
        if body.get("success") is not True:
            raise ValueError("站点未返回商品")
        data = body["data"]
        meta = data["pagination"]
        pages = int(meta["totalPages"])
        if not 1 <= page <= pages <= 50 or int(meta["page"]) != page or not data["items"]:
            raise ValueError("无效分页")
        for row in data["items"]:
            name = row.get("item_name")
            if (valid_name(name) and row.get("catalog_category")
                    and float(row.get("catalog_price") or 0) > 0):
                names.setdefault(key(name), "".join(name.split()))
        if page == pages:
            if not names:
                raise ValueError("没有有效的目录名称")
            return list(names.values())
        page += 1
