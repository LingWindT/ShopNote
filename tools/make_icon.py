"""生成应用图标（assets/icon.png 与 assets/icon.ico）。

纯 Pillow 绘制，不依赖任何外部素材。运行：
    .venv\\Scripts\\python.exe tools\\make_icon.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "assets"
SIZE = 256
SS = 4  # 超采样倍数

NAVY_TOP = (29, 43, 71)
NAVY_BOTTOM = (9, 15, 28)
BORDER = (47, 63, 94)
GOLD = (245, 199, 104)
GOLD_LIGHT = (255, 222, 150)
MINT = (127, 227, 176)
FRAME = (226, 234, 246)


def rounded_gradient(size: int) -> Image.Image:
    """深蓝渐变底 + 圆角 + 细描边。"""
    w = size
    # 渐变
    grad = Image.new("RGB", (1, w))
    for y in range(w):
        t = y / max(1, w - 1)
        grad.putpixel(
            (0, y),
            tuple(int(round(a + (b - a) * t)) for a, b in zip(NAVY_TOP, NAVY_BOTTOM)),
        )
    grad = grad.resize((w, w))
    mask = Image.new("L", (w, w), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, w - 1), radius=int(w * 0.215), fill=255)
    image = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    image.paste(grad, (0, 0), mask)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (int(w * 0.008), int(w * 0.008), w - 1 - int(w * 0.008), w - 1 - int(w * 0.008)),
        radius=int(w * 0.207),
        outline=BORDER,
        width=max(1, int(w * 0.012)),
    )
    return image


def glow(image: Image.Image) -> Image.Image:
    """中央暖色光晕，让金色星星更聚焦。"""
    w = image.width
    layer = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    cx, cy, r = w * 0.50, w * 0.51, w * 0.33
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(245, 199, 104, 70))
    layer = layer.filter(ImageFilter.GaussianBlur(w * 0.085))
    base = Image.new("RGBA", (w, w), (0, 0, 0, 0))
    # 光晕只留在圆角底板内部
    base.alpha_composite(layer)
    mask = image.getchannel("A")
    base.putalpha(Image.composite(base.getchannel("A"), Image.new("L", (w, w), 0), mask))
    out = image.copy()
    out.alpha_composite(base)
    return out


def sparkle(cx: float, cy: float, radius: float, inner: float = 0.24) -> list[tuple[float, float]]:
    """四角星（正方形四边中点 + 对角内凹点）。"""
    r, k = radius, radius * inner
    return [
        (cx, cy - r),
        (cx + k, cy - k),
        (cx + r, cy),
        (cx + k, cy + k),
        (cx, cy + r),
        (cx - k, cy + k),
        (cx - r, cy),
        (cx - k, cy - k),
    ]


def draw_round_line(draw: ImageDraw.ImageDraw, points, width: int, fill) -> None:
    draw.line(points, fill=fill, width=width, joint="curve")
    r = width / 2
    for x, y in (points[0], points[-1]):
        draw.ellipse((x - r, y - r, x + r, y + r), fill=fill)


def build_icon() -> Image.Image:
    size = SIZE * SS
    image = rounded_gradient(size)
    image = glow(image)
    draw = ImageDraw.Draw(image)
    u = size / 256.0  # 以 256 为设计基准

    # 截图取景框四角
    frame_color = (*FRAME, 235)
    line_w = max(2, int(round(13 * u)))
    margin, length = 52 * u, 40 * u
    x0, y0, x1, y1 = margin, margin, size - margin, size - margin
    for cx, cy, dx, dy in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
        draw_round_line(
            draw,
            [(cx + dx * length, cy), (cx, cy), (cx, cy + dy * length)],
            line_w,
            frame_color,
        )

    # 中央金色四角星
    draw.polygon(sparkle(128 * u, 128 * u, 66 * u, 0.215), fill=(*GOLD, 255))
    draw.polygon(sparkle(128 * u, 128 * u, 46 * u, 0.19), fill=(*GOLD_LIGHT, 255))

    # 右上角薄荷色小星
    draw.polygon(sparkle(190 * u, 66 * u, 22 * u, 0.22), fill=(*MINT, 255))

    # 左下方小点，平衡画面
    r = 6.5 * u
    draw.ellipse((56 * u - r, 196 * u - r, 56 * u + r, 196 * u + r), fill=(*MINT, 230))

    return image.resize((SIZE, SIZE), Image.LANCZOS)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    icon = build_icon()
    png_path = OUT_DIR / "icon.png"
    ico_path = OUT_DIR / "icon.ico"
    icon.save(png_path)
    # 小尺寸图标用传统 BMP 帧保存，兼容 Windows 资源管理器和启动器图标资源
    icon.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
        bitmap_format="bmp",
    )
    print(f"saved {png_path}")
    print(f"saved {ico_path}")


if __name__ == "__main__":
    main()
