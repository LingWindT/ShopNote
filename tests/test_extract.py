"""extract 模块的离线测试：手工构造文字框，不依赖 OCR 模型。"""

from __future__ import annotations

import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from shopnote import config
from shopnote.extract import TextLine, extract_names, is_short_name, looks_like_price, normalize_name

FONT_PATHS = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
)
NAMES = [
    "星愿水晶", "月光花种", "琥珀木", "云朵面包",
    "星辉矿石", "晴空贝壳", "森林蜜果", "晚霞珊瑚",
    "暖暖羊毛", "青柠气泡水",
]
PRICES = ["128", "256", "88", "520", "64", "1,280", "96", "320", "48", "640"]


def _load_font(size: int):
    for path in FONT_PATHS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return None


def build_scene(include_prices: bool = True):
    """4 列 × 3 行的商店列表：前两行各 4 件，最后一行 2 件，后两格留空。"""
    if _load_font(24) is None:
        raise unittest.SkipTest("缺少中文字体，跳过界面图测试")
    font_name = _load_font(24)
    font_price = _load_font(20)
    image = Image.new("RGB", (1280, 760), (32, 40, 54))
    draw = ImageDraw.Draw(image)
    lines: list[TextLine] = []
    cell_w, cell_h, gap = 290, 228, 14
    start_x, start_y = 39, 24
    for idx, (name, price) in enumerate(zip(NAMES, PRICES)):
        row, col = divmod(idx, 4)
        left = start_x + col * (cell_w + gap)
        top = start_y + row * (cell_h + gap)
        draw.rounded_rectangle(
            (left, top, left + cell_w, top + cell_h), radius=18,
            fill=(246, 238, 224), outline=(205, 190, 170), width=2,
        )
        name_center = (left + cell_w / 2, top + 96)
        name_box = draw.textbbox(name_center, name, font=font_name, anchor="mm")
        draw.text(name_center, name, font=font_name, fill=(38, 28, 22), anchor="mm")
        lines.append(TextLine(name, 0.97, _box(name_box)))

        if include_prices:
            price_center = (left + cell_w / 2, top + 152)
            price_box = draw.textbbox(price_center, price, font=font_price, anchor="mm")
            pill_half = 30
            draw.rounded_rectangle(
                (price_center[0] - pill_half, price_center[1] - 19, price_center[0] + pill_half, price_center[1] + 19),
                radius=12, fill=(56, 40, 30),
            )
            draw.text(price_center, price, font=font_price, fill=(250, 244, 232), anchor="mm")
            lines.append(TextLine(price, 0.99, _box(price_box)))
    return image, lines


def _box(bbox):
    x0, y0, x1, y1 = bbox
    return ((x0, y0), (x1, y0), (x1, y1), (x0, y1))


def build_single(text="星愿水晶", bg=(246, 238, 224), fg=(38, 28, 22)):
    """一个浮在场景上的货架名称：背景和文字颜色可任意变化。"""
    font = _load_font(24)
    if font is None:
        raise unittest.SkipTest("缺少中文字体")
    image = Image.new("RGB", (360, 100), bg)
    draw = ImageDraw.Draw(image)
    center = (180, 50)
    draw.text(center, text, font=font, fill=fg, anchor="mm")
    box = _box(draw.textbbox(center, text, font=font, anchor="mm"))
    return image, [TextLine(text, 0.95, box)]


def build_dark_scene():
    """深色主题列表：名称和价格都是浅色字，只能靠文字内容和上下结构区分。"""
    font_name = _load_font(22)
    font_price = _load_font(18)
    if font_name is None or font_price is None:
        raise unittest.SkipTest("缺少中文字体")
    names = ["星愿水晶", "月光花种", "琥珀木", "云朵面包"]
    prices = ["128", "256", "88", "520"]
    image = Image.new("RGB", (660, 290), (16, 22, 34))
    draw = ImageDraw.Draw(image)
    lines: list[TextLine] = []
    for idx, (name, price) in enumerate(zip(names, prices)):
        row, col = divmod(idx, 2)
        left = 28 + col * 308
        top = 24 + row * 126
        draw.rounded_rectangle(
            (left, top, left + 296, top + 112), radius=16,
            fill=(40, 48, 64), outline=(78, 88, 108), width=2,
        )
        name_center = (left + 148, top + 34)
        name_box = draw.textbbox(name_center, name, font=font_name, anchor="mm")
        draw.text(name_center, name, font=font_name, fill=(244, 246, 250), anchor="mm")
        lines.append(TextLine(name, 0.96, _box(name_box)))

        price_center = (left + 148, top + 80)
        price_box = draw.textbbox(price_center, price, font=font_price, anchor="mm")
        draw.text(price_center, price, font=font_price, fill=(255, 224, 170), anchor="mm")
        lines.append(TextLine(price, 0.98, _box(price_box)))
    return image, lines, names


