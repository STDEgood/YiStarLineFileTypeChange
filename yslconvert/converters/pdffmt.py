"""PDF 生成与 PDF 文本提取。

生成部分是一个自包含的 PDF 1.4 写入器：
* 拉丁文字使用 Helvetica / Courier 标准字体（WinAnsiEncoding）
* 中日韩文字使用 Type0 + STSong-Light / UniGB-UCS2-H（不内嵌字体，由阅读器替换）
* 支持标题、段落、列表、代码块、引用、分割线、表格、图片、分页、页码
* 内容流用 zlib 压缩

提取部分是一个务实的解析器：解压内容流后按文本定位算子还原行，适合
由办公软件导出的普通 PDF；扫描件（图片）无法提取，会给出明确提示。
"""

from __future__ import annotations

import base64
import io
import re
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from ..model import Block, Doc, Run, merge_runs
from ..registry import Options

# --------------------------------------------------------------------------
# 常量
# --------------------------------------------------------------------------
PAGE_SIZES_PT = {
    "a4": (595.28, 841.89),
    "a3": (841.89, 1190.55),
    "a5": (419.53, 595.28),
    "b5": (498.90, 708.66),
    "letter": (612.0, 792.0),
    "legal": (612.0, 1008.0),
}
CM = 28.3465
CJK_FONT_KEY = "cjk"

# Helvetica 标准字宽表（1/1000 em），仅 ASCII 可见字符
_HELV_W = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191,
    "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278,
    "0": 556, "1": 556, "2": 556, "3": 556, "4": 556, "5": 556, "6": 556, "7": 556,
    "8": 556, "9": 556, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556,
    "@": 1015, "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778,
    "H": 722, "I": 278, "J": 500, "K": 667, "L": 556, "M": 833, "N": 722, "O": 778,
    "P": 667, "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667, "W": 944,
    "X": 667, "Y": 667, "Z": 611, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556,
    "`": 333, "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556,
    "h": 556, "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556, "o": 556,
    "p": 556, "q": 556, "r": 333, "s": 500, "t": 278, "u": 556, "v": 500, "w": 722,
    "x": 500, "y": 500, "z": 500, "{": 334, "|": 260, "}": 334, "~": 584,
}

BLACK = (0.0, 0.0, 0.0)
GRAY = (0.35, 0.38, 0.42)
LIGHT = (0.62, 0.65, 0.69)
ACCENT = (0.04, 0.41, 0.85)


def _char_width(ch: str, font: str) -> float:
    if font == CJK_FONT_KEY:
        return 1000.0
    if font == "C":
        return 600.0
    table = _HELV_W
    return float(table.get(ch, 556 if ch.isalnum() else 500))


def text_width(text: str, font: str, size: float) -> float:
    return sum(_char_width(c, font) for c in text) * size / 1000.0


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFE30 <= code <= 0xFE4F
        or 0xFF00 <= code <= 0xFFEF
        or 0x3000 <= code <= 0x303F
    )


def _encodable(ch: str) -> bool:
    try:
        ch.encode("cp1252")
        return True
    except UnicodeEncodeError:
        return False


_NO_LINE_START = "，。、；：？！）】》」』”’,.;:?!)]}>%"
_NO_LINE_END = "（【《「『“‘([{<"


# --------------------------------------------------------------------------
# 字体
# --------------------------------------------------------------------------
_FONT_RES = {
    "H": ("Helvetica", "Type1"),
    "HB": ("Helvetica-Bold", "Type1"),
    "HI": ("Helvetica-Oblique", "Type1"),
    "HBI": ("Helvetica-BoldOblique", "Type1"),
    "C": ("Courier", "Type1"),
}


def _font_key(bold: bool, italic: bool, cjk: bool) -> str:
    if cjk:
        return CJK_FONT_KEY
    if bold and italic:
        return "HBI"
    if bold:
        return "HB"
    if italic:
        return "HI"
    return "H"


