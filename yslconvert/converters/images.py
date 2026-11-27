"""图片格式转换（依赖 Pillow）。

位图之间的转换两两注册；图片还可以转成 PDF，或者作为图片块进入文档模型
（于是 png -> docx / html / epub 也自动可用）。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from .. import formats
from ..model import Block, Doc
from ..registry import DOC, Options, registry
from ..util import unique_path

#: 扩展名 -> Pillow 格式名
PIL_FORMAT = {
    "png": "PNG",
    "jpg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "gif": "GIF",
    "tif": "TIFF",
    "ico": "ICO",
    "ppm": "PPM",
    "tga": "TGA",
    "jp2": "JPEG2000",
    "avif": "AVIF",
    "psd": "PSD",
}

#: 不支持透明通道的目标格式
_OPAQUE = {"JPEG", "BMP", "PPM"}

_ANIMATED = {"GIF", "WEBP", "PNG"}


def _capabilities() -> tuple[list[str], list[str]]:
    """按当前 Pillow 构建实际支持的能力过滤格式。"""
    try:
        Image.init()
    except Exception:  # pragma: no cover
        pass
    readable = [ext for ext, fmt in PIL_FORMAT.items() if fmt in Image.OPEN]
    writable = [ext for ext, fmt in PIL_FORMAT.items() if fmt in Image.SAVE]
    return readable, writable


def _prepare(image: Image.Image, target_format: str, opts: Options) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if target_format in _OPAQUE:
        if image.mode in ("RGBA", "LA", "PA") or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.split()[-1])
            image = background
        elif image.mode not in ("RGB", "L", "CMYK"):
            image = image.convert("RGB")
    return image


def convert_image(src: Path, dst: Path, opts: Options) -> None:
    """图片转图片。"""
    target_format = PIL_FORMAT.get(formats.ext_of(dst), "")
    if not target_format:
        raise ValueError(f"不支持写入 .{formats.ext_of(dst)} 图片")
    with Image.open(src) as image:
        n_frames = getattr(image, "n_frames", 1)
        if n_frames > 1 and target_format in _ANIMATED:
            _save_animated(image, dst, target_format, opts)
            return
        image.load()
        prepared = _prepare(image, target_format, opts)
        _save(prepared, dst, target_format, opts, source=image)


def _save_animated(image: Image.Image, dst: Path, target_format: str, opts: Options) -> None:
    frames = []
    duration = image.info.get("duration", 100)
    for index in range(getattr(image, "n_frames", 1)):
        image.seek(index)
        frame = image.convert("RGBA") if target_format != "GIF" else image.convert("P", palette=Image.Palette.ADAPTIVE)
        frames.append(frame)
    first, rest = frames[0], frames[1:]
    kwargs: dict[str, Any] = {
        "save_all": True,
        "append_images": rest,
        "duration": duration,
        "loop": image.info.get("loop", 0),
    }
    if target_format in ("JPEG", "WEBP"):
        kwargs["quality"] = int(opts.quality)
    if target_format == "WEBP":
        kwargs["lossless"] = False
    first.save(str(dst), target_format, **kwargs)


def _save(image: Image.Image, dst: Path, target_format: str, opts: Options, source=None) -> None:
    kwargs: dict[str, Any] = {}
    if target_format in ("JPEG", "WEBP"):
        kwargs["quality"] = max(1, min(100, int(opts.quality)))
    if target_format == "JPEG":
        kwargs.update(optimize=True, progressive=True, subsampling=2)
        if image.mode == "RGBA":
            image = image.convert("RGB")
    elif target_format == "PNG":
        kwargs["optimize"] = True
    elif target_format == "TIFF":
        kwargs["compression"] = "tiff_deflate"
    elif target_format == "ICO":
        image = _fit_icon(image)
        kwargs["sizes"] = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    dpi = None
    if source is not None:
        dpi = source.info.get("dpi")
    if dpi and target_format in ("JPEG", "PNG", "TIFF"):
        kwargs["dpi"] = dpi
    image.save(str(dst), target_format, **kwargs)


def _fit_icon(image: Image.Image) -> Image.Image:
    size = max(image.size)
    side = min(256, max(16, size))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    thumb = image.convert("RGBA")
    thumb.thumbnail((side, side), Image.LANCZOS)
    canvas.paste(thumb, ((side - thumb.width) // 2, (side - thumb.height) // 2), thumb)
    return canvas


def image_to_pdf(src: Path, dst: Path, opts: Options) -> None:
    """图片 -> PDF（一页）。"""
    from .pdffmt import write_pdf

    doc = Doc(title=src.stem)
    doc.add(Block.image(str(src)))
    write_pdf(doc, dst, opts)


def image_to_doc(src: Path, opts: Options) -> Doc:
    doc = Doc(title=src.stem)
    doc.add(Block.image(str(src), alt=src.name))
    return doc


def read_image_meta(path: Path) -> dict[str, Any]:
    with Image.open(path) as image:
        return {
            "格式": image.format or "",
            "尺寸": f"{image.width} × {image.height}",
            "色彩模式": image.mode,
        }


# --------------------------------------------------------------------------
# 注册
# --------------------------------------------------------------------------
def register() -> None:
    from .base import direct

    readable, writable = _capabilities()
    if not readable:
        return
    for ext in readable:
        for target in writable:
            if target != ext:
                direct(ext, target, convert_image)
    for ext in readable:
        direct(ext, "pdf", image_to_pdf)
        registry.register(
            ext,
            DOC,
            lambda value, _out, opts: image_to_doc(value, opts),
            label=f"{ext.upper()} -> 文档模型",
        )
