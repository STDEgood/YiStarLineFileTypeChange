"""转换执行器：识别格式、规划路径、执行转换。

对外主要用到三个函数：

* :func:`detect`        识别文件格式
* :func:`convert`       转换单个文件（出错抛异常）
* :func:`safe_convert`  转换单个文件（出错返回失败结果，不抛异常）
"""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import formats
from .converters import register_all, skipped_modules
from .errors import (
    ConversionFailedError,
    ConversionNotSupportedError,
    InvalidInputError,
    UnsupportedFormatError,
)
from .registry import DATA, DATASET, DOC, IMAGE, VIRTUAL_NODES, Edge, Options, registry
from .util import ensure_dir, replace_ext, unique_path

register_all()


# --------------------------------------------------------------------------
# 结果
# --------------------------------------------------------------------------
@dataclass
class Result:
    """一次转换的结果。"""

    source: Path
    target: Path | None = None
    source_ext: str = ""
    target_ext: str = ""
    route: str = ""
    elapsed: float = 0.0
    ok: bool = True
    error: str = ""
    hint: str = ""

    @property
    def target_size(self) -> int:
        if self.target and self.target.exists():
            try:
                return self.target.stat().st_size
            except OSError:
                return 0
        return 0

    def __str__(self) -> str:
        if not self.ok:
            return f"失败  {self.source.name}: {self.error}"
        return (
            f"成功  {self.source.name} -> {self.target.name if self.target else '?'} "
            f"({self.elapsed:.2f}s)"
        )


# --------------------------------------------------------------------------
# 格式识别
# --------------------------------------------------------------------------
_MAGIC: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"%PDF", "pdf"),
    (b"\x1f\x8b", "gz"),
    (b"BZh", "bz2"),
    (b"\xfd7zXZ\x00", "xz"),
    (b"BM", "bmp"),
    (b"II*\x00", "tif"),
    (b"MM\x00*", "tif"),
    (b"ID3", "mp3"),
    (b"\xff\xfb", "mp3"),
    (b"\xff\xf3", "mp3"),
    (b"\xff\xf2", "mp3"),
    (b"OggS", "ogg"),
    (b"fLaC", "flac"),
    (b"\x00\x00\x01\x00", "ico"),
    (b"\x00\x00\x00\x0cjP  \r\n\x87\n", "jp2"),
)


def sniff(path: "Path | str") -> str:
    """按文件头猜测格式，猜不出返回空串。"""
    p = Path(path)
    try:
        with p.open("rb") as handle:
            head = handle.read(32)
    except OSError:
        return ""
    for magic, ext in _MAGIC:
        if head.startswith(magic):
            return ext
    if head[:4] == b"RIFF" and len(head) >= 12:
        kind = head[8:12]
        if kind == b"WEBP":
            return "webp"
        if kind == b"WAVE":
            return "wav"
        if kind == b"AVI ":
            return "avi"
    if head[:4] == b"PK\x03\x04":
        return _sniff_zip(p)
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tif"
    if head[:2] == b"\xff\xd8":
        return "jpg"
    return ""


def _sniff_zip(path: Path) -> str:
    import zipfile

    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            lowered = [n.lower() for n in names]
            if any(n.startswith("word/") for n in lowered):
                return "docx"
            if any(n.startswith("xl/") for n in lowered):
                return "xlsx"
            if any(n.startswith("ppt/") for n in lowered):
                return "pptx"
            if "mimetype" in lowered:
                try:
                    mime = archive.read("mimetype").decode("ascii", "ignore")
                    if "epub" in mime:
                        return "epub"
                except KeyError:
                    pass
            return "zip"
    except Exception:
        return "zip"


def detect(path: "Path | str") -> str:
    """识别文件格式：先看扩展名，再退回文件头。"""
    p = Path(path)
    ext = formats.ext_of(p)
    if ext and formats.get(ext):
        return ext
    guessed = sniff(p)
    if guessed:
        return guessed
    raise UnsupportedFormatError(
        f"无法识别 {p.name} 的格式",
        hint="请确认文件扩展名，或换一个已知格式的文件。",
    )


# --------------------------------------------------------------------------
# 规划与执行
# --------------------------------------------------------------------------
def plan(source_ext: str, target_ext: str, max_cost: float = 2.6) -> list:
    """规划转换路径。"""
    src = formats.normalize(source_ext)
    dst = formats.normalize(target_ext)
    path = registry.find_path(src, dst, max_cost=max_cost)
    if path is None:
        raise ConversionNotSupportedError(
            f"不支持 {src.upper()} 转换为 {dst.upper()}",
            hint=f"可以用 `list --from {src}` 查看这个格式支持的转换目标。",
        )
    return path


def supported_targets(source_ext: str) -> list[str]:
    return registry.targets(formats.normalize(source_ext))


def supported_sources(target_ext: str) -> list[str]:
    return registry.sources(formats.normalize(target_ext))


def _ext_for(node: str) -> str:
    return "bin" if node in VIRTUAL_NODES else node


