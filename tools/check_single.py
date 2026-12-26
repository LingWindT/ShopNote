# SPDX-License-Identifier: AGPL-3.0-only
"""离线验收：验证成品签名、模拟 GitHub 小包、启动失败回退和二次启动。"""
from pathlib import Path
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from shopnote import config, updates, installation
from shopnote.settings import Settings, save_settings
from single_release import CSC


def run():
    release = ROOT / "backups" / config.APP_VERSION
    exe = release / "ShopNote.exe"
    meta = json.loads((release / updates.MANIFEST).read_bytes())
    assert meta["version"] == config.APP_VERSION
    with zipfile.ZipFile(release / updates.PACKAGE) as archive:
        for name in archive.namelist():
            assert not name.startswith(("runtime/", "data/", "."))
            assert archive.read(name) == (ROOT / name).read_bytes(), name
    (ROOT / ".tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / ".tmp") as sandbox:
        cwd = Path(sandbox)
        home = cwd / "ShopNote"
        bundle = home / "bundles" / meta["runtime"]
        old = "0.9.99"
        previous = bundle / "apps" / old
        previous.mkdir(parents=True)
        (previous / "app.py").write_text("# offline", "ascii")
        (previous / ".shopnote-app").write_text(old, "ascii")
        installation.confirm_start(bundle, old)
        (bundle / "base").mkdir()
        (bundle / "engine").mkdir()
        (bundle / "engine/ready").write_text("keep", "ascii")
        save_settings(Settings(theme="night", capture_hotkey="Alt+5"), home / "data/settings.json")
        (home / "data/presets.json").write_text('{"presets":[{"star_code":"ABC12345"}]}')
        before = {p: p.read_bytes() for p in (home / "data").glob("*")}

        # 与成品使用完全相同的版本选择逻辑，测试用引导器不内置运行库，也不启动程序。
        launcher = cwd / "launcher.exe"
        (cwd / "version").write_text(old, "ascii")
        (cwd / "runtime-id").write_text(meta["runtime"], "ascii")
        subprocess.run([CSC, "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
                        "/r:System.IO.Compression.dll", "/r:System.IO.Compression.FileSystem.dll",
                        "/resource:version,version", "/resource:runtime-id,runtime-id",
                        "/out:launcher.exe", ROOT / "tools/single.cs"], cwd=cwd, check=True)

        def start():
            return subprocess.check_output([launcher, "--check-unpack"], cwd=cwd, text=True).strip()

        def offline(url, limit, cancel):
            if url == updates.LATEST:
                return json.dumps({"tag_name": "v" + meta["version"], "assets": [
                    {"name": updates.MANIFEST}, {"name": updates.PACKAGE}]})
            asset = url.rsplit("/", 1)[1]
            assert asset in (updates.MANIFEST, updates.PACKAGE)
            return (release / asset).read_bytes()

        with patch.object(socket.socket, "connect", side_effect=AssertionError("offline")), \
             patch.dict(os.environ, SHOPNOTE_EXE=str(exe)), \
             patch.object(config, "ROOT_DIR", previous), patch.object(config, "SINGLE", True), \
             patch.object(config, "APP_VERSION", old), patch.object(updates, "fetch", side_effect=offline):
            cancel = threading.Event()
            update = updates.check(cancel)
            assert not updates.verify(update._replace(size=update.size + 1), meta["signature"])
            assert start() == old
            updates.stage(update, cancel)
            assert start() == update.number
            # 模拟尚未完成识别引擎初始化就退出。
            assert start() == old
            installation.confirm_start(bundle, old)
            updates.stage(update, cancel)
            assert start() == update.number
            installation.confirm_start(bundle, update.number)
            assert start() == update.number
            assert previous.is_dir()
            # 模拟下一次兼容升级，旧 EXE 不能把清掉的初始版本再解压回来。
            newer = str(int(update.number.split(".")[0]) + 1) + ".0.0"
            later = previous.parent / newer
            later.mkdir()
            (later / ".shopnote-app").write_text(newer)
            (later / "app.py").touch()
            (bundle / "pending.txt").write_text(newer)
            assert start() == newer
            installation.confirm_start(bundle, newer)
            assert not previous.exists()
            assert start() == newer
            assert {p.name for p in previous.parent.iterdir()} == {update.number, newer}
        assert all(path.read_bytes() == value for path, value in before.items())
        assert (bundle / "engine/ready").read_text() == "keep"
        print("Verified application files, real signature, activation, rollback, settings and presets.")


if __name__ == "__main__":
    run()
