"""用户主动检查的 GitHub Release 小包更新。只在下一次启动切换版本。"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import subprocess
import tempfile
from typing import NamedTuple
import urllib.request
import zipfile

from . import config, installation

RELEASES = "https://github.com/LingWindT/ShopNote/releases"
LATEST = "https://api.github.com/repos/LingWindT/ShopNote/releases/latest"
PACKAGE = "ShopNote-Update-Only.zip"
MANIFEST = "ShopNote-update.json"
MAX_SIZE = 16 * 1024 * 1024


class UpdateError(Exception):
    pass


def version(text):
    if not isinstance(text, str) or not installation.VERSION.fullmatch(text):
        raise UpdateError("无法识别版本号。")
    return tuple(map(int, text.split(".")))


class Update(NamedTuple):
    number: str
    runtime: str
    size: int
    digest: str

    def message(self):
        return f"ShopNote1|{self.number}|{self.runtime}|{self.size}|{self.digest}"


def verify(update, signature):
    if not isinstance(signature, str) or not re.fullmatch("[A-Za-z0-9+/]{512}", signature):
        return False
    result = subprocess.run(
        [os.environ["SHOPNOTE_EXE"], "--verify", update.message(), signature],
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, check=False,
    )
    return result.returncode == 0


def fetch(url, limit, cancel):
    request = urllib.request.Request(url, headers={"User-Agent": "ShopNote/" + config.APP_VERSION})
    buf = bytearray()
    context = ssl.create_default_context()
    # 部分 Windows 环境缺少 GitHub 证书的签发机构。保留系统信任链并补充随包的 CA。
    try:
        import certifi
        context.load_verify_locations(cafile=certifi.where())
    except (ImportError, OSError):
        # 首次加载识别环境时，第三方包可能尚未释放完毕。
        pass
    with urllib.request.urlopen(request, timeout=12, context=context) as response:
        if not response.geturl().startswith("https://"):
            raise UpdateError("更新连接不安全，已停止。")
        while not cancel.is_set():
            chunk = response.read(min(65536, limit + 1 - len(buf)))
            if not chunk:
                return bytes(buf)
            buf.extend(chunk)
            if len(buf) > limit:
                raise UpdateError("下载大小异常，请稍后重试。")
    raise UpdateError("已取消更新。")


def check(cancel):
    release = json.loads(fetch(LATEST, 512 * 1024, cancel))
    tag = release["tag_name"]
    if not tag.startswith("v") or release.get("prerelease") or release.get("draft"):
        raise UpdateError("未找到正式版。")
    number = tag[1:]
    if version(number) <= version(config.APP_VERSION):
        return None
    names = {a["name"] for a in release["assets"]}
    # 源码版与不支持小包的版本只引导到正式发布页。
    if not config.SINGLE or not {PACKAGE, MANIFEST} <= names:
        return Update(number, "", 0, "")
    doc = json.loads(fetch(f"{RELEASES}/download/{tag}/{MANIFEST}", 4096, cancel))
    item = Update(doc["version"], doc["runtime"], doc["size"], doc["sha256"])
    if (item.number != number or type(item.size) is not int or not 0 < item.size <= MAX_SIZE
            or not re.fullmatch(r"r\d+-[0-9a-f]{20}", item.runtime)
            or not re.fullmatch(r"[0-9a-f]{64}", item.digest)
            or not verify(item, doc["signature"])):
        raise UpdateError("更新签名校验失败，已保留当前版本。")
    return item


def extract_app(data, folder):
    """仅允许应用文件，限制 Windows 路径、展开大小和重复文件。"""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        files = z.infolist()
        if len(files) > 500 or sum(f.file_size for f in files) > 64 * 1024 * 1024:
            raise UpdateError("更新包大小异常。")
        for f in files:
            parts = f.filename.split("/")
            if (parts[0] not in {"app.py", "LICENSE", "README.md", "requirements.txt", "assets",
                                 "docs", "shopnote", "licenses", "tools"}
                    or any(not part or part.endswith((".", " ")) or "\\" in part or ":" in part
                           or Path(part).is_reserved() for part in parts)):
                raise UpdateError("更新包包含无效路径。")
            target = folder.joinpath(*parts)
            target.parent.mkdir(exist_ok=True, parents=True)
            with z.open(f) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    if not all((folder / name).is_file() for name in ("app.py", "shopnote/config.py", "shopnote/ui.py")):
        raise UpdateError("更新包缺少程序文件。")


def stage(item, cancel):
    root = installation.bundle()
    if not config.SINGLE or item.runtime != root.name or version(item.number) <= version(config.APP_VERSION):
        raise UpdateError("此版本需要完整安装包。")
    data = fetch(f"{RELEASES}/download/v{item.number}/{PACKAGE}", item.size, cancel)
    if len(data) != item.size or hashlib.sha256(data).hexdigest() != item.digest:
        raise UpdateError("下载不完整或校验失败，已保留当前版本。")
    target = root / "apps" / item.number
    temp = Path(tempfile.mkdtemp(dir=target.parent, prefix="incoming-"))
    try:
        extract_app(data, temp)
        (temp / ".shopnote-app").write_text(item.number, "ascii")
        if cancel.is_set():
            return
        if target.exists():
            # 试运行中途退出后允许重试相同内容，不改动已存在的程序目录。
            def snapshot(path):
                return {p.relative_to(path): hashlib.sha256(p.read_bytes()).digest()
                        for p in path.rglob("*") if p.is_file()}
            if snapshot(temp) != snapshot(target):
                raise UpdateError("同版本文件不一致，请下载完整新版。")
        else:
            temp.rename(target)
        marker = root / "pending.tmp"
        marker.write_text(item.number, encoding="ascii")
        os.replace(marker, root / "pending.txt")
    finally:
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)
