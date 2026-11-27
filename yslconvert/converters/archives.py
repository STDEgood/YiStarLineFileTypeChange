"""压缩包格式互转：ZIP / TAR / TAR.GZ 互打包，GZ / BZ2 / XZ 互压缩。"""

from __future__ import annotations

import bz2
import gzip
import lzma
import shutil
import tarfile
import zipfile
from pathlib import Path

from .. import formats
from ..registry import Options
from ..util import file_size

CONTAINERS = ("zip", "tar", "tar.gz")
STREAMS = ("gz", "bz2", "xz")


# --------------------------------------------------------------------------
# 打包类
# --------------------------------------------------------------------------
def repack(src: Path, dst: Path, opts: Options) -> None:
    """把一个压缩包里的内容重新打包成另一种压缩包格式。"""
    target = formats.ext_of(dst)
    members = _read_members(src)
    if target == "zip":
        with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name, data in members:
                archive.writestr(name, data)
        return
    mode = "w:gz" if target == "tar.gz" else "w"
    with tarfile.open(dst, mode) as archive:
        for name, data in members:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mtime = int(Path(src).stat().st_mtime)
            info.mode = 0o644
            import io

            archive.addfile(info, io.BytesIO(data))


def _read_members(path: Path) -> list[tuple[str, bytes]]:
    ext = formats.ext_of(path)
    members: list[tuple[str, bytes]] = []
    if ext == "zip":
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                members.append((info.filename, archive.read(info)))
        return members
    mode = "r:gz" if ext == "tar.gz" or _looks_like_tar_gz(path) else "r:*"
    try:
        with tarfile.open(path, mode) as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                handle = archive.extractfile(member)
                if handle is None:
                    continue
                members.append((member.name, handle.read()))
    except tarfile.TarError as exc:
        raise ValueError(f"无法读取压缩包：{exc}") from exc
    return members


def _looks_like_tar_gz(path: Path) -> bool:
    with path.open("rb") as handle:
        return handle.read(2) == b"\x1f\x8b"


# --------------------------------------------------------------------------
# 单文件压缩
# --------------------------------------------------------------------------
def recompress(src: Path, dst: Path, opts: Options) -> None:
    """GZ / BZ2 / XZ 之间转换。"""
    data = _read_stream(src)
    target = formats.ext_of(dst)
    if target == "gz":
        with gzip.open(dst, "wb", compresslevel=6) as handle:
            handle.write(data)
    elif target == "bz2":
        with bz2.open(dst, "wb", compresslevel=9) as handle:
            handle.write(data)
    elif target == "xz":
        with lzma.open(dst, "wb", preset=6) as handle:
            handle.write(data)
    else:
        raise ValueError(f"不支持的压缩格式 .{target}")


def _read_stream(path: Path) -> bytes:
    ext = formats.ext_of(path)
    if ext == "gz":
        with gzip.open(path, "rb") as handle:
            return handle.read()
    if ext == "bz2":
        with bz2.open(path, "rb") as handle:
            return handle.read()
    if ext == "xz":
        with lzma.open(path, "rb") as handle:
            return handle.read()
    return Path(path).read_bytes()


def archive_info(path: Path) -> dict[str, str]:
    ext = formats.ext_of(path)
    try:
        if ext == "zip":
            with zipfile.ZipFile(path) as archive:
                count = len([i for i in archive.infolist() if not i.is_dir()])
                return {"条目数": str(count), "大小": f"{file_size(path)} 字节"}
        if ext in ("tar", "tar.gz"):
            with tarfile.open(path, "r:*") as archive:
                count = len([m for m in archive.getmembers() if m.isfile()])
                return {"条目数": str(count), "大小": f"{file_size(path)} 字节"}
    except Exception:
        pass
    return {"大小": f"{file_size(path)} 字节"}


def copy_file(src: Path, dst: Path, opts: Options) -> None:
    shutil.copyfile(src, dst)


def register() -> None:
    from .base import direct

    for src in CONTAINERS:
        for dst in CONTAINERS:
            if src != dst:
                direct(src, dst, repack, label=f"{src.upper()} -> {dst.upper()}")
    for src in STREAMS:
        for dst in STREAMS:
            if src != dst:
                direct(src, dst, recompress, label=f"{src.upper()} -> {dst.upper()}")
