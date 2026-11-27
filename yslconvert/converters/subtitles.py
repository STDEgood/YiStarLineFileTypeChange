"""字幕格式：SRT / WebVTT / ASS(SSA)。

字幕之间可互相转换，也可以转成文档（每句一行，带时间码），进而变成
Word / PDF / Markdown 等。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..model import Block, Doc, Run
from ..registry import Options
from ..util import read_text, write_text

_TIME_RE = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})")


@dataclass
class Cue:
    start: float = 0.0
    end: float = 0.0
    text: str = ""


def _to_seconds(hours: str, minutes: str, seconds: str, millis: str) -> float:
    return (
        int(hours) * 3600
        + int(minutes) * 60
        + int(seconds)
        + int(millis.ljust(3, "0")) / 1000.0
    )


def _fmt(value: float, sep: str = ",") -> str:
    millis = int(round(value * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    seconds, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{sep}{millis:03d}"


# --------------------------------------------------------------------------
# 解析
# --------------------------------------------------------------------------
def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        if not line:
            index += 1
            continue
        if "-->" in line:
            times = _TIME_RE.findall(line)
            if len(times) >= 2:
                start = _to_seconds(*times[0])
                end = _to_seconds(*times[1])
                index += 1
                body: list[str] = []
                while index < len(lines) and lines[index].strip():
                    body.append(lines[index].strip())
                    index += 1
                cues.append(Cue(start, end, " ".join(body)))
                continue
        index += 1
    return cues


def parse_vtt(text: str) -> list[Cue]:
    text = re.sub(r"^WEBVTT.*?\n\n", "", text, flags=re.S)
    return parse_srt(text)


def parse_ass(text: str) -> list[Cue]:
    cues: list[Cue] = []
    fields: list[str] = []
    for line in text.replace("\r\n", "\n").split("\n"):
        stripped = line.strip()
        if stripped.lower().startswith("format:") and "start" in stripped.lower():
            fields = [part.strip().lower() for part in stripped.split(":", 1)[1].split(",")]
        elif stripped.lower().startswith("dialogue:"):
            payload = stripped.split(":", 1)[1]
            parts = payload.split(",", len(fields) - 1) if fields else payload.split(",")
            if len(parts) < 3:
                continue
            try:
                if fields:
                    start_raw = parts[fields.index("start")].strip()
                    end_raw = parts[fields.index("end")].strip()
                    text_raw = parts[fields.index("text")].strip()
                else:
                    start_raw, end_raw, text_raw = parts[0].strip(), parts[1].strip(), parts[-1].strip()
            except (ValueError, IndexError):
                continue
            cues.append(Cue(_ass_time(start_raw), _ass_time(end_raw), _clean_ass(text_raw)))
    return cues


def _ass_time(value: str) -> float:
    match = re.match(r"(\d+):(\d{1,2}):(\d{1,2})[.,](\d{1,3})", value)
    return _to_seconds(*match.groups()) if match else 0.0


def _clean_ass(text: str) -> str:
    text = re.sub(r"\{[^}]*\}", "", text)
    return text.replace("\\N", " ").replace("\\n", " ").strip()


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------
def render_srt(cues: list[Cue]) -> str:
    blocks = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n{_fmt(cue.start)} --> {_fmt(cue.end)}\n{cue.text.strip() or ' '}"
        )
    return "\n\n".join(blocks) + "\n"


def render_vtt(cues: list[Cue]) -> str:
    blocks = ["WEBVTT", ""]
    for cue in cues:
        blocks.append(f"{_fmt(cue.start, '.')} --> {_fmt(cue.end, '.')}")
        blocks.append(cue.text.strip() or " ")
        blocks.append("")
    return "\n".join(blocks)


def render_ass(cues: list[Cue]) -> str:
    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,Microsoft YaHei,48,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,"
        "0,0,0,0,100,100,0,0,1,2,0,2,20,20,30,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    lines = list(header)
    for cue in cues:
        lines.append(
            f"Dialogue: 0,{_fmt(cue.start, '.')[:-4]},{_fmt(cue.end, '.')[:-4]},Default,,0,0,0,,"
            f"{cue.text.strip()}"
        )
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------
# 读写入口
# --------------------------------------------------------------------------
def _extension(path: Path) -> str:
    from .. import formats

    return formats.ext_of(path)


def load_cues(path: Path, opts: Options | None = None) -> list[Cue]:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    ext = _extension(path)
    if ext == "ass":
        return parse_ass(text)
    if ext == "vtt":
        return parse_vtt(text)
    return parse_srt(text)


def read_subtitle(path: Path, opts: Options | None = None) -> Doc:
    cues = load_cues(path, opts)
    doc = Doc(title=path.name)
    doc.add(Block.heading(path.name, 1))
    total = cues[-1].end if cues else 0.0
    doc.add(Block.paragraph(f"共 {len(cues)} 条字幕，时长约 {_fmt(total)}"))
    for cue in cues:
        doc.add(Block.paragraph([
            Run(f"[{_fmt(cue.start)} → {_fmt(cue.end)}] ", code=True),
            Run(cue.text),
        ]))
    if not cues:
        raise ValueError("这个字幕文件里没有解析到任何字幕行")
    return doc


def write_subtitle(doc: Doc, path: Path, opts: Options) -> None:
    ext = _extension(path)
    cues: list[Cue] = []
    for block in doc.blocks:
        for run in block.runs:
            match = re.match(r"\[(\d+:\d+:\d+[.,]\d+)\s*→\s*(\d+:\d+:\d+[.,]\d+)\]\s*(.*)", run.text)
            if match:
                start = _to_seconds(*_TIME_RE.match(match.group(1)).groups())
                end = _to_seconds(*_TIME_RE.match(match.group(2)).groups())
                cues.append(Cue(start, end, match.group(3)))
                break
    if not cues:
        cues = [Cue(i * 3.0, i * 3.0 + 2.5, block.text) for i, block in enumerate(doc.blocks)
                if block.kind in ("paragraph", "list_item")]
    render = {"vtt": render_vtt, "ass": render_ass}.get(ext, render_srt)
    write_text(path, render(cues), (opts.encoding or "utf-8"))


def convert_subtitle(src: Path, dst: Path, opts: Options) -> None:
    cues = load_cues(src, opts)
    ext = _extension(dst)
    render = {"vtt": render_vtt, "ass": render_ass, "srt": render_srt}.get(ext)
    if render is None:
        raise ValueError(f"不支持写入 .{ext} 字幕")
    write_text(dst, render(cues), (opts.encoding or "utf-8"))


def register() -> None:
    from .base import pair_matrix, reader, writer

    exts = ["srt", "vtt", "ass"]
    for ext in exts:
        reader(ext, read_subtitle, label=f"读取 {ext.upper()} 字幕")
        writer(ext, write_subtitle, label=f"写入 {ext.upper()} 字幕")
    pair_matrix(exts, exts, convert_subtitle, label="{src} -> {dst} 字幕")
