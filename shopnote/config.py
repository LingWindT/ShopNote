"""全局配置。所有尺寸默认按 96 DPI 书写，界面会按系统 DPI 缩放。"""

import os
from pathlib import Path

APP_NAME = "小站速记"
APP_VERSION = "0.10.0"
APP_USER_MODEL_ID = "LingWind.ShopNote"

ROOT_DIR = Path(__file__).resolve().parent.parent
SINGLE = os.environ.get("SHOPNOTE_LAUNCH") == "single"
HOME = Path(os.environ["SHOPNOTE_HOME"]) if SINGLE else ROOT_DIR
DATA_DIR = HOME / "data"
SETTINGS_PATH = DATA_DIR / "settings.json"
PRESETS_PATH = DATA_DIR / "presets.json"
PRESET_LIMIT = 50
PUBLISHED_PATH = DATA_DIR / "published.json"
CLIENT_TOKEN_PATH = DATA_DIR / "client.json"

# 星光小站批量上架接口（第一阶段不处理浏览器登录 Cookie）
SHOP_API_BASE = "https://xbgd.sanha2333.cn"
SHOP_BATCH_URL = SHOP_API_BASE + "/api/shop/shop/items/batch"
SHELF_BATCH_URL = SHOP_API_BASE + "/api/shop/consignment/items/batch"
SHOP_PUBLISH_TIMEOUT = 20.0

# 默认设置（用户修改后会写入 data/settings.json）
DEFAULT_HOTKEY_CAPTURE = "Alt+1"
DEFAULT_HOTKEY_REVIEW = "Alt+3"
DEFAULT_HOTKEY_REPEAT = "Alt+2"
DEFAULT_TOPMOST = True
DEFAULT_DEDUPE = True
DEFAULT_SOUND = True

# 识别
# 置信度按界面显示的整数百分比分级：90%–94%（含）为黄色，低于 90% 为红色，95% 及以上正常。
CONFIDENCE_YELLOW_MIN = 90
CONFIDENCE_YELLOW_MAX = 94
CONFIDENCE_PUBLISH_MIN = 95  # 提交上架时，显示置信度低于该整数的商品需要弹窗确认
SHORT_NAME_MAX = 4
SHORT_NAME_WARN_LENGTH = 3  # 名称不超过该字数时以红色和“偏短” 标出，提醒人工核对
MIN_TEXT_SCORE = 0.30       # 低于该分数的文字直接丢弃
CAPTURE_PADDING = 8
OCR_USE_CLS = False         # 屏幕文字基本都是正向的，跳过方向分类可省约 20% 时间

# 框选界面 / 商品名筛选（只按文字内容和上下结构判断，不读取背景颜色）
PRICE_MAX_GAP_RATIO = 2.4    # 商品名与下方价格之间允许的最大间距（文字高度倍数）
NAME_MERGE_GAP_RATIO = 0.55  # 同一行相邻文字块合并时允许的最大水平间隙（文字高度倍数）
ROW_Y_TOLERANCE = 0.55       # 同一行文字块的垂直中心容差（文字高度倍数）

# 外观
FONT_FAMILY = "Microsoft YaHei UI"
WINDOW_SIZE = (520, 770)
WINDOW_MIN_SIZE = (480, 560)

# 同一行是相同控件在日间、夜间的配色。独立区分强调文字和实心按钮。
_PALETTE = {
    "BG":             ("#FFFBF2", "#0E1524"),
    "PANEL":          ("#FFFEFD", "#141D30"),
    "LIST":           ("#F8F6F1", "#101828"),
    "ROW":            ("#FFFEFC", "#172238"),
    "ROW_HOVER":      ("#FFF0CF", "#1B2942"),
    "ROW_LOW":        ("#FFF6DB", "#2C2519"),
    "ROW_LOW_HOVER":  ("#FFEEBC", "#352C1D"),
    "ROW_SHORT":      ("#FFF0EB", "#3A1D24"),
    "ROW_SHORT_HOVER":("#FFE2D7", "#48252E"),
    "BORDER":         ("#E8DFCF", "#24314B"),
    "DIVIDER":        ("#EFE8DC", "#1E2A40"),
    "TEXT":           ("#40362F", "#F1F5F9"),
    "MUTED":          ("#71665F", "#8D9CB4"),
    "FAINT":          ("#82766D", "#5E6C84"),
    "ACCENT":         ("#955711", "#F3C66A"),
    "ACCENT_HOVER":   ("#733D09", "#FFD784"),
    "ACCENT_TEXT":    ("#472F0B", "#241704"),
    "MINT":           ("#147261", "#7FE3B0"),
    "AMBER":          ("#985609", "#F5B955"),
    "RED":            ("#AF4233", "#F87171"),
    "CHIP":           ("#FFF0CF", "#1B2942"),
    "CHIP_ACTIVE":    ("#FFE3A1", "#3A2F18"),
    "TRACK":          ("#BEB5A7", "#41516E"),
    "TOGGLE":         ("#E2F7EF", "#19343A"),
    "TOGGLE_HOVER":   ("#CEF2E6", "#204548"),
    "TOGGLE_PRESS":   ("#B5E8D8", "#123138"),
    "TOGGLE_BORDER":  ("#A6DECA", "#38736A"),
}
# 框选覆盖游戏画面，始终使用亮金色。
SELECTION_COLOR = "#F3C66A"


def set_palette(dark: bool) -> dict[str, str]:
    """应用全局单窗口配色，并返回现有 Tk 控件需要的旧色到新色映射。"""
    global DARK, GOLD, GOLD_HOVER, GOLD_PRESS
    DARK = dark
    GOLD, GOLD_HOVER, GOLD_PRESS = (
        ("#F3C66A", "#FFD784", "#DDB058") if dark else ("#FFC951", "#FFD975", "#F5B333")
    )
    for role, colors in _PALETTE.items():
        globals()["COLOR_" + role] = colors[dark]
    return {colors[not dark]: colors[dark] for colors in _PALETTE.values()}


set_palette(False)