def execute(source: Path, target: Path, path: Sequence, opts: Options) -> None:
    """按规划好的路径执行转换。"""
    if not path:
        return
    if len(path) == 1 and not path[0].virtual:
        path[0].func(source, target, opts)
        return
    with tempfile.TemporaryDirectory(prefix="ysl-step-") as tmp:
        value: Any = source
        for index, edge in enumerate(path):
            is_last = index == len(path) - 1
            out = target if is_last else Path(tmp) / f"{index:02d}.{_ext_for(edge.dst)}"
            produced = edge.func(value, out, opts)
            value = produced if edge.dst in VIRTUAL_NODES else out


def convert(
    source: "Path | str",
    target: "Path | str | None" = None,
    to: str | None = None,
    options: Options | None = None,
) -> Result:
    """转换单个文件。``target`` 为空时自动生成同目录同名的新文件。"""
    src = Path(source).expanduser()
    if not src.exists():
        raise InvalidInputError(f"文件不存在：{src}")
    if src.is_dir():
        raise InvalidInputError(f"{src.name} 是文件夹，不是文件")
    if src.stat().st_size == 0:
        raise InvalidInputError(f"{src.name} 是空文件，无法转换")

    opts = options or Options()
    start = time.time()
    src_ext = detect(src)
    dst_ext = formats.normalize(to) if to else (formats.ext_of(target) if target else "")
    if not dst_ext:
        raise UnsupportedFormatError("没有指定目标格式")
    fmt = formats.get(dst_ext)
    if fmt is None:
        raise UnsupportedFormatError(
            f"不认识目标格式 .{dst_ext}",
            hint="运行 `list` 查看所有支持的格式。",
        )

    path = plan(src_ext, dst_ext)
    if src_ext == dst_ext:
        # 同格式：优先用专门的"重新整理"函数，否则走「读入模型 → 写回」
        normalizer = registry.get_normalizer(src_ext)
        if normalizer is not None:
            path = [Edge(src_ext, dst_ext, normalizer, label="重新整理")]
        else:
            normal = registry.find_normalize_path(src_ext)
            if normal is None:
                raise ConversionNotSupportedError(
                    f"源文件已经是 .{src_ext} 格式，无需转换",
                    hint="换一个目标格式，或直接用文件管理器另存为。",
                )
            path = normal
    derived = target is None
    if derived:
        dst = unique_path(replace_ext(src, dst_ext), overwrite=opts.overwrite)
    else:
        dst = Path(target).expanduser()
        if dst.is_dir():
            dst = dst / replace_ext(src, dst_ext).name
        ensure_dir(dst.parent)

    try:
        execute(src, dst, path, opts)
    except (ConversionFailedError, ConversionNotSupportedError, InvalidInputError):
        raise
    except Exception as exc:  # 把底层异常包装成统一错误
        raise ConversionFailedError(
            f"转换失败：{exc.__class__.__name__}: {exc}",
            hint="如果文件损坏或格式特殊，可以尝试先转成中间格式（如 txt / md）。",
        ) from exc

    if not dst.exists():
        raise ConversionFailedError("转换没有生成目标文件")
    return Result(
        source=src,
        target=dst,
        source_ext=src_ext,
        target_ext=dst_ext,
        route=registry.describe_path(path),
        elapsed=time.time() - start,
    )


def safe_convert(
    source: "Path | str",
    target: "Path | str | None" = None,
    to: str | None = None,
    options: Options | None = None,
) -> Result:
    """与 :func:`convert` 相同，但不抛异常。"""
    src = Path(source).expanduser()
    start = time.time()
    try:
        return convert(src, target, to, options)
    except Exception as exc:
        message = getattr(exc, "message", None) or str(exc)
        hint = getattr(exc, "hint", "")
        return Result(
            source=src,
            source_ext=formats.ext_of(src),
            target_ext=formats.normalize(to or "") if to else "",
            elapsed=time.time() - start,
            ok=False,
            error=message,
            hint=hint,
        )


def convert_many(
    sources: Iterable["Path | str"],
    to: str,
    outdir: "Path | str | None" = None,
    options: Options | None = None,
    on_progress: Callable[[int, int, Result], None] | None = None,
) -> list[Result]:
    """批量转换到同一个目标格式。"""
    files = [Path(item) for item in sources]
    out_path = ensure_dir(outdir) if outdir else None
    results: list[Result] = []
    total = len(files)
    for index, src in enumerate(files, start=1):
        target = None
        if out_path is not None:
            target = out_path / replace_ext(src, formats.normalize(to)).name
        result = safe_convert(src, target=target, to=to, options=options)
        results.append(result)
        if on_progress:
            on_progress(index, total, result)
    return results


# --------------------------------------------------------------------------
# 信息展示辅助
# --------------------------------------------------------------------------
def formats_by_family() -> dict[str, list[formats.Format]]:
    grouped: dict[str, list[formats.Format]] = {}
    for ext in formats.all_exts():
        fmt = formats.FORMATS[ext]
        grouped.setdefault(fmt.family, []).append(fmt)
    ordered: dict[str, list[formats.Format]] = {}
    for family in formats.FAMILY_ORDER:
        if family in grouped:
            ordered[family] = sorted(grouped.pop(family), key=lambda f: f.ext)
    for family, items in grouped.items():
        ordered[family] = sorted(items, key=lambda f: f.ext)
    return ordered


def dependency_report() -> dict[str, str]:
    """返回缺失的可选依赖，用于界面提示。"""
    return dict(skipped_modules())
