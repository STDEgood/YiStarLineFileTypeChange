"""文件格式清单。

每个格式由一个 :class:`Format` 描述。``kind`` 决定它进入哪条转换链：

* ``doc``     文档类，统一转换成 :class:`yslconvert.model.Doc` 中间模型
* ``table``   表格类，统一转换成 :class:`yslconvert.model.Dataset`
* ``image``   位图类，交给 Pillow 处理
* ``data``    结构化数据（JSON / YAML / TOML / XML / INI）
* ``archive`` 压缩包
* ``media``   音视频，仅在检测到 ffmpeg 时可用
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

#: 大类显示名，用于命令行分组与图形界面分类
FAMILY_NAMES = {
    "doc": "文档",
    "table": "表格",
    "image": "图片",
    "data": "数据",
    "code": "源代码",
    "package": "安装包",
    "database": "数据库",
    "subtitle": "字幕",
    "pim": "日历联系人",
    "archive": "压缩包",
    "media": "音视频",
}


@dataclass(frozen=True)
class Format:
    """单个文件格式的描述。"""

    ext: str
    name: str
    family: str
    kind: str
    note: str = ""
    aliases: tuple[str, ...] = ()
    mime: str = "application/octet-stream"

    @property
    def label(self) -> str:
        return f"{self.name} (.{self.ext})"

    @property
    def family_name(self) -> str:
        return FAMILY_NAMES.get(self.family, self.family)


# (扩展名, 名称, 大类, 内部模型, 说明, 别名)
_SPECS: tuple[tuple[str, str, str, str, str, tuple[str, ...]], ...] = (
    # ---------------- 文档 ----------------
    ("txt", "纯文本", "doc", "doc", "无格式纯文本", ("text", "log", "nfo", "asc")),
    ("md", "Markdown", "doc", "doc", "轻量标记语言", ("markdown", "mdown", "mkd")),
    ("html", "网页", "doc", "doc", "HTML 文档（含表格）", ("htm", "xhtml")),
    ("docx", "Word 文档", "doc", "doc", "Office Open XML 文档"),
    ("pdf", "PDF 文档", "doc", "doc", "便携式文档格式"),
    ("rtf", "RTF 富文本", "doc", "doc", "通用富文本（仅支持输出）"),
    ("epub", "EPUB 电子书", "doc", "doc", "电子书标准格式"),
    ("pptx", "PowerPoint 演示文稿", "doc", "doc", "幻灯片（转 EXE/APK 保留图片、超链接、动画）"),
    # ---------------- 表格 ----------------
    ("csv", "CSV 表格", "table", "table", "逗号分隔值"),
    ("tsv", "TSV 表格", "table", "table", "制表符分隔值", ("tab",)),
    ("xlsx", "Excel 工作簿", "table", "table", "支持多工作表"),
    # ---------------- 图片 ----------------
    ("png", "PNG 图片", "image", "image", "支持透明通道"),
    ("jpg", "JPEG 图片", "image", "image", "有损压缩位图", ("jpeg", "jpe", "jfif")),
    ("webp", "WebP 图片", "image", "image", "谷歌推出的现代图片格式"),
    ("bmp", "BMP 位图", "image", "image", "无压缩位图"),
    ("gif", "GIF 图片", "image", "image", "支持简单动画"),
    ("tif", "TIFF 图片", "image", "image", "印刷与扫描常用", ("tiff",)),
    ("ico", "ICO 图标", "image", "image", "Windows 图标"),
    ("ppm", "PPM 图片", "image", "image", "可移植像素图", ("pnm", "pgm", "pbm")),
    ("tga", "TGA 图片", "image", "image", "Targa 位图"),
    ("jp2", "JPEG 2000 图片", "image", "image", "JPEG 2000", ("j2k", "jpx")),
    ("avif", "AVIF 图片", "image", "image", "新一代高压缩图片"),
    ("psd", "PSD 图片", "image", "image", "Photoshop 源文件（仅支持读取）"),
    # ---------------- 数据 ----------------
    ("json", "JSON 数据", "data", "data", "JavaScript 对象表示法"),
    ("yaml", "YAML 数据", "data", "data", "易读的配置语言", ("yml",)),
    ("toml", "TOML 数据", "data", "data", "现代配置文件格式"),
    ("xml", "XML 数据", "data", "data", "可扩展标记语言"),
    ("ini", "INI 配置", "data", "data", "传统键值配置", ("cfg", "conf")),
    # ---------------- 压缩包 ----------------
    ("zip", "ZIP 压缩包", "archive", "archive", "通用压缩格式"),
    ("tar", "TAR 打包文件", "archive", "archive", "仅打包不压缩"),
    ("tar.gz", "TAR.GZ 压缩包", "archive", "archive", "gzip 压缩的 tar", ("tgz",)),
    ("gz", "GZIP 压缩文件", "archive", "archive", "单文件 gzip 压缩"),
    ("bz2", "BZIP2 压缩文件", "archive", "archive", "单文件 bzip2 压缩"),
    ("xz", "XZ 压缩文件", "archive", "archive", "单文件 xz 压缩"),
    # ---------------- 音视频（需 ffmpeg） ----------------
    ("mp3", "MP3 音频", "media", "media", "常见有损音频"),
    ("wav", "WAV 音频", "media", "media", "无损 PCM 音频"),
    ("m4a", "M4A 音频", "media", "media", "AAC 音频"),
    ("aac", "AAC 音频", "media", "media", "高级音频编码"),
    ("flac", "FLAC 音频", "media", "media", "无损压缩音频"),
    ("ogg", "OGG 音频", "media", "media", "Ogg Vorbis 音频"),
    ("opus", "Opus 音频", "media", "media", "低延迟音频"),
    ("wma", "WMA 音频", "media", "media", "Windows Media 音频"),
    ("mp4", "MP4 视频", "media", "media", "常见视频容器"),
    ("mkv", "MKV 视频", "media", "media", "Matroska 容器"),
    ("avi", "AVI 视频", "media", "media", "经典视频容器"),
    ("mov", "MOV 视频", "media", "media", "QuickTime 容器"),
    ("webm", "WebM 视频", "media", "media", "网页视频格式"),
    ("wmv", "WMV 视频", "media", "media", "Windows Media 视频"),
    ("flv", "FLV 视频", "media", "media", "Flash 视频"),
    # ---------------- 源代码 ----------------
    ("py", "Python 源码", "code", "code", "Python 脚本", ("pyw", "pyi")),
    ("java", "Java 源码", "code", "code", "Java 类文件"),
    ("c", "C 源码", "code", "code", "C 语言源文件"),
    ("cpp", "C++ 源码", "code", "code", "C++ 源文件", ("cc", "cxx", "c++")),
    ("h", "C 头文件", "code", "code", "C 语言头文件"),
    ("hpp", "C++ 头文件", "code", "code", "C++ 头文件", ("hxx", "hh")),
    ("cs", "C# 源码", "code", "code", "C Sharp 源文件"),
    ("js", "JavaScript", "code", "code", "前端脚本", ("mjs", "cjs")),
    ("ts", "TypeScript", "code", "code", "带类型的 JavaScript", ("mts", "cts")),
    ("go", "Go 源码", "code", "code", "Golang 源文件"),
    ("rs", "Rust 源码", "code", "code", "Rust 源文件"),
    ("php", "PHP 源码", "code", "code", "PHP 脚本"),
    ("rb", "Ruby 源码", "code", "code", "Ruby 脚本"),
    ("kt", "Kotlin 源码", "code", "code", "Kotlin 源文件", ("kts",)),
    ("swift", "Swift 源码", "code", "code", "Swift 源文件"),
    ("sql", "SQL 脚本", "code", "code", "数据库查询脚本"),
    ("sh", "Shell 脚本", "code", "code", "Bash / Shell", ("bash", "zsh")),
    ("ps1", "PowerShell", "code", "code", "Windows PowerShell 脚本"),
    ("lua", "Lua 源码", "code", "code", "Lua 脚本"),
    ("scala", "Scala 源码", "code", "code", "Scala 源文件"),
    ("vb", "Visual Basic", "code", "code", "VB.NET 源文件", ("vbs",)),
    ("dart", "Dart 源码", "code", "code", "Flutter 开发语言"),
    # ---------------- 安装包 / 可执行文件 ----------------
    ("exe", "Windows 程序", "package", "package", "免安装程序（可与 APK 工程一次互转）"),
    ("dll", "Windows 动态库", "package", "package", "PE 动态链接库", ("sys", "ocx")),
    ("apk", "Android 安装包", "package", "package", "Android 应用"),
    ("ipa", "iOS 安装包", "package", "package", "iPhone 应用"),
    ("aab", "Android App Bundle", "package", "package", "Google Play 发布包"),
    ("jar", "Java 归档包", "package", "package", "Java 应用包"),
    ("apkproj", "Android 工程包", "package", "package", "Gradle 工程，可构建 APK，也可一次转回 EXE"),
    ("ipaproj", "iOS 工程包", "package", "package", "含 Xcode 源码，在 macOS 上构建 IPA"),
    # ---------------- 数据库 ----------------
    ("sqlite", "SQLite 数据库", "database", "database", "嵌入式数据库", ("sqlite3", "db")),
    # ---------------- 字幕 ----------------
    ("srt", "SRT 字幕", "subtitle", "subtitle", "最常见的字幕格式"),
    ("vtt", "WebVTT 字幕", "subtitle", "subtitle", "网页视频字幕"),
    ("ass", "ASS 字幕", "subtitle", "subtitle", "带样式的字幕", ("ssa",)),
    # ---------------- 日历 / 联系人 ----------------
    ("ics", "iCalendar 日历", "pim", "pim", "日历事件", ("ical",)),
    ("vcf", "vCard 联系人", "pim", "pim", "电子名片", ("vcard",)),
)

#: 大类展示顺序
FAMILY_ORDER = (
    "doc", "table", "image", "data", "code", "package", "database",
    "subtitle", "pim", "archive", "media",
)

FORMATS: dict[str, Format] = {}
ALIASES: dict[str, str] = {}


def _build() -> None:
    for entry in _SPECS:
        ext, name, family, kind, note = entry[:5]
        aliases = tuple(entry[5]) if len(entry) > 5 else ()
        # gifv 只是别名，不单独登记
        if ext in FORMATS:
            continue
        fmt = Format(ext=ext, name=name, family=family, kind=kind, note=note, aliases=aliases)
        FORMATS[ext] = fmt
        for alias in aliases:
            ALIASES.setdefault(alias, ext)


_build()


def normalize(ext: str) -> str:
    """把 ``.JPG`` / ``jpeg`` / ``tar.gz`` 之类的写法规范成登记过的扩展名。"""
    text = (ext or "").strip().lower()
    while text.startswith("."):
        text = text[1:]
    if not text:
        return ""
    if text in FORMATS:
        return text
    if text in ALIASES:
        return ALIASES[text]
    # 处理 a.b.c 形式的复合扩展名
    parts = text.split(".")
    for i in range(1, len(parts)):
        candidate = ".".join(parts[i:])
        if candidate in FORMATS:
            return candidate
        if candidate in ALIASES:
            return ALIASES[candidate]
    return text


def get(ext: str) -> Format | None:
    """按扩展名取格式描述，不认识返回 ``None``。"""
    return FORMATS.get(normalize(ext))


def ext_of(path: "os.PathLike[str] | str") -> str:
    """从文件名推断规范扩展名，识别 ``.tar.gz`` 这种双扩展名。"""
    name = os.path.basename(str(path)).lower()
    for compound in ("tar.gz",):
        if name.endswith("." + compound):
            return compound
    _, ext = os.path.splitext(name)
    return normalize(ext.lstrip("."))


def all_exts() -> list[str]:
    return sorted(FORMATS)


def family_of(ext: str) -> str:
    fmt = get(ext)
    return fmt.family if fmt else "other"


def describe(ext: str) -> str:
    fmt = get(ext)
    if not fmt:
        return f"未登记的格式 .{ext}"
    return f"{fmt.name} (.{fmt.ext})｜{fmt.family_name}｜{fmt.note or '—'}"