class ExtractTests(unittest.TestCase):
    def test_full_list_filters_prices_and_keeps_row_major_order(self):
        image, lines = build_scene()
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], NAMES)

    def test_only_single_name_without_price(self):
        image, lines = build_single()
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], ["星愿水晶"])

    def test_single_name_light_on_dark_background(self):
        # 回归测试：货架名浮在深色场景上时是浅色字，不能因为明暗被当成价格删掉。
        image, lines = build_single("星愿水晶", bg=(24, 28, 38), fg=(248, 243, 232))
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], ["星愿水晶"])

    def test_single_name_with_digits_on_dark_background(self):
        image, lines = build_single("2号药水", bg=(24, 28, 38), fg=(248, 243, 232))
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], ["2号药水"])

    def test_price_only_light_on_dark_gives_nothing(self):
        image, lines = build_single("128", bg=(24, 28, 38), fg=(248, 243, 232))
        self.assertEqual(extract_names(image, lines), [])

    def test_price_with_ocr_letter_still_excluded(self):
        # 价格数字被 OCR 读成字母（如 I28）时，仍按“含数字且不含汉字”识别为价格。
        image, lines = build_single("I28", bg=(24, 28, 38), fg=(248, 243, 232))
        self.assertEqual(extract_names(image, lines), [])

    def test_dark_theme_list_with_light_names_and_prices(self):
        image, lines, names = build_dark_scene()
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], names)

    def test_dark_theme_list_without_prices_returns_all_texts(self):
        # 列表里没有截到价格行时，无法配对，退回为所有非价格文字；背景颜色不参与。
        image, lines, names = build_dark_scene()
        name_lines = [line for line in lines if line.text in names]
        result = extract_names(image, name_lines)
        self.assertEqual([item.text for item in result], names)

    def test_prices_only_gives_nothing(self):
        image, lines = build_scene()
        price_lines = [line for line in lines if line.text in PRICES]
        self.assertEqual(extract_names(image, price_lines), [])

    def test_name_split_into_two_boxes_is_merged(self):
        font = _load_font(24)
        if font is None:
            self.skipTest("缺少中文字体")
        image = Image.new("RGB", (420, 220), (246, 238, 224))
        draw = ImageDraw.Draw(image)
        first, second = "星愿", "水晶"
        w1 = draw.textlength(first, font=font)
        w2 = draw.textlength(second, font=font)
        x0 = 210 - (w1 + w2) / 2
        y = 70
        draw.text((x0, y), first, font=font, fill=(38, 28, 22), anchor="lm")
        draw.text((x0 + w1, y), second, font=font, fill=(38, 28, 22), anchor="lm")
        b1 = _box(draw.textbbox((x0, y), first, font=font, anchor="lm"))
        b2 = _box(draw.textbbox((x0 + w1, y), second, font=font, anchor="lm"))
        image.paste((56, 40, 30), (160, 120, 260, 164))
        draw.text((210, 142), "99", font=_load_font(20), fill=(250, 244, 232), anchor="mm")
        b3 = _box(draw.textbbox((210, 142), "99", font=_load_font(20), anchor="mm"))
        result = extract_names(
            image,
            [
                TextLine(first, 0.95, b1),
                TextLine(second, 0.94, b2),
                TextLine("99", 0.99, b3),
            ],
        )
        self.assertEqual([item.text for item in result], ["星愿水晶"])

    def test_names_without_any_prices_fall_back_to_all_names(self):
        image, lines = build_scene(include_prices=False)
        result = extract_names(image, lines)
        self.assertEqual([item.text for item in result], NAMES)

    def test_empty_input(self):
        image = Image.new("RGB", (20, 20), (240, 240, 240))
        self.assertEqual(extract_names(image, []), [])

    def test_normalize_and_price_patterns(self):
        self.assertEqual(normalize_name(" 星愿  水晶 "), "星愿水晶")
        self.assertEqual(normalize_name("星愿 水晶"), "星愿水晶")
        self.assertEqual(normalize_name("Hello   world"), "Hello world")
        for text in ("128", "1,280", "¥ 128", "G 320", "x2", "128G"):
            self.assertTrue(looks_like_price(text), text)
        for text in ("星愿水晶", "128号药水", "G", "两件"):
            self.assertFalse(looks_like_price(text), text)

    def test_short_name_threshold(self):
        self.assertEqual(config.SHORT_NAME_WARN_LENGTH, 3)
        for text in ("三字名", "牛奶", "2号", "星 愿"):
            self.assertTrue(is_short_name(text), text)
        for text in ("星愿水晶", "四字商品", "A B C D", "", "   "):
            self.assertFalse(is_short_name(text), text)
        self.assertFalse(is_short_name("星愿水晶", limit=3))
        self.assertTrue(is_short_name("星愿水晶", limit=4))


if __name__ == "__main__":
    unittest.main()
