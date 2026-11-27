"""PPTX → 自包含 HTML 放映页。

不是把幻灯片压成大纲，而是按原始坐标重建成可放映的网页：

* **版式**：形状/图片按 EMU 坐标绝对定位，整页按窗口等比缩放
* **文字**：字号、粗斜体、颜色、对齐、项目符号层级、超链接
* **图片**：从 ``ppt/media`` 取出并内联成 data URI（PNG/JPEG/GIF/BMP/WebP/SVG）
* **表格**：``a:tbl`` 还原成 HTML 表格
* **切换**：``p:transition`` 的 fade / push / wipe / cover 映射成 CSS 过渡
* **入场动画**：从 ``p:timing`` 里提取每个形状的延迟，映射成 CSS animation-delay
* **交互**：键盘（←/→/空格/Home/End）、点击翻页、页码、超链接（内部跳页 / 外部打开）
* **备注**：按 N 显示讲者备注

占位符（标题/正文）通常不在幻灯片里写坐标，本模块会回退到 slideLayout 里的
同 ``p:ph`` 占位符继承位置，这样真实 PPT 也能摆对。

生成的页面只用 ES5 + CSS3，IE11（EXE 里的 WebBrowser 控件）也能正常放映。
"""

from __future__ import annotations

import base64
import html as html_lib
import posixpath
import re
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
}
EMU_PER_INCH = 914400
PX_PER_INCH = 96.0
_IMAGE_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".bmp": "image/bmp", ".webp": "image/webp", ".tif": "image/tiff", ".tiff": "image/tiff",
    ".svg": "image/svg+xml",
}
#: 占位符没写字号时的兜底（pt）
_DEFAULT_SIZES = {"title": 36.0, "ctrTitle": 40.0, "subTitle": 22.0, "body": 20.0,
                  "obj": 20.0, "tx": 18.0, "": 18.0}


def _q(prefix: str, tag: str) -> str:
    return "{%s}%s" % (NS[prefix], tag)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _emu(value: str | None) -> float:
    try:
        return float(value or 0) / EMU_PER_INCH * PX_PER_INCH
    except (TypeError, ValueError):
        return 0.0


def _pt(value: str | None, default: float) -> float:
    try:
        return float(value) / 100.0 * PX_PER_INCH / 72.0
    except (TypeError, ValueError):
        return default * PX_PER_INCH / 72.0


def _esc(text: str) -> str:
    return html_lib.escape(text, quote=False)


def _attr(text: str) -> str:
    return html_lib.escape(text, quote=True)


# --------------------------------------------------------------------------
# 包解析
# --------------------------------------------------------------------------
class _Package:
    def __init__(self, path: Path) -> None:
        self.zip = zipfile.ZipFile(path)
        self._rels_cache: dict[str, dict[str, tuple[str, str, bool]]] = {}
        self._media_cache: dict[str, str] = {}

    def close(self) -> None:
        self.zip.close()

    def names(self) -> list[str]:
        return self.zip.namelist()

    def read(self, part: str) -> bytes | None:
        try:
            return self.zip.read(part)
        except KeyError:
            return None

    def xml(self, part: str):
        raw = self.read(part)
        if raw is None:
            return None
        try:
            return ET.fromstring(raw)
        except ET.ParseError:
            return None

    def rels(self, part: str) -> dict[str, tuple[str, str, bool]]:
        """返回 {rId: (类型末段, 绝对部件名或外部地址, 是否外部)}。"""
        if part in self._rels_cache:
            return self._rels_cache[part]
        base = posixpath.dirname(part)
        name = posixpath.basename(part)
        rels_part = posixpath.join(base, "_rels", name + ".rels")
        result: dict[str, tuple[str, str, bool]] = {}
        root = self.xml(rels_part)
        if root is not None:
            for rel in root:
                rid = rel.get("Id", "")
                rtype = (rel.get("Type") or "").rsplit("/", 1)[-1]
                target = rel.get("Target") or ""
                external = (rel.get("TargetMode") or "") == "External"
                if not external:
                    target = posixpath.normpath(posixpath.join(base, target))
                result[rid] = (rtype, target, external)
        self._rels_cache[part] = result
        return result

    def data_uri(self, part: str) -> str:
        if part in self._media_cache:
            return self._media_cache[part]
        raw = self.read(part)
        if raw is None:
            return ""
        mime = _IMAGE_MIME.get(posixpath.splitext(part)[1].lower(), "")
        if not mime or len(raw) > 24 * 1024 * 1024:
            return ""
        uri = "data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii"))
        self._media_cache[part] = uri
        return uri


