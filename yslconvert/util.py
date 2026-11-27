"""零散工具函数：编码识别、路径处理、尺寸格式化、临时文件。"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

#: 读取文本时依次尝试的编码（中文环境优先 GB18030）
TEXT_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "big5", "cp1252", "latin-1")


def read_text(path: "Path | str", encoding: str = "") -> tuple[str, str]:
    """读文本并自动识别编码，返回 ``(文本, 实际编码)``。"""
    raw = Path(path).read_bytes()
    if not raw:
        return "", encoding or "utf-8"
    candidates = [encoding] if encoding else list(TEXT_ENCODINGS)
    for enc in candidates:
        try:
            return raw.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def write_text(path: "Path | str", text: str, encoding: str = "utf-8") -> None:
    """写文本。``utf-8-sig`` 会带 BOM，方便 Excel 直接打开中文 CSV。"""
    Path(path).write_bytes(text.encode(encoding, errors="replace"))


def human_size(size: float) -> str:
    """把字节数变成 ``1.2 MB`` 这样的可读字符串。"""
    if size < 0:
        return "-"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.2f} {unit}"
        value /= 1024
    return f"{value:.2f} TB"


def display_width(text: str) -> int:
    """中日韩字符按宽度 2 计算。"""
    width = 0
    for ch in text:
        width += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return width


def pad(text: str, width: int, align: str = "left") -> str:
    gap = max(0, width - display_width(text))
    if align == "right":
        return " " * gap + text
    if align == "center":
        left = gap // 2
        return " " * left + text + " " * (gap - left)
    return text + " " * gap


_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_filename(name: str, fallback: str = "untitled") -> str:
    """去掉文件名中的非法字符，用于从标题生成文件名。"""
    cleaned = _ILLEGAL.sub("_", (name or "").strip()).strip(" .")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:120] or fallback


def unique_path(path: "Path | str", overwrite: bool = False) -> Path:
    """目标文件已存在时自动追加 ``(1)``、``(2)``，除非明确要求覆盖。"""
    target = Path(path)
    if overwrite or not target.exists():
        return target
    stem, suffix = target.stem, target.suffix
    if target.name.lower().endswith(".tar.gz"):
        stem, suffix = target.name[:-7], ".tar.gz"
    for i in range(1, 1000):
        candidate = target.with_name(f"{stem} ({i}){suffix}")
        if not candidate.exists():
            return candidate
    raise OSError(f"无法为 {target} 找到可用的文件名")


def replace_ext(path: "Path | str", ext: str) -> Path:
    """替换扩展名，正确识别 ``.tar.gz``。"""
    p = Path(path)
    name = p.name
    lower = name.lower()
    for compound in (".tar.gz",):
        if lower.endswith(compound):
            return p.with_name(name[: -len(compound)] + "." + ext)
    return p.with_suffix("." + ext)


def ensure_dir(path: "Path | str") -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


@contextmanager
def temp_dir(prefix: str = "ysl-") -> Iterator[Path]:
    """临时目录，退出时自动清理。"""
    with tempfile.TemporaryDirectory(prefix=prefix) as tmp:
        yield Path(tmp)


def slugify(text: str, max_length: int = 60) -> str:
    """生成适合做文件名 / id 的短标识。"""
    text = unicodedata.normalize("NFKD", text or "")
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text, flags=re.UNICODE)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return text[:max_length] or "untitled"


def file_size(path: "Path | str") -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0
