"""纯文本（.txt）与 RTF 富文本的读写。"""

from __future__ import annotations

import re
from pathlib import Path

from ..model import Block, Doc, Run
from ..registry import Options
from ..util import read_text, write_text


# --------------------------------------------------------------------------
# 纯文本
# --------------------------------------------------------------------------
def read_txt(path: Path, opts: Options | None = None) -> Doc:
    text, _ = read_text(path, (opts.encoding if opts else "") or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    doc = Doc()
    # 用空行分段
    for chunk in re.split(r"\n\s*\n", text):
        chunk = chunk.strip("\n")
        if not chunk.strip():
            continue
        for line in chunk.split("\n"):
            stripped = line.rstrip()
            if not stripped:
                continue
            # 形如 "1. xxx" / "- xxx" 的行识别成列表
            bullet = re.match(r"^\s*[-*•]\s+(.*)$", stripped)
            numbered = re.match(r"^\s*(\d{1,3})[.)]\s+(.*)$", stripped)
            if bullet:
                doc.add(Block.list_item(bullet.group(1)))
            elif numbered:
                doc.add(Block.list_item(numbered.group(2), ordered=True, number=int(numbered.group(1))))
            else:
                doc.add(Block.paragraph(stripped))
    if not doc.blocks and text.strip():
        doc.add(Block.paragraph(text.strip()))
    return doc


def write_txt(doc: Doc, path: Path, opts: Options) -> None:
    encoding = opts.encoding or "utf-8"
    if encoding.lower() in ("utf-8", "utf8") and _looks_like_spreadsheet_text(doc):
        encoding = "utf-8-sig"
    write_text(path, doc.plain_text(), encoding)


def _looks_like_spreadsheet_text(doc: Doc) -> bool:
    return bool(doc.blocks) and all(b.kind in ("paragraph", "list_item") for b in doc.blocks)


# --------------------------------------------------------------------------
# RTF 写入
# --------------------------------------------------------------------------
_RTF_FONTS = (
    r"{\fonttbl"
    r"{\f0\fnil\fcharset134 Microsoft YaHei;}"
    r"{\f1\fmodern\fcharset0 Consolas;}"
    r"{\f2\fnil\fcharset134 SimSun;}"
    r"}"
)
_RTF_COLORS = r"{\colortbl;\red0\green0\blue0;\red96\green105\blue115;\red4\green105\blue218;}"


def _rtf_text(text: str) -> str:
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\line ")
        elif ch == "\t":
            out.append("\\tab ")
        elif code < 128:
            out.append(ch)
        elif code <= 0xFFFF:
            signed = code if code < 0x8000 else code - 0x10000
            out.append(f"\\u{signed}?")
        else:
            out.append("?")
    return "".join(out)


def _rtf_runs(runs, mono: bool = False) -> str:
    parts: list[str] = []
    for run in runs:
        prefix = ""
        if run.bold:
            prefix += "\\b"
        if run.italic:
            prefix += "\\i"
        if run.underline:
            prefix += "\\ul"
        if run.strike:
            prefix += "\\strike"
        if run.code or mono:
            prefix += "\\f1"
        text = _rtf_text(run.text)
        if prefix:
            parts.append(f"{{{prefix} {text}}}")
        else:
            parts.append(text)
    return "".join(parts)


def write_rtf(doc: Doc, path: Path, opts: Options) -> None:
    base = max(8, int(opts.font_size * 2))
    body: list[str] = []
    if doc.title:
        body.append(r"{\pard\qc\sb0\sa240\b\fs44 " + _rtf_text(doc.title) + r"\par}")
    for block in doc.blocks:
        if block.kind == "heading":
            size = {1: 32, 2: 28, 3: 24, 4: 22, 5: 21, 6: 20}[max(1, min(6, block.level))]
            body.append(r"{\pard\sb240\sa120\b\fs" + str(size) + " " + _rtf_runs(block.runs) + r"\par}")
        elif block.kind == "paragraph":
            body.append(r"{\pard\sa140\sl276\slmult1\fs" + str(base) + " " + _rtf_runs(block.runs) + r"\par}")
        elif block.kind == "list_item":
            indent = 360 + block.level * 360
            marker = (f"{block.number}. " if block.ordered else "\\u8226? ")
            body.append(
                r"{\pard\li" + str(indent) + r"\fi-180\sa80\fs" + str(base) + " "
                + marker + _rtf_runs(block.runs) + r"\par}"
            )
        elif block.kind == "code":
            lines = block.text.split("\n")
            content = r"\line ".join(_rtf_text(line) for line in lines)
            body.append(r"{\pard\li360\sa160\f1\fs" + str(max(14, base - 4)) + " " + content + r"\par}")
        elif block.kind == "quote":
            body.append(
                r"{\pard\li480\ri240\sa160\i\cf2\fs" + str(base) + " "
                + _rtf_runs(block.runs) + r"\par}"
            )
        elif block.kind == "rule":
            body.append(r"{\pard\brdrb\brdrs\brdrw10\brdrcf2\sa160\par}")
        elif block.kind == "table":
            body.extend(_rtf_table(block, base))
        elif block.kind == "image":
            if block.alt:
                body.append(r"{\pard\qc\i\fs" + str(base - 2) + " [图片] " + _rtf_text(block.alt) + r"\par}")
        elif block.kind == "page_break":
            body.append(r"{\pard\page\par}")
    header = r"{\rtf1\ansi\ansicpg1252\deff0" + _RTF_FONTS + _RTF_COLORS + r"\viewkind4\uc1" + "\n"
    Path(path).write_bytes((header + "\n".join(body) + "\n}\n").encode("ascii", errors="replace"))


def _rtf_table(block: Block, base: int) -> list[str]:
    matrix = block.table_matrix()
    if not matrix:
        return []
    cols = max(len(row) for row in matrix)
    width = int(9360 / max(1, cols))
    out: list[str] = []
    for r, row in enumerate(matrix):
        cells = list(row) + [""] * (cols - len(row))
        out.append(r"{\trowd\trgaph108\trleft0" + "".join(
            r"\clvertalt\cellx" + str(width * (i + 1)) for i in range(cols)
        ))
        bold = r"\b " if block.header_rows and r < block.header_rows else ""
        shade = r"\clcbpat3" if block.header_rows and r < block.header_rows else ""
        for cell in cells:
            out.append(r"\pard\intbl" + bold + r"\fs" + str(base - 2) + " " + _rtf_text(cell) + r"\cell")
        out.append(r"\row}")
    out.append(r"{\pard\sa160\par}")
    return out


# --------------------------------------------------------------------------
# RTF 读取
# --------------------------------------------------------------------------
_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "header",
    "footer", "footnote", "listtable", "listoverridetable", "rsidtbl",
    "generator", "themedata", "colorschememapping", "datastore", "latentstyles",
    "xmlnstbl", "mmathPr", "fldinst", "filetbl", "revtbl",
}