# --------------------------------------------------------------------------
# 动画 / 切换
# --------------------------------------------------------------------------
def _timing_delays(slide_root) -> dict[str, float]:
    """从 p:timing 里提取 {形状 id: 延迟秒}。

    做法：先建父子索引，再从每个 ``p:spTgt`` 往上走，把沿途 ``p:stCondLst``
    里的 ``delay`` 累加起来——这正是 PowerPoint 动画树的「链式延迟」语义。
    """
    delays: dict[str, float] = {}
    timing = slide_root.find(_q("p", "timing"))
    if timing is None:
        return delays
    parent_map = {child: parent for parent in timing.iter() for child in parent}

    def chain_delay(node) -> float:
        total = 0.0
        cursor = node
        while cursor is not None:
            for cond_list in cursor.findall(_q("p", "stCondLst")):
                for cond in cond_list.findall(_q("p", "cond")):
                    try:
                        total += float(cond.get("delay") or 0) / 1000.0
                    except (TypeError, ValueError):
                        pass
            cursor = parent_map.get(cursor)
        return total

    for target in timing.iter(_q("p", "spTgt")):
        spid = target.get("spid")
        if not spid:
            continue
        delay = chain_delay(target)
        if spid not in delays or delay < delays[spid]:
            delays[spid] = delay
    return delays


def _transition_of(slide_root) -> str:
    transition = slide_root.find(_q("p", "transition"))
    if transition is None:
        return ""
    for child in transition:
        name = _local(child.tag)
        if name in ("fade", "push", "wipe", "cover", "split", "zoom", "dissolve", "cut"):
            if name == "cut":
                return ""
            return "fade" if name in ("dissolve",) else name
    return ""


# --------------------------------------------------------------------------
# 形状渲染
# --------------------------------------------------------------------------
def _theme_color(root, scheme: str) -> str:
    """把 schemeClr 名称映射到一组常见配色（近似 Office 默认主题）。"""
    palette = {
        "tx1": "#1f2328", "tx2": "#3c444d", "bg1": "#ffffff", "bg2": "#f3f4f6",
        "accent1": "#0b66d9", "accent2": "#e46c0a", "accent3": "#8a8f98",
        "accent4": "#2f9e44", "accent5": "#7048e8", "accent6": "#0f8b8d",
        "dk1": "#000000", "lt1": "#ffffff", "hlink": "#0969da", "folHlink": "#8250df",
    }
    return palette.get(scheme, "#1f2328")


def _run_color(run_props) -> str:
    if run_props is None:
        return ""
    solid = run_props.find(_q("a", "solidFill"))
    if solid is None:
        return ""
    rgb = solid.find(_q("a", "srgbClr"))
    if rgb is not None and re.fullmatch(r"[0-9A-Fa-f]{6}", rgb.get("val") or ""):
        return "#" + (rgb.get("val") or "").lower()
    scheme = solid.find(_q("a", "schemeClr"))
    if scheme is not None:
        return _theme_color(None, scheme.get("val") or "")
    return ""


def _runs_html(paragraph, pkg: _Package, rels: dict, size_default: float,
               slide_links: dict[str, str]) -> str:
    """把 a:p 渲染成一个 <span> 序列（段落级样式由调用方包在外层）。"""
    parts: list[str] = []
    for runner in paragraph:
        tag = _local(runner.tag)
        if tag == "r":
            rpr = runner.find(_q("a", "rPr"))
            text = runner.findtext(_q("a", "t")) or ""
            if not text:
                continue
            style = []
            size = _pt(rpr.get("sz") if rpr is not None else None, 0) if rpr is not None else 0
            if size <= 0:
                size = size_default
            style.append("font-size:%.1fpx" % size)
            if rpr is not None:
                if (rpr.get("b") or "") in ("1", "true"):
                    style.append("font-weight:700")
                if (rpr.get("i") or "") in ("1", "true"):
                    style.append("font-style:italic")
                if (rpr.get("u") or "") not in ("", "none"):
                    style.append("text-decoration:underline")
                color = _run_color(rpr)
                if color:
                    style.append("color:%s" % color)
                link = rpr.find(_q("a", "hlinkClick"))
                href = _resolve_link(link, rels, slide_links)
                if href:
                    return_parts = '<a href="%s" target="_blank">%s</a>' % (
                        _attr(href), _esc(text).replace("\n", "<br>"))
                    parts.append('<span style="%s">%s</span>' % (";".join(style), return_parts))
                    continue
            parts.append('<span style="%s">%s</span>' % (";".join(style),
                                                         _esc(text).replace("\n", "<br>")))
        elif tag == "br":
            parts.append("<br>")
        elif tag in ("fld",):
            text = runner.findtext(_q("a", "t")) or ""
            if text:
                parts.append(_esc(text))
    return "".join(parts)


