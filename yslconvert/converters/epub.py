"""EPUB 电子书读写。

生成的是符合 EPUB 3.0 的标准结构（未压缩的 mimetype + container.xml +
content.opf + nav.xhtml + 每章 XHTML），可以直接用阅读器打开。
读取时按 spine 顺序解析各章 XHTML。
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
import zipfile
from pathlib import Path
from typing import Iterable, Sequence
from xml.sax.saxutils import escape

from ..model import Block, Doc, Run
from ..registry import Options
from . import htmlfmt

CONTAINER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""

STYLE_CSS = """
body { font-family: "Noto Serif CJK SC", "Songti SC", "SimSun", serif; line-height: 1.8;
       margin: 0 5%; color: #1f2328; }
h1, h2, h3 { font-family: "Noto Sans CJK SC", "Microsoft YaHei", sans-serif; line-height: 1.35; }
h1 { font-size: 1.7em; margin: 1.2em 0 .8em; }
h2 { font-size: 1.35em; margin: 1.1em 0 .6em; }
p { margin: .7em 0; text-align: justify; }
blockquote { margin: 1em 1.2em; padding-left: 1em; border-left: 3px solid #d0d7de; color: #57606a; }
pre { background: #f6f8fa; padding: .8em; border-radius: 4px; overflow-x: auto;
      font-size: .85em; white-space: pre-wrap; }
code { font-family: "Consolas", monospace; }
table { border-collapse: collapse; width: 100%; margin: 1em 0; font-size: .9em; }
th, td { border: 1px solid #d0d7de; padding: .4em .6em; }
th { background: #f2f4f6; }
img { max-width: 100%; }
"""

_VOID_RE = re.compile(r"<(br|hr|img|col|area|base|embed|input|link|meta|source|track|wbr)\b([^>]*)>")


def _xhtml(html: str) -> str:
    """把 HTML 片段变成自闭合的 XHTML 片段。"""

    def repl(match: re.Match) -> str:
        tag, attrs = match.group(1), match.group(2)
        if attrs.rstrip().endswith("/"):
            return match.group(0)
        return f"<{tag}{attrs}/>"

    return _VOID_RE.sub(repl, html)


# --------------------------------------------------------------------------
# 生成
# --------------------------------------------------------------------------
def _split_chapters(doc: Doc) -> list[tuple[str, list[Block]]]:
    chapters: list[tuple[str, list[Block]]] = []
    current: list[Block] = []
    title = doc.title or "正文"
    started = False
    for block in doc.blocks:
        if block.kind == "heading" and block.level <= 2:
            if current or started:
                chapters.append((title, current))
            title = block.text.strip() or f"第 {len(chapters) + 1} 章"
            current = []
            started = True
        else:
            current.append(block)
    chapters.append((title, current))
    if not any(blocks for _, blocks in chapters):
        chapters = [(doc.title or "正文", [Block.paragraph(doc.title or "")])]
    return chapters


def write_epub(doc: Doc, path: Path, opts: Options) -> None:
    chapters = _split_chapters(doc)
    book_id = "urn:uuid:" + str(uuid.uuid4())
    modified = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")
    title = doc.title or (chapters[0][0] if chapters else "未命名")
    author = doc.author or "YiStarLine"

    files: dict[str, str] = {}
    for index, (chapter_title, blocks) in enumerate(chapters, start=1):
        body = Doc(blocks=blocks)
        inner = _xhtml(htmlfmt.render_html(body, standalone=False))
        heading = "" if (blocks and blocks[0].kind == "heading") else (
            f"<h1>{escape(chapter_title)}</h1>\n"
        )
        files[f"text/ch{index}.xhtml"] = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            "<!DOCTYPE html>\n"
            '<html xmlns="http://www.w3.org/1999/xhtml" lang="zh-CN">\n<head>\n'
            '<meta charset="utf-8"/>\n'
            f"<title>{escape(chapter_title)}</title>\n"
            '<link rel="stylesheet" type="text/css" href="../style.css"/>\n'
            "</head>\n<body>\n"
            f"{heading}{inner}\n"
            "</body>\n</html>\n"
        )

    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
    ]
    spine: list[str] = []
    for index, (chapter_title, _) in enumerate(chapters, start=1):
        manifest.append(
            f'<item id="ch{index}" href="text/ch{index}.xhtml" media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="ch{index}"/>')

    nav_items = "\n".join(
        f'      <li><a href="text/ch{i}.xhtml">{escape(t)}</a></li>'
        for i, (t, _) in enumerate(chapters, start=1)
    )
    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN">\n'
        '<head><meta charset="utf-8"/><title>目录</title></head>\n<body>\n'
        '  <nav epub:type="toc" id="toc">\n    <h1>目录</h1>\n    <ol>\n'
        f"{nav_items}\n"
        "    </ol>\n  </nav>\n</body>\n</html>\n"
    )

    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="bookid">{book_id}</dc:identifier>\n'
        f"    <dc:title>{escape(title)}</dc:title>\n"
        "    <dc:language>zh-CN</dc:language>\n"
        f"    <dc:creator>{escape(author)}</dc:creator>\n"
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n    " + "\n    ".join(manifest) + "\n  </manifest>\n"
        "  <spine>\n    " + "\n    ".join(spine) + "\n  </spine>\n"
        "</package>\n"
    )

    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER_XML, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr("OEBPS/style.css", STYLE_CSS, compress_type=zipfile.ZIP_DEFLATED)
        for name, content in files.items():
            archive.writestr("OEBPS/" + name, content, compress_type=zipfile.ZIP_DEFLATED)


# --------------------------------------------------------------------------
# 读取
# --------------------------------------------------------------------------
def read_epub(path: Path, opts: Options | None = None) -> Doc:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        opf_path = _find_opf(archive, names)
        base = opf_path.rsplit("/", 1)[0] + "/" if "/" in opf_path else ""
        opf = archive.read(opf_path).decode("utf-8", errors="replace")
        title = _meta(opf, "title")
        author = _meta(opf, "creator")
        manifest = {
            item_id: href
            for item_id, href in re.findall(
                r'<item\b[^>]*\bid="([^"]+)"[^>]*\bhref="([^"]+)"', opf
            )
        }
        manifest.update({
            item_id: href
            for href, item_id in re.findall(
                r'<item\b[^>]*\bhref="([^"]+)"[^>]*\bid="([^"]+)"', opf
            )
        })
        spine_ids = re.findall(r'<itemref\b[^>]*\bidref="([^"]+)"', opf)
        order = [manifest[i] for i in spine_ids if i in manifest]
        if not order:
            order = [n for n in names if n.lower().endswith((".xhtml", ".html", ".htm"))]

        doc = Doc(title=title, author=author)
        for index, href in enumerate(order, start=1):
            full = _join(base, href)
            if full not in names:
                continue
            try:
                raw = archive.read(full)
            except KeyError:
                continue
            text = raw.decode("utf-8", errors="replace")
            chapter = htmlfmt.parse_html(text)
            heading = ""
            for block in chapter.blocks:
                if block.kind == "heading":
                    heading = block.text.strip()
                    break
            if heading:
                doc.add(Block.heading(heading, 2))
            added = 0
            for block in chapter.blocks:
                if block.kind == "heading" and block.text.strip() == heading and not added:
                    added += 1
                    continue
                doc.add(block)
                added += 1
        if not doc.blocks:
            raise ValueError("这个 EPUB 里没有可读的正文内容")
    return doc


def _find_opf(archive: zipfile.ZipFile, names: Sequence[str]) -> str:
    try:
        container = archive.read("META-INF/container.xml").decode("utf-8", errors="replace")
        match = re.search(r'full-path="([^"]+)"', container)
        if match and match.group(1) in names:
            return match.group(1)
    except KeyError:
        pass
    for name in names:
        if name.lower().endswith(".opf"):
            return name
    raise ValueError("不是有效的 EPUB 文件（缺少 content.opf）")


def _meta(opf: str, tag: str) -> str:
    match = re.search(rf"<dc:{tag}[^>]*>(.*?)</dc:{tag}>", opf, re.S)
    return _unescape(match.group(1)).strip() if match else ""


def _unescape(text: str) -> str:
    return (
        text.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&amp;", "&")
    )


def _join(base: str, href: str) -> str:
    href = href.split("#", 1)[0]
    if href.startswith("/"):
        return href.lstrip("/")
    parts = (base + href).split("/")
    stack: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if stack:
                stack.pop()
            continue
        stack.append(part)
    return "/".join(stack)


def register() -> None:
    from .base import reader, writer

    reader("epub", read_epub, label="读取 EPUB")
    writer("epub", write_epub, label="生成 EPUB")
