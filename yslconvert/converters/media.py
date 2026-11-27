"""音视频转换（可选，依赖系统里的 ffmpeg）。

找不到 ffmpeg 时本模块不注册任何转换，程序其余功能不受影响。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .. import formats
from ..registry import Options

AUDIO = ("mp3", "wav", "m4a", "aac", "flac", "ogg", "opus", "wma")
VIDEO = ("mp4", "mkv", "avi", "mov", "webm", "wmv", "flv")

_SEARCH_PATHS = (
    r"C:\ffmpeg\bin\ffmpeg.exe",
    r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
    r"{LOCALAPPDATA}\Microsoft\WinGet\Links\ffmpeg.exe",
    "/usr/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/opt/homebrew/bin/ffmpeg",
)


def find_ffmpeg() -> str | None:
    """在 PATH 与常见安装位置里找 ffmpeg。"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    for template in _SEARCH_PATHS:
        candidate = Path(template.format(LOCALAPPDATA=os.environ.get("LOCALAPPDATA", "")))
        if candidate.exists():
            return str(candidate)
    return None


def _args_for(source_ext: str, target_ext: str, opts: Options) -> list[str]:
    args: list[str] = ["-hide_banner", "-loglevel", "error", "-y"]
    quality = max(1, min(100, int(opts.quality)))
    if target_ext in AUDIO:
        args += ["-vn"]
        if target_ext == "mp3":
            bitrate = 128 + int(quality * 1.92)
            args += ["-c:a", "libmp3lame", "-b:a", f"{bitrate}k"]
        elif target_ext == "m4a":
            args += ["-c:a", "aac", "-b:a", "192k"]
        elif target_ext == "ogg":
            args += ["-c:a", "libvorbis", "-q:a", str(max(0, min(10, quality // 10)))]
        elif target_ext == "opus":
            args += ["-c:a", "libopus", "-b:a", "128k"]
        elif target_ext == "wav":
            args += ["-c:a", "pcm_s16le"]
        elif target_ext == "flac":
            args += ["-c:a", "flac"]
    elif target_ext == "gif":
        args += ["-vf", "fps=12,scale=640:-1:flags=lanczos", "-loop", "0"]
    elif target_ext in VIDEO:
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", str(max(0, 51 - int(quality * 0.4)))]
        if source_ext in AUDIO:
            args += ["-an"]
        else:
            args += ["-c:a", "aac", "-b:a", "128k"]
    return args


def convert_media(src: Path, dst: Path, opts: Options) -> None:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise RuntimeError("没有找到 ffmpeg，无法转换音视频文件")
    source_ext = formats.ext_of(src)
    target_ext = formats.ext_of(dst)
    command = [ffmpeg, *[_ for _ in _args_for(source_ext, target_ext, opts)], "-i", str(src), str(dst)]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3600,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("ffmpeg 转换超时（超过 1 小时）") from exc
    if completed.returncode != 0:
        message = (completed.stderr or "").strip().splitlines()
        detail = message[-1] if message else "未知错误"
        raise RuntimeError(f"ffmpeg 转换失败：{detail}")


def probe(path: Path) -> dict[str, str]:
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {}
    try:
        completed = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration,size,bit_rate",
             "-of", "default=noprint_wrappers=1", str(path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
        )
        info: dict[str, str] = {}
        for line in completed.stdout.splitlines():
            if "=" in line:
                key, _, value = line.partition("=")
                info[key] = value
        return info
    except Exception:
        return {}


def register() -> None:
    from .base import direct

    if not find_ffmpeg():
        return
    allex = AUDIO + VIDEO
    for src in allex:
        for dst in allex:
            if src != dst:
                direct(src, dst, convert_media, label=f"{src.upper()} -> {dst.upper()} (ffmpeg)")
