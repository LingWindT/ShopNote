"""单文件环境。程序、离线依赖和个人数据分别保存。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import config


def bundle():
    # .../bundles/<runtime-id>/apps/<version>/app.py
    return config.ROOT_DIR.parent.parent


VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}")


def _version_at(path):
    try:
        value = path.read_text("ascii").strip()
        return value if VERSION.fullmatch(value) else ""
    except (FileNotFoundError, UnicodeError):
        return ""


def _mark(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(value, "ascii")
    os.replace(temp, path)


def _prune_apps(root, current):
    """只清理本运行环境创建的版本目录，跳过链接、个人数据及待更新版本。"""
    apps = root / "apps"
    if apps.is_symlink() or apps.is_junction() or apps.resolve().parent != root.resolve():
        return
    keep = {current, _version_at(root / "previous.txt"), _version_at(root / "pending.txt")}
    for folder in apps.iterdir():
        if folder.name in keep or not VERSION.fullmatch(folder.name):
            continue
        if (folder.is_symlink() or folder.is_junction() or not folder.is_dir()
                or folder.resolve().parent != apps.resolve() or (folder / "data").exists()
                or _version_at(folder / ".shopnote-app") != folder.name):
            continue
        shutil.rmtree(folder)


def confirm_start(root, version):
    """主界面和 OCR 就绪后才切换版本，保留上一次真正启动成功的版本。"""
    trial = root / "trial.txt"
    active = root / "active.txt"
    if trial.exists() and _version_at(trial) != version:
        return
    previous = _version_at(active)
    if previous and previous != version:
        _mark(root / "previous.txt", previous)
    if trial.exists():
        os.replace(trial, active)
    elif previous != version:
        _mark(active, version)
    try:
        _prune_apps(root, version)
    except OSError:
        # 文件被占用时下次启动再清理，不能把已完成的更新报告为失败。
        pass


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
