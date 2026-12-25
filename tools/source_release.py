"""从已提交的指定版本生成不含用户数据、日志和开发文件的源码分发包。"""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "docs/images/capture.png", "docs/images/publish.png",
    "docs/images/review.png", "docs/images/shelf.png",
    "docs/images/single.jpg", "docs/images/single-selection.jpg",
    "docs/images/grid.jpg", "docs/images/grid-selection.jpg",
    "app.py", "ShopNote.exe", "setup.bat", "run.bat", "requirements.txt", "README.md",
    "LICENSE", "tools/launcher.cs", "tools/make_icon.py",
    "licenses/RapidOCR/LICENSE", "licenses/RapidOCR/MODEL_LICENSES.md",
    "assets/catalog.txt", "assets/icon.ico", "assets/icon.png",
    "shopnote/__init__.py", "shopnote/capture.py", "shopnote/catalog.py", "shopnote/catalog_ui.py",
    "shopnote/config.py", "shopnote/extract.py", "shopnote/hotkeys.py", "shopnote/item_rows.py",
    "shopnote/listings.py", "shopnote/ocr.py", "shopnote/publish.py", "shopnote/session.py",
    "shopnote/settings.py", "shopnote/shelf.py", "shopnote/shop_api.py", "shopnote/sound.py",
    "shopnote/suggestions.py", "shopnote/theme.py", "shopnote/ui.py", "shopnote/widgets.py", "shopnote/winapi.py",
)


def build(tag):
    if not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError("请指定正式版本标签，例如 v0.9.1")
    target = ROOT / "backups" / f"ShopNote-{tag[1:]}-source.zip"
    target.parent.mkdir(exist_ok=True)
    # 只打包对应版本 README 中引用的截图，旧标签不含新版界面图。
    readme = subprocess.check_output(
        ["git", "show", f"refs/tags/{tag}:README.md"], cwd=ROOT, encoding="utf8"
    )
    files = [f for f in FILES if not f.startswith("docs/images/") or f in readme]
    subprocess.run(["git", "archive", "--format=zip", "-o", str(target),
                    f"refs/tags/{tag}", "--", *files], cwd=ROOT, check=True)
    return target


if __name__ == "__main__":
    print(build(sys.argv[1]))
