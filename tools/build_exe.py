"""一键构建免安装 exe。

用法（在项目根目录）：

    python tools/build_exe.py

它会：
1. 找到本机的 PyInstaller（可以直接装在当前解释器里，也可以借用别的 Python 安装）
2. 把 PyInstaller 和它的纯 Python 依赖复制到 build/_pylibs，避免污染目标解释器
3. 调用 PyInstaller 生成 dist/YiStarLine转换器.exe（单文件、无控制台、带启动画面）
4. 把 exe、使用说明和示例文件整理进 发布/ 目录，并打成一个 zip
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
STAGE = BUILD / "_pylibs"
DIST = ROOT / "dist"
RELEASE = ROOT / "发布"
APP_NAME = "YiStarLine转换器"

REQUIRED = ("PyInstaller", "altgraph", "packaging", "_pyinstaller_hooks_contrib",
            "win32ctypes", "ordlookup")


def find_site_packages_with_pyinstaller() -> Path | None:
    """在当前解释器和常见安装位置里找带 PyInstaller 的 site-packages。"""
    candidates: list[Path] = []
    for entry in sys.path:
        if entry:
            candidates.append(Path(entry))
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Python"
    if base.exists():
        for child in sorted(base.glob("Python3*")):
            candidates.append(child / "Lib" / "site-packages")
    for path in candidates:
        if (path / "PyInstaller" / "__main__.py").exists():
            return path
    return None


def stage_pyinstaller(source: Path) -> None:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    for name in REQUIRED:
        src = source / name
        if not src.exists():
            print(f"  ! 跳过（源里没有）: {name}")
            continue
        if src.is_dir():
            shutil.copytree(src, STAGE / name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(src, STAGE / name)
    for extra in ("pefile.py", "pefile2.py"):
        candidate = source / extra
        if candidate.exists():
            shutil.copy2(candidate, STAGE / extra)
    print(f"  依赖已就绪: {STAGE}")


def build() -> int:
    source = find_site_packages_with_pyinstaller()
    if source is None:
        print("找不到 PyInstaller。请先执行：pip install pyinstaller")
        return 1
    print(f"使用 PyInstaller: {source}")
    stage_pyinstaller(source)

    env = dict(os.environ)
    env["PYTHONPATH"] = str(STAGE)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if DIST.exists():
        shutil.rmtree(DIST)

    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onefile",
        "--name", APP_NAME,
        "--icon", str(ROOT / "assets" / "app.ico"),
        "--splash", str(ROOT / "assets" / "splash.png"),
        "--add-data", f"{ROOT / 'assets'};assets",
        "--collect-submodules", "yslconvert",
        "--hidden-import", "yslconvert.vendor.yistarline_sso",
        "--collect-all", "lxml",
        "--collect-data", "docx", "--collect-data", "pptx", "--collect-data", "openpyxl",
        "--exclude-module", "tests", "--exclude-module", "numpy",
        "--exclude-module", "pandas", "--exclude-module", "matplotlib",
        "--exclude-module", "scipy",
        str(ROOT / "main.py"),
    ]
    print("正在编译，请稍候……")
    completed = subprocess.run(command, cwd=str(ROOT), env=env)
    if completed.returncode != 0:
        print("编译失败")
        return completed.returncode

    exe = DIST / f"{APP_NAME}.exe"
    if not exe.exists():
        print("没有生成 exe")
        return 1
    print(f"编译完成: {exe} ({exe.stat().st_size / 1024 / 1024:.1f} MB)")
    assemble_release(exe)
    return 0


def assemble_release(exe: Path) -> None:
    if RELEASE.exists():
        shutil.rmtree(RELEASE)
    RELEASE.mkdir(parents=True)
    shutil.copy2(exe, RELEASE / exe.name)
    for name in ("使用说明.txt",):
        source = ROOT / name
        if source.exists():
            shutil.copy2(source, RELEASE / name)
    samples = ROOT / "samples"
    if samples.exists():
        target = RELEASE / "示例文件"
        target.mkdir()
        for item in samples.iterdir():
            if item.is_file() and item.suffix.lower() in {
                ".md", ".csv", ".json", ".yaml", ".png", ".py", ".srt", ".pptx"
            }:
                shutil.copy2(item, target / item.name)
        code_dir = samples / "示例代码"
        if code_dir.exists():
            shutil.copytree(code_dir, target / "示例代码")
    archive = DIST / "YiStarLine文件格式转换器-免安装版.zip"
    root_name = "YiStarLine文件格式转换器"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in RELEASE.rglob("*"):
            if path.is_file():
                zf.write(path, f"{root_name}/{path.relative_to(RELEASE)}")
    print(f"发布包: {RELEASE}")
    print(f"压缩包: {archive} ({archive.stat().st_size / 1024 / 1024:.1f} MB)")


if __name__ == "__main__":
    raise SystemExit(build())
