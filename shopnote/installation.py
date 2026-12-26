"""单文件环境。程序、离线依赖和个人数据分别保存。"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from . import config

DATA_FILES = ("settings.json", "presets.json", "draft.json", "client.json",
              "published.json", "consignments.json", "catalog.json", "catalog_update.json")


def bundle():
    # .../bundles/<runtime-id>/apps/<version>/app.py
    return config.ROOT_DIR.parent.parent


def legacy_data(directory):
    for folder in (directory / "app/data", directory / "ShopNote/app/data", directory / "data", directory):
        if any((folder / f).is_file() for f in DATA_FILES[:2]):
            return folder
    return None


def migrate(home, exe):
    """仅首次启动复制旧数据，不移动原件，也不把多个账号目录拼在一起。"""
    dest = home / "data"
    if dest.exists():
        return
    # 不在下载目录或桌面搜索散落的同名 JSON。只识别旧程序自己的目录结构。
    for app in (exe.parent / "app", exe.parent / "ShopNote/app", exe.parent,
                home / "SinglePreview/0.9.10/ShopNote/app"):
        old = app / "data"
        if ((app / "shopnote/config.py").is_file() and (app / "app.py").is_file()
                and any((old / name).is_file() for name in DATA_FILES)):
            break
    else:
        return
    temp = Path(tempfile.mkdtemp(dir=home, prefix="import-"))
    try:
        for name in DATA_FILES:
            file = old / name
            if file.is_file() and not file.is_symlink() and file.stat().st_size <= 16 << 20:
                shutil.copyfile(file, temp / name)
        temp.rename(dest)
    finally:
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)


def import_preferences(old, home):
    """用户明确选择的旧设置和预设。先验证并备份，再逐文件原子替换。"""
    from .publish import PresetStore
    data = home / "data"
    if old.resolve() == data.resolve():
        raise ValueError("已在使用这个目录。")
    files = {}
    for name in DATA_FILES[:2]:
        path = old / name
        if not path.is_file():
            continue
        if path.stat().st_size > 1024 * 1024:
            raise ValueError
        raw = path.read_bytes()
        doc = json.loads(raw.decode("utf8"))
        if name == "settings.json":
            if not isinstance(doc, dict) or "capture_hotkey" not in doc:
                raise ValueError
        else:
            rows = doc.get("presets") if isinstance(doc, dict) else doc
            if rows == []:
                continue
            if not isinstance(rows, list) or len(PresetStore(path).presets) != len(rows):
                raise ValueError
        files[name] = raw
    if not files:
        raise ValueError
    data.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(dir=home, prefix="before-import-"))
    changed = []
    try:
        for name, raw in files.items():
            target = data / name
            if target.exists():
                shutil.copyfile(target, backup / name)
            tmp = backup / (name + ".new")
            tmp.write_bytes(raw)
            os.replace(tmp, target)
            changed.append(name)
    except OSError:
        for name in reversed(changed):
            if (backup / name).exists():
                os.replace(backup / name, data / name)
            else:
                (data / name).unlink(missing_ok=True)
        raise


def confirm_start(root, version):
    """只有主界面和 OCR 都成功加载，才将试运行版本设为默认。"""
    trial = root / "trial.txt"
    if trial.exists() and trial.read_text("ascii").strip() == version:
        os.replace(trial, root / "active.txt")


def prepare_engine(root, expected, progress, stop):
    """在 OCR 线程中释放本地依赖。中断不留下可用标记，下次启动重试。"""
    engine = root / "engine"
    if not (engine / "ready").exists():
        import lzma
        import tarfile

        archive = root / "engine.tar.xz"
        progress("准备识别环境", 2)
        temp = Path(tempfile.mkdtemp(prefix="engine-", dir=root))
        try:
            with archive.open("rb") as src:
                valid = hashlib.file_digest(src, "sha256").hexdigest() == expected
            if not valid:
                archive.unlink()
                raise ValueError("识别资源校验失败，请重启")
            with archive.open("rb") as src:
                size = archive.stat().st_size
                last = 2
                with lzma.LZMAFile(src) as decoded, tarfile.open(
                    fileobj=decoded, mode="r|", bufsize=256 * 1024
                ) as tar:
                    for item in tar:
                        if stop.is_set():
                            return False
                        if not item.isfile():
                            raise ValueError("识别资源格式错误")
                        target = temp / tarfile.data_filter(item, str(temp)).name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with tar.extractfile(item) as source, target.open("xb") as dest:
                            while chunk := source.read(512 * 1024):
                                if stop.is_set():
                                    return False
                                dest.write(chunk)
                                percent = 3 + int(src.tell() * 74 / size)
                                if percent > last:
                                    progress("准备识别环境", percent)
                                    last = percent
            (temp / "ready").write_text(expected, encoding="ascii")
            temp.rename(engine)
            try:
                archive.unlink()
            except OSError:
                pass
        finally:
            if temp.exists():
                shutil.rmtree(temp, ignore_errors=True)
    sys.path.insert(0, str(engine))
    return True
