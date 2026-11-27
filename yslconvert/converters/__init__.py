"""所有转换器的注册入口。

每个子模块提供 ``register()``，导入失败时（缺依赖或未安装对应库）会被记录
到 :func:`skipped_modules`，界面上会给用户提示，而不会让程序崩掉。
"""

from __future__ import annotations

import importlib

from ..registry import registry  # noqa: F401  (便于外部导入)
from . import bridges

_REGISTERED: list[str] = []
_SKIPPED: dict[str, str] = {}
_DONE = False

#: 注册顺序即光模块顺序；同名边的后注册者覆盖先注册者
_MODULES = (
    "textfmt",
    "markdown",
    "htmlfmt",
    "docx_io",
    "pptx_io",
    "slides",
    "pdffmt",
    "epub",
    "tabular",
    "datafmt",
    "images",
    "archives",
    "media",
    "code",
    "binaries",
    "sqlitedb",
    "subtitles",
    "pim",
    "packaging",
)


def register_all() -> None:
    """注册全部转换器（幂等）。"""
    global _DONE
    if _DONE:
        return
    _DONE = True
    bridges.register()
    for name in _MODULES:
        try:
            module = importlib.import_module(f"{__name__}.{name}")
        except ImportError as exc:
            _SKIPPED[name] = f"缺少依赖：{exc}"
            continue
        except Exception as exc:  # pragma: no cover - 防御性
            _SKIPPED[name] = f"导入失败：{type(exc).__name__}: {exc}"
            continue
        register = getattr(module, "register", None)
        if register is None:
            continue
        try:
            register()
            _REGISTERED.append(name)
        except Exception as exc:  # pragma: no cover - 防御性
            _SKIPPED[name] = f"注册失败：{type(exc).__name__}: {exc}"


def registered_modules() -> list[str]:
    register_all()
    return list(_REGISTERED)


def skipped_modules() -> dict[str, str]:
    register_all()
    return dict(_SKIPPED)
