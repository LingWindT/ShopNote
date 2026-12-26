# SPDX-License-Identifier: AGPL-3.0-only
"""从当前虚拟环境收集锁定的运行依赖和随附声明。"""
from importlib import metadata
import hashlib
import os
from pathlib import Path
import sys
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from source_release import ROOT

BASE = Path(sys.base_prefix)
SITE = Path(sys.prefix) / "Lib/site-packages"
GEOS_SOURCE = ROOT / ".tmp/geos-3.14.1.tar.bz2"
GEOS_SHA256 = "3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716"


def dependencies():
    packages = {}
    def add(req):
        if req.marker and not req.marker.evaluate():
            return
        name = canonicalize_name(req.name)
        package = packages.get(name) or metadata.distribution(name)
        if package.version not in req.specifier:
            raise ValueError(f"{req} 与已安装的 {package.version} 不符，请运行 setup.bat")
        if name in packages:
            return
        packages[name] = package
        for dep in package.requires or ():
            add(Requirement(dep))
    for line in (ROOT / "requirements.txt").read_text("utf8").splitlines():
        if line and not line.startswith("#"):
            add(Requirement(line))
    return packages


def geos_source():
    if not GEOS_SOURCE.is_file():
        GEOS_SOURCE.parent.mkdir(exist_ok=True, parents=True)
        with urlopen("https://download.osgeo.org/geos/" + GEOS_SOURCE.name, timeout=60) as response:
            data = response.read(32 << 20)
        if hashlib.sha256(data).hexdigest() != GEOS_SHA256:
            raise ValueError("GEOS 源码校验失败")
        GEOS_SOURCE.write_bytes(data)
    if hashlib.sha256(GEOS_SOURCE.read_bytes()).hexdigest() != GEOS_SHA256:
        raise ValueError(f"请检查 {GEOS_SOURCE} 的 SHA-256")
    return GEOS_SOURCE


def runtime_files():
    if (sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32 or os.name != "nt"
            or BASE == Path(sys.prefix)):
        raise RuntimeError("请使用项目 Windows x64 Python 3.12 虚拟环境")
    import shapely
    if shapely.geos_version_string != "3.14.1" or shapely.__version__ != "2.2.0":
        raise RuntimeError("请同步更新 GEOS 源码及随附说明")
    files = {}
    def put(file, name):
        if name in files:
            raise ValueError(f"重复的运行文件 {name}")
        files[name] = file

    site = SITE.resolve()
    packages = dependencies()
    for name in ("python.exe", "pythonw.exe", "python312.dll", "python3.dll", "LICENSE.txt"):
        put(BASE / name, "runtime/" + name)
    # 仅保留 Python 发行包自带的运行文件，不从 Windows 系统目录抓取 DLL。
    for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
        put(BASE / name, "runtime/" + name)
    put(geos_source(), "sources/" + GEOS_SOURCE.name)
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
    put(b"Lib\nDLLs\nLib/site-packages\n.\n", "runtime/python312._pth")
    versions = [f"CPython {sys.version.split()[0]}"]
    for name, package in sorted(packages.items()):
        versions.append(f"{name}=={package.version}")
        for path in package.files:
            if (".." in path.parts or "__pycache__" in path.parts
                    or path.suffix in (".pyc", ".pyo") or path.name in ("direct_url.json", "RECORD")
                    or path.name.startswith("opencv_videoio_ffmpeg")):
                continue
            f = path.locate().resolve()
            if not f.is_relative_to(site):
                raise ValueError(path)
            put(f, "runtime/Lib/site-packages/" + str(path))
    put(("\n".join(versions) + "\n").encode(), "runtime/versions.txt")
    return files