def _resolve_link(link_el, rels: dict, slide_links: dict[str, str]) -> str:
    if link_el is None:
        return ""
    rid = link_el.get(_q("r", "id"))
    if not rid or rid not in rels:
        return ""
    rtype, target, external = rels[rid]
    if external:
        return target
    if target in slide_links:
        return "#" + slide_links[target]
    return ""


def _text_body_html(body, pkg: _Package, rels: dict, default_size: float,
                    slide_links: dict[str, str]) -> str:
    paragraphs: list[str] = []
    for para in body.findall(_q("a", "p")):
        ppr = para.find(_q("a", "pPr"))
        align = "left"
        level = 0
        bullet = ""
        if ppr is not None:
            if (ppr.get("algn") or "") == "ctr":
                align = "center"
            elif (ppr.get("algn") or "") == "r":
                align = "right"
            try:
                level = int(ppr.get("lvl") or 0)
            except ValueError:
                level = 0
            if ppr.find(_q("a", "buChar")) is not None:
                bullet = "•"
            elif ppr.find(_q("a", "buAutoNum")) is not None:
                bullet = "·"
        content = _runs_html(para, pkg, rels, default_size, slide_links)
        if not content.strip():
            continue
        indent = level * 22
        marker = ('<span class="bullet">%s</span>' % bullet) if bullet else ""
        paragraphs.append(
            '<p class="par" style="text-align:%s;margin-left:%dpx">%s%s</p>'
            % (align, indent, marker, content)
        )
    return "".join(paragraphs)


def _xfrm_of(element) -> tuple[float, float, float, float] | None:
    xfrm = element.find(_q("p", "spPr") + "/" + _q("a", "xfrm"))
    if xfrm is None:
        xfrm = element.find(".//" + _q("a", "xfrm"))
    if xfrm is None:
        # 表格/图表用 p:xfrm（子节点同样是 a:off / a:ext）
        xfrm = element.find(_q("p", "xfrm"))
    if xfrm is None:
        xfrm = element.find(".//" + _q("p", "xfrm"))
    if xfrm is None:
        return None
    off = xfrm.find(_q("a", "off"))
    ext = xfrm.find(_q("a", "ext"))
    if off is None or ext is None:
        return None
    return (_emu(off.get("x")), _emu(off.get("y")), _emu(ext.get("cx")), _emu(ext.get("cy")))


def _placeholder_key(element) -> tuple[str, str]:
    ph = element.find(".//" + _q("p", "nvPr") + "/" + _q("p", "ph"))
    if ph is None:
        return "", ""
    return (ph.get("type") or "body", ph.get("idx") or "")


def _layout_xfrm_map(pkg: _Package, slide_part: str) -> dict[tuple[str, str], tuple]:
    rels = pkg.rels(slide_part)
    layout_part = ""
    for rtype, target, external in rels.values():
        if rtype == "slideLayout" and not external:
            layout_part = target
            break
    if not layout_part:
        return {}
    root = pkg.xml(layout_part)
    if root is None:
        return {}
    mapping: dict[tuple[str, str], tuple] = {}
    for sp in root.iter(_q("p", "sp")):
        key = _placeholder_key(sp)
        if not key[0] and not key[1]:
            continue
        box = _xfrm_of(sp)
        if box:
            mapping[key] = box
            mapping[(key[0], "")] = mapping.get((key[0], ""), box)
    return mapping


