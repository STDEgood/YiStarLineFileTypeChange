"""转换器注册辅助函数。

所有转换函数统一成三种签名，由这里适配成注册表要求的
``func(输入, 输出, 选项)``：

* 读取器  ``read(path, opts) -> 模型``
* 写入器  ``write(model, path, opts) -> None``
* 直转器  ``convert(src, dst, opts) -> None``
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ..registry import DATA, DATASET, DOC, IMAGE, registry

ReadFunc = Callable[[Path, Any], Any]
WriteFunc = Callable[[Any, Path, Any], None]
DirectFunc = Callable[[Path, Path, Any], None]


def reader(ext: str, func: ReadFunc, label: str = "") -> None:
    """注册 ``ext -> @doc`` 读取器。"""
    registry.register(
        ext,
        DOC,
        lambda value, _out, opts: func(value, opts),
        label=label or f"读取 {ext.upper()}",
    )


def writer(ext: str, func: WriteFunc, label: str = "") -> None:
    """注册 ``@doc -> ext`` 写入器。"""
    registry.register(
        DOC,
        ext,
        lambda value, out, opts: func(value, out, opts),
        label=label or f"写入 {ext.upper()}",
    )


def table_reader(ext: str, func: ReadFunc, label: str = "") -> None:
    registry.register(
        ext,
        DATASET,
        lambda value, _out, opts: func(value, opts),
        label=label or f"读取 {ext.upper()} 表格",
    )


def table_writer(ext: str, func: WriteFunc, label: str = "") -> None:
    registry.register(
        DATASET,
        ext,
        lambda value, out, opts: func(value, out, opts),
        label=label or f"写入 {ext.upper()} 表格",
    )


def data_reader(ext: str, func: ReadFunc, label: str = "") -> None:
    registry.register(
        ext,
        DATA,
        lambda value, _out, opts: func(value, opts),
        label=label or f"解析 {ext.upper()}",
    )


def data_writer(ext: str, func: WriteFunc, label: str = "") -> None:
    registry.register(
        DATA,
        ext,
        lambda value, out, opts: func(value, out, opts),
        label=label or f"生成 {ext.upper()}",
    )


def image_reader(ext: str, func: ReadFunc, label: str = "") -> None:
    registry.register(
        ext,
        IMAGE,
        lambda value, _out, opts: func(value, opts),
        label=label or f"打开 {ext.upper()}",
    )


def direct(src: str, dst: str, func: DirectFunc, label: str = "") -> None:
    """注册直接转换 ``src -> dst``。"""
    registry.register(
        src,
        dst,
        lambda value, out, opts: func(value, out, opts),
        label=label or f"{src.upper()} -> {dst.upper()}",
    )


def pair_matrix(
    sources: list[str],
    targets: list[str],
    func: DirectFunc,
    label: str = "{src} -> {dst}",
) -> None:
    """为一组格式两两注册同一个直转函数。"""
    for src in sources:
        for dst in targets:
            if src == dst:
                continue
            direct(src, dst, func, label=label.format(src=src.upper(), dst=dst.upper()))