def read_rtf(path: Path, opts: Options | None = None) -> Doc:
    raw = Path(path).read_bytes().decode("latin-1")
    codepage = "gbk"
    match = re.search(r"\\ansicpg(\d+)", raw)
    if match:
        try:
            codepage = "cp" + match.group(1)
            "".encode(codepage)
        except (LookupError, ValueError):
            codepage = "gbk"

    text_parts: list[str] = []
    byte_buf = bytearray()
    stack: list[str] = []          # 每层是否跳过
    skip_depth = 0
    pending_uc = 1
    i = 0
    length = len(raw)

    def flush_bytes() -> None:
        nonlocal byte_buf
        if byte_buf:
            for enc in (codepage, "gbk", "cp1252", "latin-1"):
                try:
                    text_parts.append(bytes(byte_buf).decode(enc))
                    break
                except (UnicodeDecodeError, LookupError):
                    continue
            byte_buf = bytearray()

    while i < length:
        ch = raw[i]
        if ch == "{":
            stack.append("keep")
            i += 1
            continue
        if ch == "}":
            flush_bytes()
            if stack:
                if stack.pop() == "skip":
                    skip_depth = max(0, skip_depth - 1)
            i += 1
            continue
        if ch == "\\":
            j = i + 1
            if j >= length:
                break
            nxt = raw[j]
            if nxt == "'":
                hexpart = raw[j + 1: j + 3]
                try:
                    byte_buf.append(int(hexpart, 16))
                except ValueError:
                    pass
                i = j + 3
                continue
            if nxt in "\\{}":
                flush_bytes()
                if not skip_depth:
                    text_parts.append(nxt)
                i = j + 1
                continue
            if nxt == "*":
                flush_bytes()
                skip_depth += 1
                if stack:
                    stack[-1] = "skip"
                i = j + 1
                continue
            match = re.match(r"([a-zA-Z]+)(-?\d+)? ?", raw[j:])
            if not match:
                i = j + 1
                continue
            word = match.group(1)
            param = match.group(2)
            i = j + len(match.group(0))
            flush_bytes()
            if word in _DESTINATIONS:
                skip_depth += 1
                if stack:
                    stack[-1] = "skip"
                continue
            if skip_depth:
                continue
            if word in ("par", "line", "sect"):
                text_parts.append("\n")
            elif word == "tab":
                text_parts.append("\t")
            elif word in ("cell",):
                text_parts.append("\t")
            elif word == "row":
                text_parts.append("\n")
            elif word == "page":
                text_parts.append("\n\f\n")
            elif word == "u" and param:
                try:
                    code = int(param)
                except ValueError:
                    code = 0
                if code < 0:
                    code += 65536
                text_parts.append(chr(code))
                pending_uc = 1
                # 跳过替代字符
                k = 0
                while k < pending_uc and i < length:
                    if raw[i] == "\\" and i + 1 < length and raw[i + 1] == "'":
                        i += 4
                    elif raw[i] == "?":
                        i += 1
                    else:
                        break
                    k += 1
            elif word == "uc" and param:
                try:
                    pending_uc = int(param)
                except ValueError:
                    pending_uc = 1
            elif word in ("b", "i", "ul", "strike", "cf"):
                continue
            continue
        if ch in "\r\n":
            i += 1
            continue
        flush_bytes()
        if not skip_depth:
            text_parts.append(ch)
        i += 1
    flush_bytes()

    text = "".join(text_parts).replace("\r", "")
    doc = Doc()
    for chunk in re.split(r"\n\s*\n", text):
        for line in chunk.split("\n"):
            line = line.strip()
            if line:
                doc.add(Block.paragraph(line))
    if not doc.blocks and text.strip():
        doc.add(Block.paragraph(text.strip()))
    return doc


def register() -> None:
    from .base import reader, writer

    reader("txt", read_txt, label="读取 TXT")
    writer("txt", write_txt, label="写入 TXT")
    reader("rtf", read_rtf, label="读取 RTF")
    writer("rtf", write_rtf, label="写入 RTF")