def _shape_html(element, pkg: _Package, rels: dict, slide_links: dict[str, str],
                delays: dict[str, float], layout_map: dict) -> str:
    tag = _local(element.tag)
    if tag == "grpSp":
        inner = "".join(
            _shape_html(child, pkg, rels, slide_links, delays, layout_map)
            for child in element
            if _local(child.tag) in ("sp", "pic", "graphicFrame", "grpSp")
        )
        box = _xfrm_of(element)
        if box and inner:
            x, y, w, h = box
            return ('<div class="group" style="left:%.1fpx;top:%.1fpx;width:%.1fpx;'
                    'height:%.1fpx">%s</div>' % (x, y, w, h, inner))
        return inner

    box = _xfrm_of(element)
    if box is None and tag == "sp":
        box = layout_map.get(_placeholder_key(element))
        box = box or layout_map.get((_placeholder_key(element)[0], ""))
    if box is None:
        return ""
    x, y, w, h = box
    style = "left:%.1fpx;top:%.1fpx;width:%.1fpx;height:%.1fpx;" % (x, y, w, h)
    c_nv = element.find(".//" + _q("p", "cNvPr"))
    shape_id = c_nv.get("id") if c_nv is not None else ""
    if shape_id in delays:
        style += "animation-delay:%.2fs;" % delays[shape_id]
        extra_class = " anim"
    else:
        extra_class = ""

    if tag == "pic":
        blip = element.find(".//" + _q("a", "blip"))
        rid = blip.get(_q("r", "embed")) if blip is not None else ""
        uri = pkg.data_uri(rels.get(rid, ("", "", False))[1]) if rid else ""
        if not uri:
            return ""
        return ('<div class="shape pic%s" style="%s">'
                '<img src="%s" style="width:100%%;height:100%%;object-fit:contain"></div>'
                % (extra_class, style, _attr(uri)))

    if tag == "graphicFrame":
        table = element.find(".//" + _q("a", "tbl"))
        if table is not None:
            rows = []
            for tr in table.findall(_q("a", "tr")):
                cells = []
                for tc in tr.findall(_q("a", "tc")):
                    body = tc.find(_q("a", "txBody"))
                    inner = _text_body_html(body, pkg, rels, 14.0, slide_links) if body is not None else ""
                    cells.append("<td>%s</td>" % inner)
                rows.append("<tr>%s</tr>" % "".join(cells))
            return ('<div class="shape table%s" style="%s"><table>%s</table></div>'
                    % (extra_class, style, "".join(rows)))
        return ""

    body = element.find(_q("p", "txBody"))
    if body is None:
        return ""
    ph_type, _ = _placeholder_key(element)
    default_pt = _DEFAULT_SIZES.get(ph_type, _DEFAULT_SIZES[""])
    inner = _text_body_html(body, pkg, rels, default_pt, slide_links)
    if not inner.strip():
        return ""
    anchor = "flex-start"
    body_pr = body.find(_q("a", "bodyPr"))
    if body_pr is not None and (body_pr.get("anchor") or "") == "ctr":
        anchor = "center"
    return ('<div class="shape text%s" style="%s;display:flex;flex-direction:column;'
            'justify-content:%s">%s</div>' % (extra_class, style, anchor, inner))


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def _slide_parts(pkg: _Package) -> tuple[list[str], tuple[float, float]]:
    pres = pkg.xml("ppt/presentation.xml")
    if pres is None:
        raise ValueError("不是有效的 PPTX（缺少 presentation.xml）")
    size = pres.find(_q("p", "sldSz"))
    width = _emu(size.get("cx")) if size is not None else 1280.0
    height = _emu(size.get("cy")) if size is not None else 720.0
    if width <= 0 or height <= 0:
        width, height = 1280.0, 720.0
    rels = pkg.rels("ppt/presentation.xml")
    parts: list[str] = []
    id_list = pres.find(_q("p", "sldIdLst"))
    if id_list is not None:
        for item in id_list.findall(_q("p", "sldId")):
            rid = item.get(_q("r", "id"))
            if rid and rid in rels:
                parts.append(rels[rid][1])
    if not parts:
        parts = sorted(n for n in pkg.names() if re.match(r"ppt/slides/slide\d+\.xml$", n))
    return parts, (width, height)


