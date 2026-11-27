"""扩展格式测试：源代码、安装包、数据库、字幕、日历联系人。"""

from __future__ import annotations

import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yslconvert import formats, runner  # noqa: E402
from yslconvert.converters import binaries, code as code_mod, packaging, subtitles  # noqa: E402
from yslconvert.registry import Options  # noqa: E402

PY_SOURCE = '''"""示例模块：演示结构提取。"""

import os
import sys
from pathlib import Path


def greet(name: str, times: int = 1) -> str:
    """按次数打招呼。"""
    return "hi " * times + name


class UserService:
    """用户服务。"""

    def __init__(self, root):
        self.root = root

    def find(self, user_id: int) -> dict:
        """查找用户。"""
        return {}

    def delete(self, user_id):
        pass
'''

JAVA_SOURCE = '''package demo;

/** 演示类 */
public class Greeter {
    // 打招呼
    public String greet(String name) {
        return "hi " + name;
    }

    private int count() {
        return 0;
    }
}
'''

SRT_SOURCE = """1
00:00:01,000 --> 00:00:03,500
第一句字幕

2
00:00:04,000 --> 00:00:06,000
第二句字幕，带标点。

"""

ICS_SOURCE = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Test//CN
BEGIN:VEVENT
UID:1@test
SUMMARY:项目周会
DTSTART:20240315T090000Z
DTEND:20240315T100000Z
LOCATION:3 楼会议室
DESCRIPTION:讨论进度
END:VEVENT
BEGIN:VEVENT
UID:2@test
SUMMARY:评审
DTSTART:20240316T140000Z
END:VEVENT
END:VCALENDAR
"""

VCF_SOURCE = """BEGIN:VCARD
VERSION:3.0
FN:张三
ORG:研发中心
TITLE:工程师
TEL;TYPE=CELL:13800000000
EMAIL:zhangsan@example.com
END:VCARD
BEGIN:VCARD
VERSION:3.0
FN:李四
ORG:市场部
TEL;TYPE=WORK:010-12345678
END:VCARD
"""


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, name: str, text: str) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def convert(self, src: Path, to: str, **kwargs) -> Path:
        result = runner.convert(
            src, target=self.tmp / f"out_{src.stem}.{to}", to=to,
            options=Options(overwrite=True, **kwargs),
        )
        self.assertTrue(result.ok)
        self.assertTrue(result.target.exists())
        self.assertGreater(result.target_size, 0)
        return result.target


# --------------------------------------------------------------------------
# 源代码
# --------------------------------------------------------------------------
class CodeTests(TempCase):
    def test_highlight_colors(self) -> None:
        runs = code_mod.highlight_runs("def f(x):\n    return 'a'  # 注释\n", "py")
        colors = {run.color for run in runs if run.color}
        self.assertTrue(colors, "高亮没有产生任何颜色")
        self.assertIn(code_mod.CODE_COLORS["keyword"], colors)
        self.assertIn(code_mod.CODE_COLORS["string"], colors)
        self.assertIn(code_mod.CODE_COLORS["comment"], colors)
        self.assertEqual("".join(r.text for r in runs), "def f(x):\n    return 'a'  # 注释\n")

    def test_python_to_markdown_keeps_code(self) -> None:
        src = self.write("demo.py", PY_SOURCE)
        md = self.convert(src, "md")
        text = md.read_text(encoding="utf-8")
        self.assertIn("```py", text)
        self.assertIn("def greet", text)

    def test_python_to_pdf_and_html(self) -> None:
        src = self.write("demo.py", PY_SOURCE)
        self.convert(src, "pdf")
        html = self.convert(src, "html").read_text(encoding="utf-8")
        self.assertIn('style="color:', html)

    def test_python_structure(self) -> None:
        unit = code_mod.parse_unit(PY_SOURCE, "py")
        self.assertIn("示例模块", unit.module_doc)
        self.assertEqual(unit.funcs[0].name, "greet")
        self.assertEqual(unit.funcs[0].params, ["name", "times"])
        self.assertEqual(unit.funcs[0].returns, "str")
        self.assertEqual(unit.types[0].name, "UserService")
        self.assertEqual([m.name for m in unit.types[0].methods], ["__init__", "find", "delete"])

    def test_python_to_java_skeleton(self) -> None:
        src = self.write("demo.py", PY_SOURCE)
        java = self.convert(src, "java").read_text(encoding="utf-8")
        self.assertIn("public class ConvertedModule", java)
        self.assertIn("greet(", java)
        self.assertIn("UserService", java)
        self.assertIn("TODO", java)

    def test_java_to_python_skeleton(self) -> None:
        src = self.write("Greeter.java", JAVA_SOURCE)
        py = self.convert(src, "py").read_text(encoding="utf-8")
        self.assertIn("def greet(", py)
        self.assertIn("class Greeter", py)

    def test_python_normalize(self) -> None:
        messy = "x=1\ny  =  2\n\n\n\n\nz=x+y\n"
        src = self.write("messy.py", messy)
        out = self.convert(src, "py").read_text(encoding="utf-8")
        self.assertIn("x = 1", out)
        self.assertNotIn("\n\n\n", out)

    def test_unsupported_target_comment_skeleton(self) -> None:
        src = self.write("demo.py", PY_SOURCE)
        go = self.convert(src, "go").read_text(encoding="utf-8")
        self.assertIn("//", go)
        self.assertIn("greet", go)

    def test_all_code_languages_registered(self) -> None:
        for ext in ("py", "java", "c", "cpp", "cs", "js", "ts", "go", "rs", "php"):
            self.assertIn(ext, code_mod.LANG_INFO)
            self.assertTrue(runner.registry.can_convert(ext, "pdf"), ext)
            self.assertTrue(runner.registry.can_convert(ext, "docx"), ext)


# --------------------------------------------------------------------------
# 安装包
# --------------------------------------------------------------------------
def build_axml(elements: list[tuple[str, list[tuple[str, object]]]]) -> bytes:
    """构造最小的二进制 AndroidManifest.xml，用于验证 AXML 解析器。"""
    strings: list[str] = []
    for name, attrs in elements:
        if name not in strings:
            strings.append(name)
        for key, value in attrs:
            if key not in strings:
                strings.append(key)
            if isinstance(value, str) and value not in strings:
                strings.append(value)

    def index(value: str) -> int:
        return strings.index(value)

    pool_data = bytearray()
    offsets: list[int] = []
    for text in strings:
        offsets.append(len(pool_data))
        encoded = text.encode("utf-8")
        pool_data += bytes([len(text), len(encoded)]) + encoded + b"\x00"
    while len(pool_data) % 4:
        pool_data += b"\x00"
    pool_header = 28 + 4 * len(strings)
    pool_size = pool_header + len(pool_data)
    pool = struct.pack(
        "<HHIIIIII", 0x0001, 28, pool_size, len(strings), 0, 0x100, pool_header, 0
    )
    pool += b"".join(struct.pack("<I", offset) for offset in offsets) + bytes(pool_data)

    chunks = bytearray()
    for name, attrs in elements:
        size = 36 + 20 * len(attrs)
        chunk = struct.pack("<HHI", 0x0102, 16, size)
        chunk += struct.pack("<II", 1, 0xFFFFFFFF)
        chunk += struct.pack("<II", 0xFFFFFFFF, index(name))
        chunk += struct.pack("<HHHHHH", 20, 20, len(attrs), 0, 0, 0)
        for key, value in attrs:
            if isinstance(value, int):
                typed = struct.pack("<HBBI", 8, 0, 0x10, value)
                raw = 0xFFFFFFFF
            else:
                typed = struct.pack("<HBBI", 8, 0, 0x03, index(str(value)))
                raw = index(str(value))
            chunk += struct.pack("<III", 0xFFFFFFFF, index(key), raw) + typed
        chunks += chunk
        chunks += struct.pack("<HHI", 0x0103, 16, 24) + struct.pack("<IIII", 1, 0xFFFFFFFF, 0xFFFFFFFF, index(name))
    body = bytes(pool) + bytes(chunks)
    return struct.pack("<HHI", 0x0003, 8, 8 + len(body)) + body


class PackageTests(TempCase):
    def test_axml_roundtrip(self) -> None:
        data = build_axml([
            ("manifest", [("package", "com.demo.app"), ("versionName", "1.2.3"), ("versionCode", 42)]),
            ("uses-sdk", [("minSdkVersion", 21)]),
            ("uses-permission", [("name", "android.permission.INTERNET")]),
        ])
        events = binaries.parse_axml(data)
        self.assertEqual(events[0]["tag"], "manifest")
        self.assertEqual(events[0]["attrs"]["package"], "com.demo.app")
        self.assertEqual(events[0]["attrs"]["versionName"], "1.2.3")
        self.assertEqual(events[0]["attrs"]["versionCode"], "42")
        self.assertEqual(events[2]["attrs"]["name"], "android.permission.INTERNET")

    def test_apk_report(self) -> None:
        manifest = build_axml([
            ("manifest", [("package", "com.demo.app"), ("versionName", "2.0.0"), ("versionCode", 7)]),
            ("uses-sdk", [("minSdkVersion", 24), ("targetSdkVersion", 34)]),
            ("uses-permission", [("name", "android.permission.CAMERA")]),
        ])
        apk = self.tmp / "demo.apk"
        with zipfile.ZipFile(apk, "w") as archive:
            archive.writestr("AndroidManifest.xml", manifest)
            archive.writestr("classes.dex", b"dex\n035\x00")
            archive.writestr("res/layout/main.xml", b"<x/>")
            archive.writestr("lib/arm64-v8a/libdemo.so", b"\x7fELF")
            archive.writestr("META-INF/CERT.RSA", b"\x30\x82")
        info = binaries.parse_apk(apk)
        self.assertEqual(info["package"], "com.demo.app")
        self.assertEqual(info["versionName"], "2.0.0")
        self.assertIn("android.permission.CAMERA", info["权限"])
        self.assertEqual(info["DEX 文件数"], 1)
        self.assertEqual(info["原生库架构"], ["arm64-v8a"])

        md = self.convert(apk, "md").read_text(encoding="utf-8")
        self.assertIn("com.demo.app", md)
        data = json.loads(self.convert(apk, "json").read_text(encoding="utf-8"))
        self.assertEqual(data["package"], "com.demo.app")

    def test_apk_to_zip(self) -> None:
        apk = self.tmp / "plain.apk"
        with zipfile.ZipFile(apk, "w") as archive:
            archive.writestr("AndroidManifest.xml", b"<manifest package='a.b'/>")
            archive.writestr("classes.dex", b"dex")
        target = self.convert(apk, "zip")
        with zipfile.ZipFile(target) as archive:
            self.assertIn("classes.dex", archive.namelist())

    def test_ipa_report(self) -> None:
        import plistlib

        plist = {
            "CFBundleIdentifier": "com.demo.ios",
            "CFBundleShortVersionString": "3.1.0",
            "CFBundleVersion": "301",
            "MinimumOSVersion": "13.0",
            "CFBundleExecutable": "Demo",
            "UIDeviceFamily": [1, 2],
        }
        ipa = self.tmp / "demo.ipa"
        with zipfile.ZipFile(ipa, "w") as archive:
            archive.writestr("Payload/Demo.app/Info.plist", plistlib.dumps(plist))
            archive.writestr("Payload/Demo.app/Demo", b"\xcf\xfa\xed\xfe")
        info = binaries.parse_ipa(ipa)
        self.assertEqual(info["应用标识"], "com.demo.ios")
        self.assertEqual(info["支持设备"], "iPhone、iPad")
        md = self.convert(ipa, "md").read_text(encoding="utf-8")
        self.assertIn("com.demo.ios", md)

    def test_jar_report(self) -> None:
        jar = self.tmp / "app.jar"
        with zipfile.ZipFile(jar, "w") as archive:
            archive.writestr(
                "META-INF/MANIFEST.MF",
                "Manifest-Version: 1.0\r\nMain-Class: com.demo.Main\r\nImplementation-Version: 1.5\r\n\r\n",
            )
            archive.writestr("com/demo/Main.class", b"\xca\xfe\xba\xbe")
        info = binaries.parse_jar(jar)
        self.assertEqual(info["主类"], "com.demo.Main")
        self.assertEqual(info["类文件数"], 1)

    def test_real_exe_if_available(self) -> None:
        candidates = [Path(r"C:\Windows\System32\where.exe"), Path(r"C:\Windows\System32\notepad.exe")]
        target = next((p for p in candidates if p.exists()), None)
        if target is None:
            self.skipTest("系统里没有可用于测试的 exe")
        info = binaries.parse_pe(target)
        self.assertIn("PE", info["PE 格式"])
        self.assertTrue(info["目标架构"])
        self.assertGreater(info["节区数量"], 0)


# --------------------------------------------------------------------------
# 数据库
# --------------------------------------------------------------------------
class DatabaseTests(TempCase):
    def test_sqlite_to_xlsx_and_back(self) -> None:
        import sqlite3

        db = self.tmp / "demo.sqlite"
        connection = sqlite3.connect(str(db))
        connection.execute("CREATE TABLE users (id INTEGER, name TEXT, score REAL)")
        connection.executemany(
            "INSERT INTO users VALUES (?, ?, ?)",
            [(1, "张三", 91.5), (2, "李四", 88.0)],
        )
        connection.commit()
        connection.close()

        xlsx = self.convert(db, "xlsx")
        from openpyxl import load_workbook

        sheet = load_workbook(str(xlsx)).active
        self.assertEqual(sheet.title, "users")
        self.assertEqual(sheet["B2"].value, "张三")

        csv_path = self.convert(db, "csv")
        text = csv_path.read_text(encoding="utf-8-sig")
        self.assertIn("张三", text)

        target = self.tmp / "out_db.sqlite"
        result = runner.convert(
            db, target=target, to="sqlite", options=Options(overwrite=True),
        )
        self.assertTrue(result.ok)
        connection = sqlite3.connect(str(target))
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")]
        connection.close()
        self.assertIn("users", tables)

    def test_csv_to_sqlite(self) -> None:
        import sqlite3

        csv_path = self.write("data.csv", "姓名,分数\n张三,90\n李四,85\n")
        db = self.convert(csv_path, "sqlite")
        connection = sqlite3.connect(str(db))
        rows = connection.execute("SELECT * FROM data").fetchall()
        connection.close()
        self.assertEqual(rows[0][0], "张三")
        self.assertEqual(rows[1][1], 85)


# --------------------------------------------------------------------------
# 字幕
# --------------------------------------------------------------------------
class SubtitleTests(TempCase):
    def test_srt_parse(self) -> None:
        cues = subtitles.parse_srt(SRT_SOURCE)
        self.assertEqual(len(cues), 2)
        self.assertAlmostEqual(cues[0].start, 1.0, places=3)
        self.assertEqual(cues[0].text, "第一句字幕")
        self.assertEqual(cues[1].text, "第二句字幕，带标点。")

    def test_srt_to_vtt_and_ass(self) -> None:
        src = self.write("demo.srt", SRT_SOURCE)
        vtt = self.convert(src, "vtt").read_text(encoding="utf-8")
        self.assertTrue(vtt.startswith("WEBVTT"))
        self.assertIn("00:00:01.000 --> 00:00:03.500", vtt)
        ass = self.convert(src, "ass").read_text(encoding="utf-8")
        self.assertIn("[Events]", ass)
        self.assertIn("Dialogue:", ass)
        back = self.convert(self.tmp / "out_demo.ass", "srt").read_text(encoding="utf-8")
        self.assertIn("第一句字幕", back)

    def test_srt_to_documents(self) -> None:
        src = self.write("demo.srt", SRT_SOURCE)
        md = self.convert(src, "md").read_text(encoding="utf-8")
        self.assertIn("第一句字幕", md)
        self.assertIn("00:00:01", md)
        self.convert(src, "docx")
        self.convert(src, "pdf")

    def test_srt_to_docx(self) -> None:
        src = self.write("demo.srt", SRT_SOURCE)
        target = self.convert(src, "docx")
        from docx import Document

        text = "\n".join(p.text for p in Document(str(target)).paragraphs)
        self.assertIn("第二句字幕", text)


# --------------------------------------------------------------------------
# 日历 / 联系人
# --------------------------------------------------------------------------
class PimTests(TempCase):
    def test_ics_to_documents(self) -> None:
        src = self.write("demo.ics", ICS_SOURCE)
        events = __import__("yslconvert.converters.pim", fromlist=["parse_ics"]).parse_ics(ICS_SOURCE)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["标题"], "项目周会")
        md = self.convert(src, "md").read_text(encoding="utf-8")
        self.assertIn("项目周会", md)
        data = json.loads(self.convert(src, "json").read_text(encoding="utf-8"))
        self.assertEqual(data[1]["标题"], "评审")

    def test_vcf_to_csv(self) -> None:
        src = self.write("demo.vcf", VCF_SOURCE)
        csv_path = self.convert(src, "csv")
        text = csv_path.read_text(encoding="utf-8-sig")
        self.assertIn("张三", text)
        self.assertIn("13800000000", text)

    def test_vcf_to_docx(self) -> None:
        src = self.write("demo.vcf", VCF_SOURCE)
        target = self.convert(src, "docx")
        from docx import Document

        document = Document(str(target))
        self.assertEqual(document.tables[0].cell(0, 0).text, "姓名")


# --------------------------------------------------------------------------
# 打包
# --------------------------------------------------------------------------
class PackagingTests(TempCase):
    def _png(self) -> Path:
        from PIL import Image

        path = self.tmp / "cover.png"
        Image.new("RGB", (60, 40), (30, 120, 220)).save(path)
        return path

    def test_image_to_android_project(self) -> None:
        project = self.convert(self._png(), "apkproj")
        with zipfile.ZipFile(project) as archive:
            names = archive.namelist()
            index = next(n for n in names if n.endswith("assets/index.html"))
            page = archive.read(index).decode("utf-8")
        self.assertTrue(any(n.endswith("AndroidManifest.xml") for n in names))
        self.assertTrue(any(n.endswith("MainActivity.java") for n in names))
        self.assertTrue(any(n.endswith("app/build.gradle") for n in names))
        self.assertIn("data:image/png;base64,", page)

    def test_markdown_to_ios_project(self) -> None:
        src = self.write("doc.md", "# 标题\n\n这是正文内容。\n")
        bundle = self.convert(src, "ipaproj")
        with zipfile.ZipFile(bundle) as archive:
            names = archive.namelist()
            page = archive.read(
                next(n for n in names if n.endswith("WebContent/index.html"))
            ).decode("utf-8")
        self.assertTrue(any(n.endswith("AppDelegate.swift") for n in names))
        self.assertTrue(any(n.endswith("Info.plist") for n in names))
        self.assertIn("这是正文内容", page)

    def test_html_assets_are_inlined(self) -> None:
        from PIL import Image

        Image.new("RGB", (20, 20), "green").save(self.tmp / "logo.png")
        page = self.tmp / "page.html"
        page.write_text(
            '<!DOCTYPE html><html><head><meta charset="utf-8"></head>'
            '<body><h1>Hi</h1><img src="logo.png"></body></html>',
            encoding="utf-8",
        )
        project = self.convert(page, "apkproj")
        with zipfile.ZipFile(project) as archive:
            html = archive.read(
                next(n for n in archive.namelist() if n.endswith("assets/index.html"))
            ).decode("utf-8")
        self.assertIn("data:image/png;base64,", html)
        self.assertNotIn('src="logo.png"', html)

    @unittest.skipUnless(packaging.find_csc(), "系统里没有 csc.exe，跳过 EXE 编译测试")
    def test_markdown_to_exe(self) -> None:
        src = self.write("doc.md", "# 打包测试\n\n这是要被塞进 exe 的内容。\n")
        exe = self.convert(src, "exe")
        data = exe.read_bytes()
        self.assertTrue(data.startswith(b"MZ"), "不是有效的 PE 文件")
        self.assertGreater(len(data), 3000)

    @unittest.skipUnless(packaging.find_csc(), "系统里没有 csc.exe，跳过 EXE 编译测试")
    def test_image_to_exe(self) -> None:
        exe = self.convert(self._png(), "exe")
        self.assertTrue(exe.read_bytes().startswith(b"MZ"))

    def test_project_packages_convert_to_zip(self) -> None:
        project = self.convert(self._png(), "apkproj")
        plain = self.convert(project, "zip")
        with zipfile.ZipFile(plain) as archive:
            self.assertGreater(len(archive.namelist()), 3)


# --------------------------------------------------------------------------
# 汇总
# --------------------------------------------------------------------------
class CoverageTests(unittest.TestCase):
    def test_families_present(self) -> None:
        grouped = runner.formats_by_family()
        for family in ("doc", "table", "image", "data", "code", "package",
                       "database", "subtitle", "pim", "archive"):
            self.assertIn(family, grouped, family)

    def test_requested_formats(self) -> None:
        requested = ["html", "pptx", "docx", "md", "xlsx", "py", "java", "c", "cpp",
                     "cs", "jpg", "txt", "png", "exe", "apk", "ipa"]
        for ext in requested:
            self.assertIsNotNone(formats.get(ext), f"缺少格式 {ext}")
            self.assertTrue(runner.supported_targets(ext), f"{ext} 没有目标格式")

    def test_every_source_has_targets(self) -> None:
        has_ffmpeg = runner.registry.can_convert("mp3", "wav")
        lacking = [
            ext for ext in formats.all_exts()
            if not runner.supported_targets(ext)
            and not (formats.family_of(ext) == "media" and not has_ffmpeg)
        ]
        self.assertEqual(lacking, [], f"这些格式没有任何转换目标: {lacking}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
