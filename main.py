"""YiStarLine 文件格式转换器 —— 程序入口。

    python main.py                 # 打开图形界面
    python main.py gui             # 打开图形界面
    python main.py a.docx -t pdf   # 转换单个文件
    python main.py list            # 查看支持的格式

打包成 exe 后：
* 双击（无参数）→ 只显示图形界面，不弹黑色控制台
* 在命令行里带参数运行 → 自动接管父窗口控制台，正常输出文字
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _prepare_console() -> None:
    """尽量把控制台切到 UTF-8，避免中文输出乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass


def _attach_console() -> None:
    """打包成 --windowed 的 exe 后没有控制台；从命令行运行时要接上父窗口。"""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return
    try:
        import ctypes

        kernel = ctypes.windll.kernel32
        if not kernel.AttachConsole(-1):  # ATTACH_PARENT_PROCESS
            return
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        try:
            sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        except OSError:
            pass
    except Exception:
        pass


def _close_splash() -> None:
    """关闭 PyInstaller 的启动画面。"""
    try:
        import pyi_splash  # type: ignore

        pyi_splash.close()
    except Exception:
        pass


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    _prepare_console()
    if args:
        _attach_console()
    try:
        from yslconvert.cli import main as cli_main
    except ImportError as exc:  # 依赖缺失时给出可执行的提示
        _close_splash()
        print("启动失败：缺少依赖模块 ——", exc, file=sys.stderr)
        print("请在命令行执行：pip install -r requirements.txt", file=sys.stderr)
        return 1
    # 依赖已经导入完成，启动画面的使命到此结束。
    # 必须在这里关掉：像 `account --browser` 这种会等用户操作几分钟的命令，
    # 如果等到进程结束才关，屏幕上会一直挂着一个「正在启动」的蓝条。
    _close_splash()
    try:
        return cli_main(args)
    finally:
        _close_splash()


if __name__ == "__main__":
    raise SystemExit(main())
