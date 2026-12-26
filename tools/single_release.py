# SPDX-License-Identifier: AGPL-3.0-only
"""构建单文件 EXE 及签名的小更新包。仅在构建机读取受保护的签名密钥。"""
from pathlib import Path
import argparse
import hashlib
import io
import importlib.util
import marshal
import json
import lzma
import os
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from source_release import ROOT, FILES

sys.path.insert(0, str(ROOT))
from shopnote.config import APP_VERSION

CACHE = ROOT / ".tmp/single"
PUBLIC = ROOT / "tools/update-public.xml"
KEY = ROOT / ".release-private/signing.dpapi"
CSC = Path(os.environ.get("SystemRoot", "C:/Windows")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def layer():
    """把界面依赖和大型识别依赖分开。缓存按运行文件内容及更新公钥隔离。"""
    from runtime import runtime_files

    ui, engine = [], []
    prefix = "runtime/Lib/site-packages/"
    for name, file in runtime_files().items():
        if name.startswith(prefix) and not name[len(prefix):].startswith(("PIL/", "pillow", "mss/", "mss-")):
            engine.append((name[len(prefix):], file))
        elif name.startswith("sources/"):
            engine.append((name, file))
        else:
            ui.append((name, file))

    def read(file):
        return file if isinstance(file, bytes) else file.read_bytes()

    def order(pair):
        name, _ = pair
        ext = Path(name).suffix.lower()
        return (0 if ext in (".dll", ".pyd") else 2 if ext in (".onnx", ".bz2") else 1, ext, name)
    engine.sort(key=order)
    digest = hashlib.sha256()
    for name, f in sorted(ui) + engine:
        digest.update(name.encode() + b"\0" + hashlib.sha256(read(f)).digest())
    # 更换启动协议或运行库会使旧版引导程序改用完整包。
    # 缓存键与发布者隔离，避免不同构建的程序共用小包目录。
    digest.update(PUBLIC.read_bytes())
    ident = "r2-" + digest.hexdigest()[:20]
    dest = CACHE / ident
    dest.mkdir(parents=True, exist_ok=True)
    manifest = dest / "layers.json"
    files = [dest / "ui.zip", dest / "engine.tar.xz"]
    cache = json.loads(manifest.read_text()) if manifest.exists() else []
    if all(p.is_file() for p in files) and cache == [sha(p) for p in files] + ["pyc1"]:
        return ident, dest
    # CPython 可直接导入标准库 ZIP，首次启动少创建约 600 个文件。
    lib = io.BytesIO()
    with zipfile.ZipFile(files[0], "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        with zipfile.ZipFile(lib, "w") as stdlib:
            for name, f in ui:
                data = read(f)
                if name.startswith("runtime/Lib/") and not name.startswith("runtime/Lib/site-packages/"):
                    module = name[len("runtime/Lib/"):]
                    stdlib.writestr(module, data)
                    # 只缓存启动时常用的标准库，保留源码，不嵌入构建机绝对路径。
                    if module.endswith(".py") and ("/" not in module or
                            module.startswith(("tkinter/", "logging/", "urllib/", "http/", "json/", "ctypes/"))):
                        code = compile(data, "python312.zip/" + module, "exec")
                        header = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little") + importlib.util.source_hash(data)
                        stdlib.writestr(module + "c", header + marshal.dumps(code))
                    continue
                if name == "runtime/python312._pth":
                    data = b"python312.zip\n" + data
                z.writestr(name, data)
        z.writestr("runtime/python312.zip", lib.getvalue())
    if len(cache) >= 2 and files[1].is_file() and cache[1] == sha(files[1]):
        manifest.write_text(json.dumps([sha(p) for p in files] + ["pyc1"]))
        return ident, dest
    print("building OCR layer", ident, flush=True)
    filters = [{"id": lzma.FILTER_X86}, {"id": lzma.FILTER_LZMA2, "preset": 6, "dict_size": 64 << 20}]
    with lzma.open(files[1], "wb", filters=filters) as stream:
        with tarfile.open(fileobj=stream, mode="w|", format=tarfile.PAX_FORMAT, bufsize=256*1024) as t:
            for name, f in engine:
                info = tarfile.TarInfo(name)
                info.size = f.stat().st_size
                with f.open("rb") as data:
                    t.addfile(info, data)
    manifest.write_text(json.dumps([sha(p) for p in files] + ["pyc1"]))
    return ident, dest


def signer(folder):
    CACHE.mkdir(parents=True, exist_ok=True)
    tool = folder / "sign.exe"
    subprocess.run([CSC, "/nologo", "/r:System.Security.dll", "/out:" + str(tool),
                    str(ROOT / "tools/sign_update.cs")], check=True)
    return tool


def build():
    if sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
        raise RuntimeError("请用 x64 Python 3.12 构建")
    if not KEY.exists() or not PUBLIC.exists():
        raise RuntimeError("请先配置自己的签名密钥，原项目公钥不可用于签名。")
    ident, layers = layer()
    print("runtime", ident, flush=True)
    dest = ROOT / "backups" / APP_VERSION
    dest.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        work = Path(tmp)
        package = work / "ShopNote-App.zip"
        with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for name in FILES:
                if name not in ("setup.bat", "run.bat") and not name.startswith("docs/images/"):
                    archive.write(ROOT / name, name)
        from shopnote.updates import Update, extract_app
        extract_app(package.read_bytes(), work / "test")
        item = Update(APP_VERSION, ident, package.stat().st_size, sha(package))
        signature = subprocess.check_output([signer(work), "sign", KEY, PUBLIC],
                                            input=item.message(), text=True).strip()
        manifest = work / "ShopNote-update.json"
        manifest.write_text(json.dumps(dict(version=APP_VERSION, runtime=ident, size=item.size,
                                             sha256=item.digest, signature=signature), indent=2), "ascii")
        artifacts = [manifest, package]
        exe = work / "ShopNote.exe"
        resources = {"ui.zip": layers / "ui.zip", "engine.tar.xz": layers / "engine.tar.xz",
                     "app.zip": package, "public.xml": PUBLIC}
        for name, text in [("engine-hash", sha(resources["engine.tar.xz"])),
                           ("runtime-id", ident), ("version", APP_VERSION)]:
            resources[name] = work / name
            resources[name].write_text(text, "ascii")
        subprocess.run([CSC, "/nologo", "/target:winexe", "/platform:x64", "/optimize+",
                        "/codepage:65001", "/r:System.IO.Compression.dll",
                        "/r:System.IO.Compression.FileSystem.dll",
                        "/win32icon:" + str(ROOT / "assets/icon.ico"),
                        *[f"/resource:{p},{key}" for key, p in resources.items()],
                        "/out:" + str(exe), str(ROOT / "tools/single.cs")], check=True)
        subprocess.run([exe, "--verify", item.message(), signature], check=True)
        checksum = work / "ShopNote.exe.sha256"
        checksum.write_text(sha(exe) + "  ShopNote.exe\n", "ascii")
        artifacts.extend([exe, checksum])
        for f in artifacts:
            print(f.name, f.stat().st_size)
            os.replace(f, dest / f.name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--init-key", action="store_true")
    args = parser.parse_args()
    if args.init_key:
        subprocess.run([signer(CACHE), "init", KEY, PUBLIC], check=True)
    else:
        build()