def build_deck_html(path: Path, title: str = "") -> str:
    """把 PPTX 渲染成一个自包含的 HTML 放映页。"""
    pkg = _Package(Path(path))
    try:
        parts, (stage_w, stage_h) = _slide_parts(pkg)
        if not parts:
            raise ValueError("这个 PPTX 里没有幻灯片")
        slide_links = {part: "slide-%d" % (i + 1) for i, part in enumerate(parts)}
        slides_html: list[str] = []
        notes_html: list[str] = []
        for index, part in enumerate(parts, start=1):
            root = pkg.xml(part)
            if root is None:
                continue
            rels = pkg.rels(part)
            layout_map = _layout_xfrm_map(pkg, part)
            delays = _timing_delays(root)
            tree = root.find(_q("p", "cSld") + "/" + _q("p", "spTree"))
            shapes = ""
            if tree is not None:
                shapes = "".join(
                    _shape_html(child, pkg, rels, slide_links, delays, layout_map)
                    for child in tree
                    if _local(child.tag) in ("sp", "pic", "graphicFrame", "grpSp")
                )
            transition = _transition_of(root)
            slides_html.append(
                '<section class="slide" id="slide-%d" data-transition="%s">%s</section>'
                % (index, transition or "none", shapes)
            )
            note = ""
            notes_part = ""
            for rtype, target, external in rels.values():
                if rtype == "notesSlide" and not external:
                    notes_part = target
            if notes_part:
                note_root = pkg.xml(notes_part)
                if note_root is not None:
                    texts = [node.text or "" for node in note_root.iter(_q("a", "t"))]
                    note = " ".join(t.strip() for t in texts if t.strip())
            notes_html.append('<div class="note" id="note-%d"><b>第 %d 页备注</b><p>%s</p></div>'
                              % (index, index, _esc(note)))
    finally:
        pkg.close()

    deck_title = title or Path(path).stem
    stage_w = round(stage_w, 1)
    stage_h = round(stage_h, 1)
    return _HTML_TEMPLATE % {
        "title": _esc(deck_title),
        "stage_w": stage_w,
        "stage_h": stage_h,
        "slides": "\n".join(slides_html),
        "notes": "\n".join(notes_html),
        "total": len(slides_html),
    }


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title>
<style>
  html, body { margin:0; height:100%%; overflow:hidden; background:#0d1014;
    font-family:"Microsoft YaHei UI","Microsoft YaHei","PingFang SC",sans-serif; }
  #stage { position:absolute; left:50%%; top:50%%; width:%(stage_w)spx; height:%(stage_h)spx;
    background:#fff; transform-origin:center center; overflow:hidden;
    box-shadow:0 18px 60px rgba(0,0,0,.45); }
  .slide { position:absolute; left:0; top:0; right:0; bottom:0; display:none;
    background:#fff; overflow:hidden; }
  .slide.active { display:block; }
  .slide.in-fade.active { animation:yslFade .45s ease both; }
  .slide.in-push.active { animation:yslPush .45s ease both; }
  .slide.in-wipe.active { animation:yslWipe .45s ease both; }
  .slide.in-cover.active { animation:yslCover .45s ease both; }
  .slide.in-split.active, .slide.in-zoom.active { animation:yslFade .45s ease both; }
  @keyframes yslFade { from { opacity:0 } to { opacity:1 } }
  @keyframes yslPush { from { transform:translateX(40px); opacity:.2 } to { transform:none; opacity:1 } }
  @keyframes yslWipe { from { clip-path:inset(0 0 0 100%%) } to { clip-path:inset(0 0 0 0) } }
  @keyframes yslCover { from { transform:translateY(30px); opacity:.3 } to { transform:none; opacity:1 } }
  @keyframes yslIn { from { opacity:0; transform:translateY(14px) } to { opacity:1; transform:none } }
  .shape { position:absolute; box-sizing:border-box; overflow:hidden; }
  .shape.anim { animation:yslIn .55s ease both; }
  .group { position:absolute; }
  .text .par { margin:0 0 .35em 0; line-height:1.35; color:#1f2328; }
  .text .bullet { display:inline-block; width:1.1em; color:#0b66d9; }
  .pic img { display:block; }
  .table table { border-collapse:collapse; width:100%%; font-size:14px; }
  .table td { border:1px solid #d0d7de; padding:6px 8px; vertical-align:top; }
  #hud { position:absolute; left:50%%; bottom:18px; transform:translateX(-50%%);
    display:flex; align-items:center; gap:10px; padding:8px 14px; border-radius:999px;
    background:rgba(15,20,28,.82); color:#e6edf3; font-size:13px; opacity:0;
    transition:opacity .35s ease; pointer-events:none; }
  #hud.show { opacity:1; pointer-events:auto; }
  #hud button { border:0; background:#23303f; color:#e6edf3; border-radius:8px;
    padding:4px 10px; cursor:pointer; font-size:13px; }
  #hud button:hover { background:#33465c; }
  #hint { position:absolute; right:18px; top:14px; color:rgba(255,255,255,.45);
    font-size:12px; }
  #notes { position:absolute; left:0; right:0; bottom:0; max-height:38%%; overflow:auto;
    background:rgba(10,14,20,.94); color:#cfd8e3; padding:14px 22px; display:none;
    font-size:13px; line-height:1.7; }
  #notes.show { display:block; }
  #notes .note { display:none; }
  #notes .note.active { display:block; }
  #notes b { color:#7fb2ff; }
  a { color:#0969da; }
</style>
</head>
<body>
<div id="stage">
%(slides)s
</div>
<div id="hud">
  <button id="prev">‹ 上一页</button>
  <span id="counter">1 / %(total)s</span>
  <button id="next">下一页 ›</button>
  <button id="notes-btn">备注 N</button>
</div>
<div id="hint">← → 翻页 · N 备注</div>
<div id="notes">
%(notes)s
</div>
<script>
(function () {
  var slides = document.querySelectorAll('.slide');
  var notes = document.querySelectorAll('#notes .note');
  var total = slides.length;
  var index = 0;
  var hud = document.getElementById('hud');
  var counter = document.getElementById('counter');
  var notesPanel = document.getElementById('notes');
  var hideTimer = null;

  function showHud() {
    hud.className = 'show';
    if (hideTimer) { clearTimeout(hideTimer); }
    hideTimer = setTimeout(function () { hud.className = ''; }, 2600);
  }

  function show(target) {
    if (target < 0) { target = 0; }
    if (target >= total) { target = total - 1; }
    if (target === index && slides[index].className.indexOf('active') >= 0) { return; }
    for (var i = 0; i < total; i++) {
      var s = slides[i];
      s.className = 'slide' + (s.getAttribute('data-transition')
        ? ' in-' + s.getAttribute('data-transition') : '');
    }
    index = target;
    var current = slides[index];
    var transition = current.getAttribute('data-transition');
    current.className = 'slide active' + (transition ? ' in-' + transition : '');
    // 重新触发入场动画
    var animated = current.querySelectorAll('.anim');
    for (var k = 0; k < animated.length; k++) {
      var el = animated[k];
      var delay = el.style.animationDelay;
      el.style.animation = 'none';
      el.style.opacity = '0';
      /* 强制回流后再播放 */
      void el.offsetWidth;
      el.style.animation = '';
      el.style.animationDelay = delay;
      el.style.opacity = '';
    }
    for (var n = 0; n < notes.length; n++) { notes[n].className = 'note'; }
    if (notes[index]) { notes[index].className = 'note active'; }
    counter.textContent = (index + 1) + ' / ' + total;
    showHud();
  }

  function next() { show(index + 1); }
  function prev() { show(index - 1); }

  function fit() {
    var stage = document.getElementById('stage');
    var w = window.innerWidth, h = window.innerHeight;
    var scale = Math.min(w / %(stage_w)s, h / %(stage_h)s);
    stage.style.transform = 'translate(-50%%, -50%%) scale(' + scale + ')';
  }

  document.addEventListener('keydown', function (e) {
    var key = e.keyCode;
    if (key === 39 || key === 34 || key === 32) { next(); e.preventDefault(); }
    else if (key === 37 || key === 33) { prev(); e.preventDefault(); }
    else if (key === 36) { show(0); }
    else if (key === 35) { show(total - 1); }
    else if (key === 78) { notesPanel.className = notesPanel.className ? '' : 'show'; }
  }, false);

  document.getElementById('next').onclick = function (e) { e.stopPropagation(); next(); };
  document.getElementById('prev').onclick = function (e) { e.stopPropagation(); prev(); };
  document.getElementById('notes-btn').onclick = function (e) {
    e.stopPropagation();
    notesPanel.className = notesPanel.className ? '' : 'show';
  };

  document.getElementById('stage').onclick = function (e) {
    var node = e.target || e.srcElement;
    while (node && node !== document.body) {
      var tag = (node.tagName || '').toLowerCase();
      if (tag === 'a' || tag === 'button') { return; }
      node = node.parentNode;
    }
    var href = null;
    var link = e.target;
    showHud();
    if (e.clientX > window.innerWidth * 0.62) { next(); } else if (e.clientX < window.innerWidth * 0.38) { prev(); }
  };

  window.addEventListener('resize', fit, false);
  window.addEventListener('load', fit, false);
  fit();
  show(0);
  showHud();
})();
</script>
</body>
</html>
"""


def read_slides(path: Path, opts=None):
    """把 PPTX 读成文档模型之外的专用渲染结果（供打包流程调用）。"""
    return build_deck_html(Path(path))


def register() -> None:
    from .base import direct

    def pptx_to_html(src: Path, dst: Path, opts) -> None:
        dst.write_text(build_deck_html(src), encoding="utf-8", newline="\n")

    direct("pptx", "html", pptx_to_html, label="PPTX -> 可放映网页")
