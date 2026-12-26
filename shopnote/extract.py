"""从 OCR 结果中筛选商品名称。

货架上的单个名称会浮在游戏场景上，背景可能随镜头、位置变化，所以这里
**完全不看背景明暗或文字颜色**，避免把白色/深色的商品名整行误删。

商店列表里每个格子通常包含：
    图标（可能也有文字） → 商品名称（各种配色） → 价格（数字/货币符号）

做法：
1. 只根据文字内容判断价格：数字、货币符号、单位等组成的短文本当作价格锚点；
2. 每个价格锚点向上寻找同一列、距离最近且水平对齐的非价格文字作为名称；
3. 存在这样的“名称在上、价格在下”配对时，只输出配对的名称（列表模式）；
4. 没有任何配对时（例如只框了货架上的一个名称），输出所有非价格文字（单个模式）。

这样既能在整页列表中排除价格，也不会因为货架名称背景的明暗变化而漏收。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence

from statistics import median
from PIL import Image

from . import config

_CJK = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_CHAR = re.compile(rf"[{_CJK}]")
_SPACE_BETWEEN_CJK = re.compile(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])")
_SPACES = re.compile(r"\s+")
# 价格常见组成：数字、分隔符、货币符号 / 单位，以及游戏里常见的货币图标误识别字符。
_PRICE_CHARS = re.compile(r"^[\s\d.,，。:：;；'\"+\-–—=×xX¥￥$€£₽₴¢Gg元块星币点·•/]+$")


@dataclass(frozen=True)
class TextLine:
    """一条 OCR 文字，box 为四个角点（顺时针或逆时针均可）。"""

    text: str
    score: float
    box: tuple[tuple[float, float], ...]

    @classmethod
    def from_ocr(cls, box, text: str, score: float) -> "TextLine":
        points = tuple((float(p[0]), float(p[1])) for p in box)
        return cls(text=str(text), score=float(score), box=points)


@dataclass(frozen=True)
class ExtractedName:
    text: str
    score: float


@dataclass
class _Glyph:
    text: str
    score: float
    x0: float
    y0: float
    x1: float
    y1: float
    name_like: bool
    price_like: bool

    @property
    def w(self) -> float:
        return self.x1 - self.x0

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    @classmethod
    def merged(cls, parts: Sequence["_Glyph"]) -> "_Glyph":
        ordered = sorted(parts, key=lambda g: g.x0)
        text = ordered[0].text
        prev = ordered[0]
        for nxt in ordered[1:]:
            text = _smart_join(text, nxt.text, nxt.x0 - prev.x1, min(prev.h, nxt.h))
            prev = nxt
        return cls(
            text=text,
            score=min(p.score for p in parts),
            x0=min(p.x0 for p in parts),
            y0=min(p.y0 for p in parts),
            x1=max(p.x1 for p in parts),
            y1=max(p.y1 for p in parts),
            name_like=True,
            price_like=False,
        )


def normalize_name(text: str) -> str:
    """清理 OCR 名称：合并空白，去掉汉字之间被误加的空格。"""
    s = _SPACES.sub(" ", (text or "").strip())
    return _SPACE_BETWEEN_CJK.sub("", s)


def is_sold_out(text: str) -> bool:
    """只匹配完整状态文字，手动补回商品名后自动恢复。"""
    return "".join(text.split()) in ("已售罄", "售罄")


def is_short_name(text: str, limit: int | None = None) -> bool:
    """名称字数偏少（默认不超过 3 字）时返回 True，用于提醒人工核对。"""
    name = normalize_name(text)
    if not name:
        return False
    max_length = config.SHORT_NAME_WARN_LENGTH if limit is None else min(limit, config.SHORT_NAME_MAX)
    return len("".join(name.split())) <= max_length


def looks_like_price(text: str) -> bool:
    """数字 + 货币符号/分隔符组成的短文本，例如 “128”“¥1,280”“G 320”。"""
    s = normalize_name(text)
    if not any(ch.isdigit() for ch in s):
        return False
    return bool(_PRICE_CHARS.match(s))


def _is_price_text(text: str) -> bool:
    """只按文字内容判断是否为价格，与背景/文字颜色无关。

    除了标准的 128、¥1,280 以外，OCR 有时会把数字读成字母（例如 I28、12O），
    这类“含数字且不含汉字”的短文本也按价格处理。商品名即使带数字（如“2号药水”）
    因为含有汉字，仍会正常保留。
    """
    s = normalize_name(text)
    if looks_like_price(s):
        return True
    return any(ch.isdigit() for ch in s) and not _CJK_CHAR.search(s)


def _smart_join(left: str, right: str, gap: float, height: float) -> str:
    left, right = left.rstrip(), right.lstrip()
    if not left or not right:
        return left + right
    if gap < 0.25 * height:
        return left + right
    if left and right and (left[-1].isascii() and left[-1].isalnum()) and (right[0].isascii() and right[0].isalnum()):
        return left + " " + right
    return left + right


def _polygon_bbox(box: Sequence[Sequence[float]]) -> tuple[float, float, float, float]:
    xs = [float(p[0]) for p in box]
    ys = [float(p[1]) for p in box]
    return min(xs), min(ys), max(xs), max(ys)


def _classify(line: TextLine) -> _Glyph | None:
    """只按文字内容把文字分为名称候选或价格候选；不依赖背景明暗和文字颜色。"""
    if not line.text or not line.text.strip():
        return None
    x0, y0, x1, y1 = _polygon_bbox(line.box)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    text = normalize_name(line.text)
    price_like = _is_price_text(text)
    return _Glyph(
        text=text,
        score=float(line.score),
        x0=x0,
        y0=y0,
        x1=x1,
        y1=y1,
        name_like=not price_like,
        price_like=price_like,
    )


def _row_groups(glyphs: Sequence[_Glyph]) -> list[list[_Glyph]]:
    """按垂直中心把文字块分成“行”，不保证行内有序。"""
    ordered = sorted(glyphs, key=lambda g: g.cy)
    rows: list[list[_Glyph]] = []
    row_cy: list[float] = []
    row_h: list[float] = []
    for g in ordered:
        for i, row in enumerate(rows):
            if abs(g.cy - row_cy[i]) <= config.ROW_Y_TOLERANCE * min(g.h, row_h[i]):
                row.append(g)
                n = len(row)
                row_cy[i] = (row_cy[i] * (n - 1) + g.cy) / n
                row_h[i] = max(row_h[i], g.h)
                break
        else:
            rows.append([g])
            row_cy.append(g.cy)
            row_h.append(g.h)
    return rows


def _merge_same_line(glyphs: Sequence[_Glyph]) -> list[_Glyph]:
    """把同一商品名被 OCR 拆成多段的情况重新拼成一个文字块。"""
    merged: list[_Glyph] = []
    for row in _row_groups(glyphs):
        row.sort(key=lambda g: g.x0)
        current: list[_Glyph] = []
        for g in row:
            if current:
                prev = current[-1]
                gap = g.x0 - max(p.x1 for p in current)
                limit = config.NAME_MERGE_GAP_RATIO * max(prev.h, g.h)
                overlap = min(prev.y1, g.y1) - max(prev.y0, g.y0)
                same_line = overlap >= 0.55 * min(prev.h, g.h)
                if same_line and -0.15 * min(prev.h, g.h) <= gap <= limit:
                    current.append(g)
                    continue
                merged.append(_Glyph.merged(current))
            current = [g]
        if current:
            merged.append(_Glyph.merged(current))
    return merged


def _row_major(entries: Sequence[tuple[_Glyph, _Glyph]], use_anchor: bool) -> list[_Glyph]:
    """按“从上到下、同一行从左到右”排序，返回名称文字块。"""

    def key_glyph(entry: tuple[_Glyph, _Glyph]) -> _Glyph:
        return entry[0] if use_anchor else entry[1]

    ordered = sorted(entries, key=lambda e: key_glyph(e).cy)
    rows: list[list[tuple[_Glyph, _Glyph]]] = []
    row_cy: list[float] = []
    row_h: list[float] = []
    for entry in ordered:
        g = key_glyph(entry)
        for i, row in enumerate(rows):
            if abs(g.cy - row_cy[i]) <= config.ROW_Y_TOLERANCE * min(g.h, row_h[i]):
                row.append(entry)
                n = len(row)
                row_cy[i] = (row_cy[i] * (n - 1) + g.cy) / n
                row_h[i] = max(row_h[i], g.h)
                break
        else:
            rows.append([entry])
            row_cy.append(g.cy)
            row_h.append(g.h)
    result: list[_Glyph] = []
    for row in rows:
        row.sort(key=lambda e: key_glyph(e).cx)
        result.extend(e[1] for e in row)
    return result


def _anchor_rows(anchors: Sequence[_Glyph]) -> tuple[float | None, int]:
    """返回价格锚点的中位行距和不同行数，用于限制名称与价格的最大间距。"""
    ordered = sorted(anchors, key=lambda g: g.cy)
    rows: list[float] = []
    for g in ordered:
        if not rows or abs(g.cy - rows[-1]) > 0.55 * g.h:
            rows.append(g.cy)
        else:
            rows[-1] = (rows[-1] + g.cy) / 2.0
    if len(rows) < 2:
        return None, len(rows)
    diffs = [b - a for a, b in zip(rows, rows[1:])]
    return float(median(diffs)), len(rows)


def _match_anchors(
    anchors: Sequence[_Glyph], names: Sequence[_Glyph]
) -> list[tuple[_Glyph, _Glyph]]:
    """把每个价格锚点与它正上方最近的名称配对。返回 (价格, 名称) 列表。"""
    row_pitch, _ = _anchor_rows(anchors)
    pairs: list[tuple[float, int, int]] = []
    for ai, a in enumerate(anchors):
        for ni, n in enumerate(names):
            if n.cy >= a.cy:
                continue
            gap = a.y0 - n.y1
            max_gap = config.PRICE_MAX_GAP_RATIO * max(a.h, n.h)
            if row_pitch is not None:
                max_gap = min(max_gap, 0.58 * row_pitch)
            if gap < -0.6 * min(a.h, n.h) - 1.0 or gap > max_gap:
                continue
            h_overlap = min(a.x1, n.x1) - max(a.x0, n.x0)
            dx = abs(a.cx - n.cx)
            aligned = dx <= 0.65 * max(a.w, n.w) or h_overlap >= 0.5 * min(a.w, n.w)
            if not aligned:
                continue
            cost = max(0.0, gap) + 0.35 * dx
            pairs.append((cost, ai, ni))
    pairs.sort(key=lambda item: (item[0], item[1], item[2]))
    used_anchor: set[int] = set()
    used_name: set[int] = set()
    matched: list[tuple[_Glyph, _Glyph]] = []
    for _, ai, ni in pairs:
        if ai in used_anchor or ni in used_name:
            continue
        used_anchor.add(ai)
        used_name.add(ni)
        matched.append((anchors[ai], names[ni]))
    return matched


def extract_names(image: Image.Image, lines: Iterable[TextLine]) -> list[ExtractedName]:
    """从 OCR 文字里得到按行优先排序的商品名称（已排除价格）。

    image 参数保留用于兼容调用方；判断名称和价格只依据 OCR 文字及其上下结构，
    不读取背景像素，因此货架名称无论浮在深色还是浅色场景上都不会被误删。
    """
    del image
    glyphs: list[_Glyph] = []
    for line in lines:
        g = _classify(line)
        if g is not None and g.text:
            glyphs.append(g)

    names = _merge_same_line([g for g in glyphs if g.name_like])
    anchors = [g for g in glyphs if g.price_like]
    if not names:
        return []

    matched = _match_anchors(anchors, names)
    if matched:
        ordered = _row_major(matched, use_anchor=True)
    else:
        # 没找到“名称在上、价格在下”的结构：多半只框了单个名称，或划选范围里没有价格。
        ordered = _row_major([(g, g) for g in names], use_anchor=False)

    result: list[ExtractedName] = []
    seen: set[tuple[str, int, int, int, int]] = set()
    for g in ordered:
        text = normalize_name(g.text)
        if not text:
            continue
        # 完全重叠的重复候选只保留一次（价格框被拆成两段时可能出现）。
        key = (text, int(round(g.x0)), int(round(g.y0)), int(round(g.x1)), int(round(g.y1)))
        if key in seen:
            continue
        seen.add(key)
        result.append(ExtractedName(text=text, score=g.score))
    return result
