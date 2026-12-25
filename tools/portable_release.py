# SPDX-License-Identifier: AGPL-3.0-only
"""在项目的 Python 3.12 x64 虚拟环境中构建便携发布包。"""
from importlib import metadata
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from source_release import FILES, ROOT

sys.path.insert(0, str(ROOT))
from shopnote.config import APP_VERSION

BASE = Path(sys.base_prefix)
SITE = Path(sys.prefix) / "Lib/site-packages"
NAME = "ShopNote-Portable-win64"  # 保持 GitHub latest/download 链接稳定
GEOS_SOURCE = ROOT / ".tmp/geos-3.14.1.tar.bz2"
GEOS_SHA256 = "3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716"


def dependencies():
    packages = {}
    def add(req):
        if req.marker and not req.marker.evaluate():
            return
        name = canonicalize_name(req.name)
        if name in packages:
            return
        package = metadata.distribution(name)
        if package.version not in req.specifier:
            raise ValueError(str(req))
        packages[name] = package
        for dep in package.requires or ():
            add(Requirement(dep))
    for line in (ROOT / "requirements.txt").read_text("utf8").splitlines():
        if line and not line.startswith("#"):
            add(Requirement(line))
    return packages


def build():
    if (sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32 or os.name != "nt"
            or BASE == Path(sys.prefix)):
        raise RuntimeError("请使用项目 Windows x64 Python 3.12 虚拟环境")
    import shapely
    if shapely.geos_version_string != "3.14.1" or shapely.__version__ != "2.2.0":
        raise RuntimeError("请同步更新 GEOS 源码及便携版说明")
    if not GEOS_SOURCE.is_file() or hashlib.sha256(GEOS_SOURCE.read_bytes()).hexdigest() != GEOS_SHA256:
        raise RuntimeError(f"请从 https://download.osgeo.org/geos/{GEOS_SOURCE.name} 下载源码到 {GEOS_SOURCE} 并核对校验值")
    dest = ROOT / "backups" / APP_VERSION
    dest.mkdir(exist_ok=True)
    packages = dependencies()
    with tempfile.TemporaryDirectory(dir=dest) as temp:
        exe = Path(temp) / "ShopNote.exe"
        csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([csc, "/nologo", "/target:winexe", "/optimize+", "/codepage:65001",
                        "/win32icon:" + str(ROOT / "assets/icon.ico"), "/out:" + str(exe), ROOT / "tools/portable.cs"],
                       cwd=ROOT, check=True)
        archive = Path(temp) / (NAME + ".zip")
        with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=6) as z:
            def put(file, name):
                z.write(file, "ShopNote/" + name)
            put(exe, "ShopNote.exe")
            put(ROOT / "tools/便携版说明.txt", "使用说明.txt")
            for name in (*FILES, "tools/portable.cs", "tools/portable_release.py",
                         "tools/便携版说明.txt", "tools/source_release.py"):
                if name not in ("ShopNote.exe", "setup.bat", "run.bat"):
                    put(ROOT / name, "app/" + name)
            for name in ("python.exe", "pythonw.exe", "python312.dll", "python3.dll", "LICENSE.txt"):
                put(BASE / name, "runtime/" + name)
            # 仅保留 Python 发行包自带的运行文件，不从 Windows 系统目录抓取 DLL。
            for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
                put(BASE / name, "runtime/" + name)
            put(GEOS_SOURCE, "sources/" + GEOS_SOURCE.name)
            for sub in ("DLLs", "Lib", "tcl/tcl8", "tcl/tcl8.6", "tcl/tk8.6"):
                for f in sorted((BASE / sub).rglob("*")):
                    path = f.relative_to(BASE)
                    if not f.is_file() or set(path.parts) & {
                        "__pycache__", "site-packages", "ensurepip", "test", "tests", "idlelib",
                        "turtledemo", "demos", "venv", "tkinter.test"
                    }:
                        continue
                    if f.suffix in (".pyc", ".pyo", ".log") or f.name.startswith(("_test", "_ctypes_test")):
                        continue
                    if sub == "Lib" and f.suffix not in (".py", ".txt", ".pem", ".pickle", ".gram"):
                        continue
                    put(f, "runtime/" + path.as_posix())
            z.writestr("ShopNote/runtime/python312._pth", "Lib\nDLLs\nLib/site-packages\n.\n")
            versions = [f"CPython {sys.version.split()[0]}"]
            for name, package in sorted(packages.items()):
                versions.append(f"{name}=={package.version}")
                for path in package.files:
                    if (".." in path.parts or "__pycache__" in path.parts
                            or path.suffix in (".pyc", ".pyo") or path.name == "direct_url.json"
                            or path.name.startswith("opencv_videoio_ffmpeg")):
                        continue
                    f = path.locate().resolve()
                    if not f.is_relative_to(SITE.resolve()):
                        raise ValueError(path)
                    put(f, "runtime/Lib/site-packages/" + str(path))
            z.writestr("ShopNote/runtime/versions.txt", "\n".join(versions) + "\n")
        with ZipFile(archive) as z:
            assert z.testzip() is None
            assert len(z.namelist()) == len(set(z.namelist()))
            print(len(z.namelist()), "files,", sum(i.file_size for i in z.infolist()), "bytes unpacked")
        target = dest / archive.name
        os.replace(archive, target)
        with target.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        target.with_suffix(".zip.sha256").write_text(digest + "  " + target.name + "\n", "ascii")
        print(target, target.stat().st_size, digest)


if __name__ == "__main__":
    build()