# --------------------------------------------------------------------------
# PDF 文档构建
# --------------------------------------------------------------------------
class PdfBuilder:
    def __init__(self, opts: Options, title: str = "", author: str = "") -> None:
        self.opts = opts
        self.title = title
        self.author = author
        size = PAGE_SIZES_PT.get((opts.page_size or "a4").lower(), PAGE_SIZES_PT["a4"])
        self.page_w, self.page_h = size
        margin = max(0.5, float(opts.margin)) * CM
        self.left = margin
        self.right = self.page_w - margin
        self.top = self.page_h - margin
        self.bottom = margin
        self.width = self.right - self.left
        self.pages: list[list[str]] = []
        self.y = self.top
        self._images: dict[str, tuple[str, bytes, int, int]] = {}
        self._image_seq = 0
        self.new_page()

    # -- 页面 -------------------------------------------------------------
    def new_page(self) -> None:
        self.pages.append([])
        self.y = self.top

    @property
    def content(self) -> list[str]:
        return self.pages[-1]

    def ensure(self, height: float) -> bool:
        if self.y - height < self.bottom:
            self.new_page()
            return True
        return False

    def add_vspace(self, height: float) -> None:
        self.y -= height

    # -- 绘图原语 ---------------------------------------------------------
    def draw_line(self, x1: float, y1: float, x2: float, y2: float,
                  color: tuple[float, float, float] = LIGHT, width: float = 0.8) -> None:
        r, g, b = color
        self.content.append(
            f"{width:.2f} w {r:.3f} {g:.3f} {b:.3f} RG "
            f"{x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S"
        )

    def fill_rect(self, x: float, y: float, w: float, h: float,
                  color: tuple[float, float, float]) -> None:
        r, g, b = color
        self.content.append(f"{r:.3f} {g:.3f} {b:.3f} rg {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")
        self.content.append("0 0 0 rg")

    def stroke_rect(self, x: float, y: float, w: float, h: float,
                    color: tuple[float, float, float] = LIGHT, width: float = 0.6) -> None:
        r, g, b = color
        self.content.append(f"{width:.2f} w {r:.3f} {g:.3f} {b:.3f} RG {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")

    def draw_text(self, x: float, y: float, text: str, font: str, size: float,
                  color: tuple[float, float, float] = BLACK) -> None:
        if not text:
            return
        r, g, b = color
        self.content.append(
            "BT {color} /F{fid} {size:.2f} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm {text} Tj ET".format(
                color=f"{r:.3f} {g:.3f} {b:.3f} rg",
                fid=self._font_id(font),
                size=size,
                x=x,
                y=y,
                text=_pdf_string(text, font),
            )
        )

    def _font_id(self, key: str) -> int:
        return {
            "H": 1, "HB": 2, "HI": 3, "HBI": 4, "C": 5, CJK_FONT_KEY: 6,
        }.get(key, 1)

    # -- 图片 -------------------------------------------------------------
    def add_image(self, data: bytes, name_hint: str = "img") -> str | None:
        """登记一张 JPEG 图片，返回 XObject 名称。"""
        key = f"Im{self._image_seq + 1}"
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                im.load()
                width, height = im.size
                if im.mode not in ("RGB", "L"):
                    im = im.convert("RGB")
                    buffer = io.BytesIO()
                    im.save(buffer, "JPEG", quality=max(60, self.opts.quality))
                    data = buffer.getvalue()
                elif im.format != "JPEG":
                    buffer = io.BytesIO()
                    im.convert("RGB").save(buffer, "JPEG", quality=max(60, self.opts.quality))
                    data = buffer.getvalue()
        except Exception:
            return None
        if not data.startswith(b"\xff\xd8"):
            return None
        self._image_seq += 1
        key = f"Im{self._image_seq}"
        self._images[key] = (name_hint, data, width, height)
        return key

    def place_image(self, key: str, max_width: float | None = None,
                    max_height: float | None = None) -> float:
        _, _, width, height = self._images[key]
        max_width = max_width or self.width
        max_height = max_height or (self.top - self.bottom - 20)
        scale = min(max_width / width, max_height / height, 1.0 * 72 / 96 * 4)
        draw_w = max(1.0, width * scale)
        draw_h = max(1.0, height * scale)
        if draw_w > max_width:
            ratio = max_width / draw_w
            draw_w *= ratio
            draw_h *= ratio
        self.ensure(draw_h + 6)
        y = self.y - draw_h
        x = self.left + (self.width - draw_w) / 2
        self.content.append(
            f"q {draw_w:.2f} 0 0 {draw_h:.2f} {x:.2f} {y:.2f} cm /{key} Do Q"
        )
        self.y = y - 10
        return draw_h

    # -- 序列化 -----------------------------------------------------------
    def to_bytes(self) -> bytes:
        objects: list[bytes | None] = []

        def reserve() -> int:
            objects.append(None)
            return len(objects)

        def put(num: int, data: bytes) -> None:
            objects[num - 1] = data

        def add(data: bytes) -> int:
            objects.append(data)
            return len(objects)

        page_ids: list[int] = []
        content_ids: list[int] = []
        for page_ops in self.pages:
            stream = "\n".join(page_ops).encode("latin-1", errors="replace")
            if not stream:
                stream = b" "
            compressed = zlib.compress(stream, 9)
            cid = reserve()
            put(cid, b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(compressed)
                + compressed + b"\nendstream")
            content_ids.append(cid)

        font_ids = {k: reserve() for k in ("H", "HB", "HI", "HBI", "C", CJK_FONT_KEY)}
        for key, fid in font_ids.items():
            if key == CJK_FONT_KEY:
                desc = reserve()
                cid_font = reserve()
                put(desc, (
                    b"<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 "
                    b"/FontBBox [-25 -254 1000 880] /ItalicAngle 0 /Ascent 880 "
                    b"/Descent -120 /CapHeight 880 /StemV 93 >>"
                ))
                put(cid_font, (
                    b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                    b"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> "
                    b"/FontDescriptor %d 0 R /DW 1000 /W [1 95 500] >>" % desc
                ))
                put(fid, (
                    b"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light "
                    b"/Encoding /UniGB-UCS2-H /DescendantFonts [%d 0 R] >>" % cid_font
                ))
            else:
                base, subtype = _FONT_RES[key]
                put(fid, (
                    b"<< /Type /Font /Subtype /%s /BaseFont /%s /Encoding /WinAnsiEncoding >>"
                    % (subtype.encode(), base.encode())
                ))

        image_ids: dict[str, int] = {}
        for key, (_, data, width, height) in self._images.items():
            iid = reserve()
            put(iid, (
                b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
                b"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode "
                b"/Length %d >>\nstream\n" % (width, height, len(data))
            ) + data + b"\nendstream")
            image_ids[key] = iid

        xobjects = b" ".join(b"/%s %d 0 R" % (k.encode(), v) for k, v in image_ids.items())
        for index, cid in enumerate(content_ids):
            pid = reserve()
            page_ids.append(pid)
            resources = (
                b"<< /Font << /F1 %d 0 R /F2 %d 0 R /F3 %d 0 R /F4 %d 0 R /F5 %d 0 R /F6 %d 0 R >>"
                % (
                    font_ids["H"], font_ids["HB"], font_ids["HI"],
                    font_ids["HBI"], font_ids["C"], font_ids[CJK_FONT_KEY],
                )
            )
            if xobjects:
                resources += b" /XObject << " + xobjects + b" >>"
            resources += b" >>"
            put(pid, (
                b"<< /Type /Page /Parent __PAGES__ /MediaBox [0 0 %.2f %.2f] "
                b"/Contents %d 0 R /Resources %s >>"
                % (self.page_w, self.page_h, cid, resources)
            ))

        pages_id = reserve()
        kids = b" ".join(b"%d 0 R" % p for p in page_ids)
        put(pages_id, b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(page_ids))
        for pid in page_ids:
            objects[pid - 1] = objects[pid - 1].replace(b"__PAGES__", b"%d 0 R" % pages_id)

        catalog_id = reserve()
        put(catalog_id, b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)

        info_id = reserve()
        title = _pdf_text_utf16(self.title)
        author = _pdf_text_utf16(self.author)
        put(info_id, (
            b"<< /Title " + title + b" /Author " + author
            + b" /Producer (YiStarLine FileTypeChange) /Creator (YiStarLine FileTypeChange) >>"
        ))

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for num, data in enumerate(objects, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % num + (data or b"null") + b"\nendobj\n"
        xref_pos = len(out)
        count = len(objects) + 1
        out += b"xref\n0 %d\n" % count
        out += b"0000000000 65535 f \n"
        for offset in offsets[1:]:
            out += b"%010d 00000 n \n" % offset
        out += (
            b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
            % (count, catalog_id, info_id, xref_pos)
        )
        return bytes(out)


def _pdf_text_utf16(text: str) -> bytes:
    if not text:
        return b"()"
    data = b"\xfe\xff" + text.encode("utf-16-be", errors="replace")
    return b"<" + data.hex().upper().encode() + b">"


def _pdf_string(text: str, font: str) -> str:
    if font == CJK_FONT_KEY:
        data = text.encode("utf-16-be", errors="replace")
        return "<" + data.hex().upper() + ">"
    escaped = []
    for ch in text:
        if ch in "()\\":
            escaped.append("\\" + ch)
        elif ord(ch) < 32:
            escaped.append(" ")
        else:
            escaped.append(ch)
    raw = "".join(escaped).encode("cp1252", errors="replace")
    return "(" + raw.decode("latin-1") + ")"


# --------------------------------------------------------------------------
# 排版
# --------------------------------------------------------------------------
@dataclass
class _Tok:
    text: str
    font: str
    size: float
    color: tuple[float, float, float]


def _tokenize(runs: Sequence[Run], size: float, color: tuple[float, float, float],
              bold: bool = False, italic: bool = False, mono: bool = False) -> list[_Tok]:
    """把行内片段切成排版用的最小单元。

    拉丁文字按单词切分，中日韩文字按单字切分 —— 这样折行时才能真正做到
    「中文可在任意字之间换行、英文在空格处换行」。
    """
    tokens: list[_Tok] = []
    for run in runs:
        run_bold = bold or run.bold
        run_italic = italic or run.italic
        run_color = _parse_color(run.color) or color
        run_size = run.size or size
        latin_font = "C" if mono else _font_key(run_bold, run_italic, False)
        text = run.text.replace("\t", "    ")
        buf = ""
        for ch in text:
            if ch == "\n":
                if buf:
                    tokens.append(_Tok(buf, latin_font, run_size, run_color))
                    buf = ""
                tokens.append(_Tok("\n", "H", run_size, run_color))
                continue
            if ch == " ":
                if buf:
                    tokens.append(_Tok(buf, latin_font, run_size, run_color))
                    buf = ""
                tokens.append(_Tok(" ", "C" if mono else "H", run_size, run_color))
                continue
            if _is_cjk(ch):
                if buf:
                    tokens.append(_Tok(buf, latin_font, run_size, run_color))
                    buf = ""
                tokens.append(_Tok(ch, CJK_FONT_KEY, run_size, run_color))
                continue
            buf += ch
        if buf:
            tokens.append(_Tok(buf, latin_font, run_size, run_color))
    # 合并连续空格
    cleaned: list[_Tok] = []
    for tok in tokens:
        if tok.text == " " and cleaned and cleaned[-1].text == " ":
            continue
        cleaned.append(tok)
    return cleaned


def _parse_color(value: str) -> tuple[float, float, float] | None:
    if not value:
        return None
    text = value.lstrip("#")
    if len(text) != 6:
        return None
    try:
        return (int(text[0:2], 16) / 255, int(text[2:4], 16) / 255, int(text[4:6], 16) / 255)
    except ValueError:
        return None


def _wrap(tokens: list[_Tok], width: float) -> list[list[_Tok]]:
    """按可用宽度折行，兼顾中英文断行规则。"""
    lines: list[list[_Tok]] = []
    current: list[_Tok] = []
    current_w = 0.0
    for tok in tokens:
        if tok.text == "\n":
            lines.append(current)
            current = []
            current_w = 0.0
            continue
        tok_w = text_width(tok.text, tok.font, tok.size)
        if tok.text.strip() == "":
            # 空格一律保留：代码块的缩进全靠它
            current.append(tok)
            current_w += tok_w
            continue
        if current and current_w + tok_w > width:
            # 中文标点不能出现在行首：允许悬挂在上一行末尾
            if tok.text[0] in _NO_LINE_START:
                current.append(tok)
                current_w += tok_w
                continue
            # 超宽：去掉行尾空格后换行
            while current and current[-1].text == " ":
                current_w -= text_width(" ", current[-1].font, current[-1].size)
                current.pop()
            # 行尾是左引号 / 左括号时，把它挪到下一行
            carry: list[_Tok] = []
            if current and current[-1].text and current[-1].text[-1] in _NO_LINE_END:
                carry.append(current.pop())
            lines.append(current)
            current = list(carry)
            current_w = sum(text_width(t.text, t.font, t.size) for t in carry)
            if tok.text == " ":
                continue
        if not current and tok_w > width and len(tok.text) > 1:
            # 单个长词（URL 等）按字符硬切
            piece = ""
            piece_w = 0.0
            for ch in tok.text:
                cw = _char_width(ch, tok.font) * tok.size / 1000
                if piece and piece_w + cw > width:
                    lines.append([_Tok(piece, tok.font, tok.size, tok.color)])
                    piece = ""
                    piece_w = 0.0
                piece += ch
                piece_w += cw
            if piece:
                current = [_Tok(piece, tok.font, tok.size, tok.color)]
                current_w = piece_w
            continue
        current.append(tok)
        current_w += tok_w
    if current:
        lines.append(current)
    return lines or [[]]


def _line_width(line: Sequence[_Tok]) -> float:
    return sum(text_width(t.text, t.font, t.size) for t in line)


def _merge_line(line: Sequence[_Tok]) -> list[_Tok]:
    out: list[_Tok] = []
    for tok in line:
        if out and out[-1].font == tok.font and out[-1].size == tok.size and out[-1].color == tok.color:
            out[-1] = _Tok(out[-1].text + tok.text, tok.font, tok.size, tok.color)
        else:
            out.append(tok)
    return out


class _Layout:
    def __init__(self, builder: PdfBuilder, opts: Options) -> None:
        self.b = builder
        self.opts = opts
        self.base = max(6.0, float(opts.font_size))
        self.leading = self.base * 1.45

    # -- 通用 -------------------------------------------------------------
    def flow(self, tokens: list[_Tok], indent: float = 0.0, width: float | None = None,
             leading: float | None = None, first_line_indent: float = 0.0) -> None:
        avail = (width if width is not None else self.b.width) - indent
        lines = _wrap(tokens, avail)
        lead = leading if leading is not None else self.leading
        for index, line in enumerate(lines):
            extra = first_line_indent if index == 0 else 0.0
            self.b.ensure(lead)
            self.b.add_vspace(lead * 0.02)
            self._draw(line, self.b.left + indent + extra, self.b.y - lead * 0.78)
            self.b.add_vspace(lead * 0.98)

    def _draw(self, line: Sequence[_Tok], x: float, y: float) -> None:
        for tok in _merge_line(line):
            if tok.text.strip() == "":
                x += text_width(tok.text, tok.font, tok.size)
                continue
            self.b.draw_text(x, y, tok.text, tok.font, tok.size, tok.color)
            x += text_width(tok.text, tok.font, tok.size)

    # -- 块 ---------------------------------------------------------------
    def heading(self, block: Block) -> None:
        level = max(1, min(6, block.level))
        size = {1: 21.0, 2: 17.0, 3: 14.5, 4: 12.5, 5: 11.5, 6: 11.0}[level]
        size = max(size, self.base + 0.5) if level >= 5 else size
        before = size * (1.1 if self.b.y < self.b.top - 1 else 0.0)
        after = size * 0.4
        tokens = _tokenize(block.runs, size, BLACK, bold=True)
        # 标题不要孤零零地留在页脚：至少留出标题 + 两行正文的空间
        self.b.ensure(before + size * 1.3 + self.leading * 2.2)
        self.b.add_vspace(before)
        if level <= 2:
            self.flow(tokens, leading=size * 1.25)
            self.b.add_vspace(after * 0.5)
            self.b.draw_line(self.b.left, self.b.y + 2, self.b.right, self.b.y + 2,
                             LIGHT, 0.7 if level == 2 else 1.1)
            self.b.add_vspace(after)
        else:
            self.flow(tokens, leading=size * 1.3)
            self.b.add_vspace(after)

    def paragraph(self, block: Block, indent: float = 0.0) -> None:
        tokens = _tokenize(block.runs, self.base, BLACK)
        self.flow(tokens, indent=indent)
        self.b.add_vspace(self.base * 0.42)

    def list_item(self, block: Block, emit_marker: bool = True) -> None:
        indent = 12.0 + block.level * 18.0
        marker = f"{block.number}. " if block.ordered else "• "
        marker_width = text_width(marker, "H", self.base) if not block.ordered else text_width("99. ", "H", self.base)
        tokens = _tokenize(block.runs, self.base, BLACK)
        lines = _wrap(tokens, self.b.width - indent - marker_width)
        lead = self.leading * 0.98
        for index, line in enumerate(lines):
            self.b.ensure(lead)
            baseline = self.b.y - lead * 0.78
            if index == 0 and emit_marker:
                self.b.draw_text(self.b.left + indent, baseline, marker, "H", self.base, BLACK)
            self._draw(line, self.b.left + indent + marker_width, baseline)
            self.b.add_vspace(lead)

    def code(self, block: Block) -> None:
        size = max(8.0, self.base - 1.2)
        lead = size * 1.42
        runs = block.runs or [Run(block.text)]
        tokens = _tokenize(runs, size, (0.12, 0.15, 0.18), mono=True)
        lines = _wrap(tokens, self.b.width - 18)
        self.b.add_vspace(5)
        for line in lines:
            self.b.ensure(lead)
            top = self.b.y
            self.b.fill_rect(self.b.left, top - lead, self.b.width, lead, (0.965, 0.972, 0.980))
            self.b.add_vspace(lead)
            self._draw(line, self.b.left + 9, self.b.y + lead * 0.28)
        self.b.add_vspace(9)

    def quote(self, block: Block) -> None:
        indent = 17.0
        tokens = _tokenize(block.runs, self.base, GRAY)
        lines = _wrap(tokens, self.b.width - indent - 10)
        self.b.add_vspace(4)
        for line in lines:
            self.b.ensure(self.leading)
            top = self.b.y
            self.b.fill_rect(self.b.left + 2, top - self.leading, 2.4, self.leading, (0.82, 0.85, 0.89))
            self.b.add_vspace(self.leading)
            self._draw(line, self.b.left + indent, self.b.y + self.leading * 0.25)
        self.b.add_vspace(8)

    def rule(self) -> None:
        self.b.ensure(18)
        self.b.add_vspace(9)
        self.b.draw_line(self.b.left, self.b.y, self.b.right, self.b.y, LIGHT, 0.8)
        self.b.add_vspace(9)

    def image(self, block: Block) -> None:
        data = _load_image_bytes(block.src)
        if data is None:
            if block.alt:
                self.paragraph(Block.paragraph(f"[图片] {block.alt}"))
            return
        key = self.b.add_image(data, block.alt or "image")
        if key:
            self.b.place_image(key)

    def table(self, block: Block) -> None:
        matrix = block.table_matrix()
        if not matrix:
            return
        cols = max(len(r) for r in matrix)
        matrix = [row + [""] * (cols - len(row)) for row in matrix]
        size = max(7.5, min(self.base - 1.0, 10.5))
        lead = size * 1.35
        pad = 4.5
        thead = max(0, min(block.header_rows, len(matrix)))
        header_rows = matrix[:thead]
        body_rows = matrix[thead:]
        available = self.b.width
        # 依据内容估算列宽
        natural = [0.0] * cols
        for row in matrix:
            for i, cell in enumerate(row):
                natural[i] = max(natural[i], text_width(cell, "H", size))
        for i in range(cols):
            natural[i] = min(max(natural[i] + pad * 2, 34.0), available * 0.6)
        total = sum(natural) or 1.0
        if total > available:
            widths = [max(28.0, w * available / total) for w in natural]
        else:
            extra = available - total
            widths = [w + extra / cols for w in natural]

        def row_height(cells: Sequence[str]) -> tuple[float, list[list[_Tok]]]:
            wrapped = []
            max_lines = 1
            for i, text in enumerate(cells):
                tokens = _tokenize([Run(text)], size, BLACK)
                lines = _wrap(tokens, max(10.0, widths[i] - pad * 2))
                wrapped.append(lines)
                max_lines = max(max_lines, len(lines))
            return max_lines * lead + pad * 2, wrapped

        def draw_row(cells: Sequence[str], is_header: bool) -> None:
            height, wrapped = row_height(cells)
            self.b.ensure(height)
            y_top = self.b.y
            if is_header:
                self.b.fill_rect(self.b.left, y_top - height, self.b.width, height, (0.949, 0.961, 0.973))
            x = self.b.left
            for i, cell in enumerate(cells):
                cell_top = y_top - pad
                for line in wrapped[i]:
                    self._draw(line, x + pad, cell_top - lead * 0.78)
                    cell_top -= lead
                x += widths[i]
            # 边框
            self.b.stroke_rect(self.b.left, y_top - height, sum(widths), height, LIGHT, 0.6)
            x = self.b.left
            for width in widths[:-1]:
                x += width
                self.b.draw_line(x, y_top, x, y_top - height, LIGHT, 0.6)
            if is_header:
                self.b.draw_line(self.b.left, y_top - height, self.b.left + sum(widths), y_top - height, LIGHT, 0.8)
            self.b.add_vspace(height)

        for row in header_rows:
            draw_row(row, True)
        for row in body_rows:
            draw_row(row, False)
        self.b.add_vspace(10)


def _load_image_bytes(src: str) -> bytes | None:
    if not src:
        return None
    if src.startswith("data:"):
        try:
            _, data = src.split(",", 1)
            return base64.b64decode(data)
        except Exception:
            return None
    path = Path(src)
    if path.exists() and path.is_file():
        try:
            return path.read_bytes()
        except OSError:
            return None
    return None


# --------------------------------------------------------------------------
# 对外：写 PDF
# --------------------------------------------------------------------------
def write_pdf(doc: Doc, path: Path, opts: Options) -> None:
    builder = PdfBuilder(opts, title=doc.title, author=doc.author)
    layout = _Layout(builder, opts)

    if doc.title and not any(b.kind == "heading" for b in doc.blocks[:1]):
        banner = Block.heading(doc.title, 1)
        layout.heading(banner)
        builder.add_vspace(4)

    for block in doc.blocks:
        if block.kind == "heading":
            layout.heading(block)
        elif block.kind == "paragraph":
            layout.paragraph(block)
        elif block.kind == "list_item":
            layout.list_item(block)
        elif block.kind == "code":
            layout.code(block)
        elif block.kind == "quote":
            layout.quote(block)
        elif block.kind == "rule":
            layout.rule()
        elif block.kind == "table":
            layout.table(block)
        elif block.kind == "image":
            layout.image(block)
        elif block.kind == "page_break":
            builder.new_page()

    _decorate_pages(builder)
    Path(path).write_bytes(builder.to_bytes())


def _decorate_pages(builder: PdfBuilder) -> None:
    total = len(builder.pages)
    for index, ops in enumerate(builder.pages):
        label = f"{index + 1} / {total}"
        width = text_width(label, "H", 8.5)
        x = builder.page_w / 2 - width / 2
        ops.append(
            "BT 0.55 0.58 0.62 rg /F1 8.50 Tf 1 0 0 1 %.2f %.2f Tm (%s) Tj ET"
            % (x, builder.bottom * 0.45, label)
        )
        ops.append(
            "0.80 0.83 0.86 RG 0.50 w %.2f %.2f m %.2f %.2f l S"
            % (builder.left, builder.bottom * 0.92, builder.right, builder.bottom * 0.92)
        )


# --------------------------------------------------------------------------
# 对外：读 PDF（文本提取）
# --------------------------------------------------------------------------
_OBJ_RE = re.compile(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", re.S | re.I)
_PAGE_RE = re.compile(rb"/Type\s*/Page[^s]", re.I)
_OP_RE = re.compile(
    rb"""
      /(?P<font>[^\s/\[\]()<>{}]+)\s+(?P<size>[-+]?[\d.]+)\s+Tf
    | (?P<tdx>[-+]?[\d.]+)\s+(?P<tdy>[-+]?[\d.]+)\s+(?:Td|TD)
    | (?P<tm_a>[-+]?[\d.]+)\s+(?P<tm_b>[-+]?[\d.]+)\s+(?P<tm_c>[-+]?[\d.]+)\s+
      (?P<tm_d>[-+]?[\d.]+)\s+(?P<tm_e>[-+]?[\d.]+)\s+(?P<tm_f>[-+]?[\d.]+)\s+Tm
    | (?P<leading>[-+]?[\d.]+)\s+TL
    | (?P<tstar>T\*)
    | (?P<show>(?:\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)\s*Tj)
    | (?P<showarr>\[(?P<arr>(?:[^\]\\]|\\.)*)\]\s*TJ)
    | (?P<nextline>(?:\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>)\s*(?:'|"))
    """,
    re.S | re.X,
)


def _decode_pdf_string(raw: bytes) -> bytes:
    if raw.startswith(b"<"):
        hexpart = re.sub(rb"[^0-9A-Fa-f]", b"", raw[1:-1])
        if len(hexpart) % 2:
            hexpart += b"0"
        try:
            return bytes.fromhex(hexpart.decode())
        except ValueError:
            return b""
    body = raw[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i:i + 1]
        if ch == b"\\":
            i += 1
            if i >= len(body):
                break
            nxt = body[i:i + 1]
            if nxt in b"nrtbf":
                out += {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}[nxt]
                i += 1
            elif nxt.isdigit():
                digits = body[i:i + 3]
                out.append(int(digits, 8) & 0xFF)
                i += len(digits)
            elif nxt in (b"\n", b"\r"):
                i += 1
            else:
                out += nxt
                i += 1
        else:
            out += ch
            i += 1
    return bytes(out)


def _text_from_bytes(data: bytes, is_cjk: bool) -> str:
    if is_cjk:
        if len(data) % 2:
            data = data + b"\x00"
        try:
            return data.decode("utf-16-be", errors="replace")
        except Exception:
            return ""
    return data.decode("cp1252", errors="replace")


def _parse_objects(raw: bytes) -> dict[int, bytes]:
    objects: dict[int, bytes] = {}
    for match in _OBJ_RE.finditer(raw):
        try:
            num = int(match.group(1))
        except ValueError:
            continue
        objects[num] = match.group(3)
    return objects


def _stream_of(body: bytes) -> bytes | None:
    match = re.search(rb"stream\r?\n?", body)
    if not match:
        return None
    start = match.end()
    end = body.find(b"endstream", start)
    if end < 0:
        return None
    data = body[start:end]
    if data.endswith(b"\r\n"):
        data = data[:-2]
    elif data.endswith(b"\n") or data.endswith(b"\r"):
        data = data[:-1]
    if b"FlateDecode" in body[:match.start()]:
        try:
            return zlib.decompress(data)
        except zlib.error:
            try:
                return zlib.decompressobj().decompress(data)
            except zlib.error:
                return None
    return data


def _page_order(objects: dict[int, bytes], pages_tree: bytes) -> list[int]:
    kids = re.search(rb"/Kids\s*\[(.*?)\]", pages_tree, re.S)
    if not kids:
        return []
    order: list[int] = []
    for token in re.finditer(rb"(\d+)\s+0\s+R", kids.group(1)):
        ref = int(token.group(1))
        body = objects.get(ref, b"")
        if _PAGE_RE.search(body) and b"/Contents" in body:
            order.append(ref)
        else:
            order.extend(_page_order(objects, body))
    return order


def extract_pdf_text(path: Path) -> str:
    raw = Path(path).read_bytes()
    objects = _parse_objects(raw)
    # 页面顺序
    page_ids: list[int] = []
    for root_body in _find_pages_root(objects):
        page_ids = _page_order(objects, root_body)
        if page_ids:
            break
    if not page_ids:
        page_ids = sorted(num for num, body in objects.items() if _PAGE_RE.search(body))

    pages_text: list[str] = []
    for pid in page_ids:
        body = objects.get(pid, b"")
        content = _page_content(objects, body)
        if not content:
            continue
        fonts = _page_fonts(objects, body)
        pages_text.append(_text_from_content(content, fonts))
    text = "\n\f\n".join(p.strip("\n") for p in pages_text if p.strip())
    return text


def _find_pages_root(objects: dict[int, bytes]) -> list[bytes]:
    bodies = [body for body in objects.values() if re.search(rb"/Type\s*/Pages\b", body)]
    bodies.sort(key=lambda b: -len(b))
    return bodies


def _page_content(objects: dict[int, bytes], page_body: bytes) -> bytes:
    match = re.search(rb"/Contents\s*(\[[^\]]*\]|\d+\s+0\s+R)", page_body, re.S)
    if not match:
        return b""
    chunk = match.group(1)
    pieces: list[bytes] = []
    for ref in re.finditer(rb"(\d+)\s+0\s+R", chunk):
        num = int(ref.group(1))
        stream = _stream_of(objects.get(num, b""))
        if stream:
            pieces.append(stream)
    return b"\n".join(pieces)


def _page_fonts(objects: dict[int, bytes], page_body: bytes) -> dict[str, bool]:
    """返回 {字体资源名: 是否 CJK}。"""
    result: dict[str, bool] = {}
    resources = re.search(rb"/Resources\s*(\d+\s+0\s+R|<<.*?>>)", page_body, re.S)
    if not resources:
        return result
    chunk = resources.group(1)
    if chunk.strip().endswith(b"R"):
        num = int(re.search(rb"(\d+)", chunk).group(1))
        chunk = objects.get(num, b"")
    font_dict = re.search(rb"/Font\s*(\d+\s+0\s+R|<<.*?>>)", chunk, re.S)
    if not font_dict:
        return result
    block = font_dict.group(1)
    if block.strip().endswith(b"R"):
        num = int(re.search(rb"(\d+)", block).group(1))
        block = objects.get(num, b"")
    for match in re.finditer(rb"/([A-Za-z0-9_.+-]+)\s+(\d+)\s+0\s+R", block):
        name = match.group(1).decode("latin-1")
        font_body = objects.get(int(match.group(2)), b"")
        result[name] = b"/Type0" in font_body or b"Type0" in font_body
    return result


def _text_from_content(content: bytes, fonts: dict[str, bool]) -> str:
    lines: list[tuple[float, float, str]] = []
    buf: list[str] = []
    buf_y = 0.0
    x = 0.0
    x_end = 0.0
    y = 0.0
    leading = 12.0
    size = 12.0
    current_cjk = False
    scale = 1.0

    def flush() -> None:
        nonlocal buf
        text = "".join(buf).strip()
        if text:
            lines.append((round(buf_y, 1), x, text))
        buf = []

    def emit(text: str) -> None:
        nonlocal buf, buf_y, x_end
        if not text:
            return
        if buf and abs(buf_y - y) > max(2.0, size * 0.35):
            flush()
        if not buf:
            buf_y = y
        elif x > x_end + max(1.2, size * 0.22):
            buf.append(" ")
        buf.append(text)
        width = text_width(text, CJK_FONT_KEY if current_cjk else "H", size)
        x_end = x + width

    for m in _OP_RE.finditer(content):
        if m.group("font"):
            name = m.group("font").decode("latin-1")
            current_cjk = fonts.get(name, False)
            try:
                size = float(m.group("size"))
            except (TypeError, ValueError):
                size = 12.0
        elif m.group("tdx") is not None:
            try:
                x += float(m.group("tdx")) * scale
                y += float(m.group("tdy")) * scale
            except (TypeError, ValueError):
                pass
        elif m.group("tm_e") is not None:
            try:
                scale = float(m.group("tm_a")) or 1.0
                x = float(m.group("tm_e"))
                y = float(m.group("tm_f"))
                x_end = x
            except (TypeError, ValueError):
                pass
        elif m.group("leading") is not None:
            try:
                leading = float(m.group("leading")) or size
            except (TypeError, ValueError):
                leading = size
        elif m.group("tstar"):
            y -= leading
        elif m.group("show") is not None:
            raw = m.group("show").strip()
            raw = raw[: raw.rfind(b"T")].strip()
            emit(_text_from_bytes(_decode_pdf_string(raw), current_cjk))
        elif m.group("arr") is not None:
            for item in re.finditer(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]*>|[-+]?[\d.]+", m.group("arr")):
                piece = item.group(0)
                if piece.startswith(b"(") or piece.startswith(b"<"):
                    text = _text_from_bytes(_decode_pdf_string(piece), current_cjk)
                    emit(text)
                    x = x_end
                else:
                    try:
                        adjust = float(piece)
                    except ValueError:
                        continue
                    if adjust <= -180 and buf and not buf[-1].endswith(" "):
                        buf.append(" ")
                        x_end = x + size * 0.3
        elif m.group("nextline") is not None:
            flush()
            y -= leading
    flush()

    if not lines:
        return ""
    lines.sort(key=lambda item: (-item[0], item[1]))
    # 合并同一基线上的片段
    merged: list[list] = []
    for y_pos, x_pos, text in lines:
        if merged and abs(float(merged[-1][0]) - y_pos) < 1.5:
            merged[-1][2] = str(merged[-1][2]) + text
        else:
            merged.append([y_pos, x_pos, text])
    return _group_paragraphs(merged)


def _group_paragraphs(lines: Sequence[Sequence]) -> str:
    if not lines:
        return ""
    gaps = [float(lines[i][0]) - float(lines[i + 1][0]) for i in range(len(lines) - 1)]
    gaps = [g for g in gaps if 0 < g < 100]
    gaps.sort()
    median = gaps[len(gaps) // 2] if gaps else 14.0
    widths = [len(str(line[2])) for line in lines]
    max_width = max(widths) if widths else 1

    out: list[str] = []
    for index, line in enumerate(lines):
        text = str(line[2])
        if index == 0:
            out.append(text)
            continue
        gap = float(lines[index - 1][0]) - float(line[0])
        prev_text = str(lines[index - 1][2])
        prev_width = len(prev_text)
        if gap > median * 1.45 or prev_width < max_width * 0.55 or prev_text.endswith(("。", "！", "？", ".", ":", "：", "；", ";")):
            out.append("\n\n" + text)
        elif prev_text.endswith(("-", "—")):
            out.append(text)
        else:
            out.append("\n" + text)
    return "".join(out)


_CJK_TAIL = re.compile(r"[\u3000-\u9fff\uff00-\uffef]$")
_CJK_HEAD = re.compile(r"^[\u3000-\u9fff\uff00-\uffef]")


def read_pdf(path: Path, opts: Options | None = None) -> Doc:
    text = extract_pdf_text(path)
    if not text.strip():
        from ..errors import ConversionFailedError

        raise ConversionFailedError(
            "这个 PDF 里没有可提取的文字（可能是扫描件或纯图片），无法转换为文本格式。",
            hint="可以先用 OCR 工具识别，再转换。",
        )
    doc = Doc()
    for chunk in re.split(r"\n\s*\n", text):
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if not lines:
            continue
        joined = lines[0]
        for line in lines[1:]:
            if _CJK_TAIL.search(joined) or _CJK_HEAD.match(line) or joined.endswith("-"):
                joined += line
            else:
                joined += " " + line
        doc.add(Block.paragraph(joined.strip()))
    return doc


def register() -> None:
    from .base import reader, writer

    reader("pdf", read_pdf, label="读取 PDF 文本")
    writer("pdf", write_pdf, label="写入 PDF")
