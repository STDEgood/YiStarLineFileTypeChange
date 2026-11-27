"""转换链集成测试：文档、表格、数据、图片、压缩包、命令行。"""

from __future__ import annotations

import csv
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yslconvert import cli, formats, runner  # noqa: E402
from yslconvert.converters import pdffmt  # noqa: E402
from yslconvert.registry import Options  # noqa: E402

MARKDOWN = """# 测试文档

这是一段 **加粗**、*斜体* 和 `代码` 混排的中文段落。

## 列表

- 第一项
- 第二项
  - 子项

1. 步骤一
2. 步骤二

## 表格

| 名称 | 数量 | 备注 |
| --- | --- | --- |
| 苹果 | 12 | 新鲜 |
| 香蕉 | 7 | 进口 |

```python
def add(a, b):
    return a + b
```

> 引用一句话。

---

结尾段落。
"""


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def make_md(self, name: str = "demo.md", text: str = MARKDOWN) -> Path:
        path = self.tmp / name
        path.write_text(text, encoding="utf-8")
        return path

    def convert(self, src: Path, to: str, **kwargs) -> runner.Result:
        out = self.tmp / "out"
        out.mkdir(exist_ok=True)
        result = runner.convert(src, target=out / f"{src.stem}.{to}", to=to,
                                options=Options(overwrite=True, **kwargs))
        self.assertTrue(result.ok)
        self.assertTrue(result.target.exists())
        self.assertGreater(result.target_size, 0)
        return result


class DocumentChainTests(TempCase):
    def test_markdown_to_all_document_formats(self) -> None:
        src = self.make_md()
        for target in ("html", "docx", "pdf", "txt", "rtf", "epub", "pptx"):
            with self.subTest(target=target):
                self.convert(src, target)

    def test_markdown_roundtrip_preserves_text(self) -> None:
        src = self.make_md()
        html = self.convert(src, "html")
        back = self.convert(html.target, "md")
        text = back.target.read_text(encoding="utf-8")
        self.assertIn("测试文档", text)
        self.assertIn("第一项", text)
        self.assertIn("苹果", text)

    def test_docx_heading_styles(self) -> None:
        from docx import Document

        src = self.make_md()
        result = self.convert(src, "docx")
        document = Document(str(result.target))
        styles = [(p.style.name, p.text) for p in document.paragraphs if p.text.strip()]
        self.assertTrue(any(name.startswith("Heading 1") and text == "测试文档" for name, text in styles))
        self.assertTrue(any(name.startswith("Heading 2") and text == "列表" for name, text in styles))
        self.assertEqual(len(document.tables), 1)
        self.assertEqual(document.tables[0].cell(0, 0).text, "名称")

    def test_docx_roundtrip(self) -> None:
        src = self.make_md()
        docx_path = self.convert(src, "docx").target
        md_path = self.convert(docx_path, "md").target
        text = md_path.read_text(encoding="utf-8")
        self.assertIn("# 测试文档", text)
        self.assertIn("子项", text)

    def test_pdf_text_extraction(self) -> None:
        src = self.make_md()
        pdf_path = self.convert(src, "pdf").target
        text = pdffmt.extract_pdf_text(pdf_path)
        for expected in ("测试文档", "第一项", "苹果", "结尾段落"):
            self.assertIn(expected, text)

    def test_pdf_to_docx(self) -> None:
        src = self.make_md()
        pdf_path = self.convert(src, "pdf").target
        docx_path = self.convert(pdf_path, "docx").target
        from docx import Document

        document = Document(str(docx_path))
        joined = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("测试文档", joined)

    def test_html_structure(self) -> None:
        src = self.make_md()
        result = self.convert(src, "html")
        html = result.target.read_text(encoding="utf-8")
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("<h1>测试文档</h1>", html)
        self.assertIn("<table>", html)
        self.assertIn("<ul>", html)
        self.assertIn("<ol>", html)

    def test_epub_structure(self) -> None:
        src = self.make_md()
        epub = self.convert(src, "epub").target
        with zipfile.ZipFile(epub) as archive:
            names = archive.namelist()
            self.assertEqual(names[0], "mimetype")
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
            self.assertIn("META-INF/container.xml", names)
            self.assertIn("OEBPS/content.opf", names)
            self.assertTrue(any(n.startswith("OEBPS/text/") for n in names))

    def test_epub_roundtrip(self) -> None:
        src = self.make_md()
        epub = self.convert(src, "epub").target
        md = self.convert(epub, "md").target
        self.assertIn("测试文档", md.read_text(encoding="utf-8"))

    def test_pptx_slides(self) -> None:
        from pptx import Presentation

        src = self.make_md()
        result = self.convert(src, "pptx")
        prs = Presentation(str(result.target))
        self.assertGreaterEqual(len(prs.slides._sldIdLst), 1)
        texts = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if shape.has_text_frame:
                    texts.append(shape.text_frame.text)
        joined = "\n".join(texts)
        self.assertIn("测试文档", joined)

    def test_pptx_roundtrip(self) -> None:
        src = self.make_md()
        pptx_path = self.convert(src, "pptx").target
        md_path = self.convert(pptx_path, "md").target
        self.assertIn("测试文档", md_path.read_text(encoding="utf-8"))

    def test_rtf_roundtrip(self) -> None:
        src = self.make_md()
        rtf = self.convert(src, "rtf").target
        self.assertTrue(rtf.read_bytes().startswith(b"{\\rtf1"))
        txt = self.convert(rtf, "txt").target
        text = txt.read_text(encoding="utf-8")
        self.assertIn("测试文档", text)

    def test_txt_to_pdf(self) -> None:
        src = self.tmp / "plain.txt"
        src.write_text("第一行\n第二行\n\n新段落\n", encoding="utf-8")
        pdf = self.convert(src, "pdf").target
        self.assertIn("第一行", pdffmt.extract_pdf_text(pdf))

    def test_pdf_structure_is_valid(self) -> None:
        import re

        src = self.make_md()
        pdf = self.convert(src, "pdf").target
        data = pdf.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        start = int(re.search(rb"startxref\s+(\d+)", data).group(1))
        self.assertEqual(data[start:start + 4], b"xref")
        header = re.match(rb"xref\s+0 (\d+)\s+", data[start:])
        count = int(header.group(1))
        self.assertGreater(count, 6)
        entries_start = start + header.end()
        for index in range(1, count):
            chunk = data[entries_start + index * 20: entries_start + index * 20 + 18]
            offset = int(chunk[:10])
            expected = f"{index} 0 obj".encode()
            self.assertEqual(data[offset:offset + len(expected)], expected,
                             f"对象 {index} 的 xref 偏移不正确")

    def test_pdf_page_count_matches(self) -> None:
        from yslconvert.converters.pdffmt import PdfBuilder

        builder = PdfBuilder(Options(), title="t")
        builder.new_page()
        self.assertEqual(len(builder.pages), 2)
        out = builder.to_bytes()
        self.assertIn(b"/Count 2", out)


class TableChainTests(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.csv_path = self.tmp / "data.csv"
        with self.csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["姓名", "部门", "工号"])
            writer.writerow(["张三", "研发", "1001"])
            writer.writerow(["李四", "市场", "1002"])

    def test_csv_to_xlsx_and_back(self) -> None:
        xlsx = self.convert(self.csv_path, "xlsx").target
        from openpyxl import load_workbook

        workbook = load_workbook(str(xlsx))
        sheet = workbook.active
        self.assertEqual(sheet["A1"].value, "姓名")
        self.assertEqual(sheet["A2"].value, "张三")
        self.assertEqual(sheet.max_row, 3)
        back = self.convert(xlsx, "csv").target
        rows = list(csv.reader(io.StringIO(back.read_text(encoding="utf-8-sig"))))
        self.assertEqual(rows[1], ["张三", "研发", "1001"])

    def test_csv_to_json(self) -> None:
        result = self.convert(self.csv_path, "json")
        data = json.loads(result.target.read_text(encoding="utf-8"))
        self.assertEqual(data[0]["姓名"], "张三")
        self.assertEqual(len(data), 2)

    def test_csv_to_markdown_and_docx(self) -> None:
        md = self.convert(self.csv_path, "md").target
        text = md.read_text(encoding="utf-8")
        self.assertIn("| 姓名 | 部门 | 工号 |", text)
        docx = self.convert(self.csv_path, "docx").target
        from docx import Document

        document = Document(str(docx))
        self.assertEqual(document.tables[0].cell(0, 0).text, "姓名")

    def test_tsv_delimiter_detection(self) -> None:
        tsv = self.tmp / "data.tsv"
        tsv.write_text("a\tb\n1\t2\n", encoding="utf-8")
        result = self.convert(tsv, "csv")
        text = result.target.read_text(encoding="utf-8-sig")
        self.assertIn("a,b", text)

    def test_csv_to_pdf(self) -> None:
        pdf = self.convert(self.csv_path, "pdf").target
        self.assertIn("姓名", pdffmt.extract_pdf_text(pdf))

    def test_multi_sheet_xlsx(self) -> None:
        from openpyxl import Workbook

        path = self.tmp / "multi.xlsx"
        workbook = Workbook()
        first = workbook.active
        first.title = "第一表"
        first.append(["x", "y"])
        first.append([1, 2])
        second = workbook.create_sheet("第二表")
        second.append(["m", "n"])
        second.append([3, 4])
        workbook.save(str(path))
        dataset = runner.convert(path, to="json", options=Options(overwrite=True)).target
        data = json.loads(dataset.read_text(encoding="utf-8"))
        self.assertEqual(set(data.keys()), {"第一表", "第二表"})


class DataFormatTests(TempCase):
    def test_json_to_yaml_toml_xml_ini(self) -> None:
        src = self.tmp / "conf.json"
        payload = {"name": "星链", "version": 2, "debug": False,
                   "server": {"host": "127.0.0.1", "port": 8080},
                   "tags": ["a", "b"]}
        src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        for target in ("yaml", "toml", "xml", "ini"):
            with self.subTest(target=target):
                self.convert(src, target)

    def test_yaml_to_json(self) -> None:
        src = self.tmp / "conf.yaml"
        src.write_text("name: 测试\nlist:\n  - 1\n  - 2\nnested:\n  a: true\n",
                       encoding="utf-8")
        result = self.convert(src, "json")
        data = json.loads(result.target.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "测试")
        self.assertEqual(data["list"], [1, 2])
        self.assertTrue(data["nested"]["a"])

    def test_toml_to_json(self) -> None:
        src = self.tmp / "conf.toml"
        src.write_text(
            'title = "演示"\n[owner]\nname = "张三"\n[[items]]\nid = 1\n',
            encoding="utf-8",
        )
        result = self.convert(src, "json")
        data = json.loads(result.target.read_text(encoding="utf-8"))
        self.assertEqual(data["title"], "演示")
        self.assertEqual(data["owner"]["name"], "张三")
        self.assertEqual(data["items"][0]["id"], 1)

    def test_xml_roundtrip(self) -> None:
        src = self.tmp / "data.json"
        src.write_text(json.dumps({"root": {"item": [{"@id": "1", "name": "甲"},
                                                     {"@id": "2", "name": "乙"}]}},
                                  ensure_ascii=False), encoding="utf-8")
        xml = self.convert(src, "xml").target
        self.assertIn("<item", xml.read_text(encoding="utf-8"))
        back = self.convert(xml, "json").target
        data = json.loads(back.read_text(encoding="utf-8"))
        self.assertIn("root", data)

    def test_ini_roundtrip(self) -> None:
        src = self.tmp / "app.ini"
        src.write_text("[server]\nhost = 0.0.0.0\nport = 80\n", encoding="utf-8")
        result = self.convert(src, "json")
        data = json.loads(result.target.read_text(encoding="utf-8"))
        self.assertEqual(data["server"]["port"], 80)

    def test_same_format_normalizes(self) -> None:
        src = self.tmp / "compact.json"
        src.write_text('{"b":1,"a":[1,2]}', encoding="utf-8")
        target = self.tmp / "pretty.json"
        result = runner.convert(src, target=target, to="json", options=Options(overwrite=True))
        text = result.target.read_text(encoding="utf-8")
        self.assertIn("\n  ", text)
        self.assertEqual(json.loads(text), {"b": 1, "a": [1, 2]})

    def test_same_format_image_is_rejected(self) -> None:
        image = self.tmp / "a.png"
        from PIL import Image

        Image.new("RGB", (8, 8), "red").save(image)
        result = runner.safe_convert(image, to="png", options=Options(overwrite=True))
        self.assertFalse(result.ok)
        self.assertIn("无需转换", result.error)


class ImageTests(TempCase):
    def setUp(self) -> None:
        super().setUp()
        from PIL import Image

        self.png = self.tmp / "pic.png"
        image = Image.new("RGBA", (160, 120))
        pixels = image.load()
        for x in range(160):
            for y in range(120):
                pixels[x, y] = ((x * 7) % 256, (y * 5) % 256, ((x + y) * 3) % 256, 255)
        image.save(self.png)

    def test_png_to_jpg(self) -> None:
        from PIL import Image

        result = self.convert(self.png, "jpg")
        with Image.open(result.target) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.size, (160, 120))

    def test_png_to_webp_and_bmp(self) -> None:
        for target in ("webp", "bmp", "gif", "tiff"):
            with self.subTest(target=target):
                self.convert(self.png, target)

    def test_image_to_pdf(self) -> None:
        result = self.convert(self.png, "pdf")
        self.assertTrue(result.target.read_bytes().startswith(b"%PDF"))

    def test_image_to_docx(self) -> None:
        result = self.convert(self.png, "docx")
        self.assertGreater(result.target_size, 1000)

    def test_quality_option(self) -> None:
        low = runner.convert(self.png, target=self.tmp / "low.jpg", to="jpg",
                             options=Options(quality=30, overwrite=True))
        high = runner.convert(self.png, target=self.tmp / "high.jpg", to="jpg",
                              options=Options(quality=95, overwrite=True))
        self.assertLess(low.target_size, high.target_size)


class ArchiveTests(TempCase):
    def test_zip_to_tar_and_back(self) -> None:
        source_zip = self.tmp / "data.zip"
        with zipfile.ZipFile(source_zip, "w") as archive:
            archive.writestr("a.txt", "hello")
            archive.writestr("dir/b.txt", "世界")
        tar_gz = self.convert(source_zip, "tar.gz").target
        self.assertTrue(tar_gz.read_bytes().startswith(b"\x1f\x8b"))
        back = self.convert(tar_gz, "zip").target
        with zipfile.ZipFile(back) as archive:
            names = set(archive.namelist())
            self.assertEqual(names, {"a.txt", "dir/b.txt"})
            self.assertEqual(archive.read("a.txt"), b"hello")

    def test_gz_to_bz2(self) -> None:
        import gzip

        source = self.tmp / "note.txt.gz"
        with gzip.open(source, "wb") as handle:
            handle.write("压缩内容".encode("utf-8"))
        result = self.convert(source, "bz2")
        import bz2

        with bz2.open(result.target, "rb") as handle:
            self.assertEqual(handle.read().decode("utf-8"), "压缩内容")


class CliTests(TempCase):
    def test_list_command(self) -> None:
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["list"])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0)
        self.assertIn("YiStarLine", buffer.getvalue())

    def test_list_from(self) -> None:
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["list", "--from", "md"])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0)
        self.assertIn("docx", buffer.getvalue())

    def test_convert_command(self) -> None:
        src = self.make_md()
        outdir = self.tmp / "cli-out"
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["convert", str(src), "-t", "pdf", "-o", str(outdir)])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0, buffer.getvalue())
        self.assertTrue((outdir / "demo.pdf").exists())

    def test_convert_to_explicit_file(self) -> None:
        src = self.make_md()
        target = self.tmp / "结果.docx"
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["convert", str(src), "-o", str(target)])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0, buffer.getvalue())
        self.assertTrue(target.exists())

    def test_info_command(self) -> None:
        src = self.make_md()
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["info", str(src)])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0)
        self.assertIn("Markdown", buffer.getvalue())

    def test_dry_run_does_not_write(self) -> None:
        src = self.make_md()
        buffer = io.StringIO()
        stdout, sys.stdout = sys.stdout, buffer
        try:
            code = cli.main(["convert", str(src), "-t", "pdf", "-n"])
        finally:
            sys.stdout = stdout
        self.assertEqual(code, 0)
        self.assertFalse((self.tmp / "demo.pdf").exists())

    def test_missing_target_format(self) -> None:
        src = self.make_md()
        err = io.StringIO()
        stderr, sys.stderr = sys.stderr, err
        try:
            code = cli.main(["convert", str(src)])
        finally:
            sys.stderr = stderr
        self.assertEqual(code, 2)


class ErrorTests(TempCase):
    def test_missing_file(self) -> None:
        result = runner.safe_convert(self.tmp / "nope.docx", to="pdf")
        self.assertFalse(result.ok)
        self.assertIn("不存在", result.error)

    def test_empty_file(self) -> None:
        empty = self.tmp / "empty.txt"
        empty.write_text("", encoding="utf-8")
        result = runner.safe_convert(empty, to="pdf")
        self.assertFalse(result.ok)

    def test_unsupported_pair(self) -> None:
        src = self.make_md()
        result = runner.safe_convert(src, to="xyz")
        self.assertFalse(result.ok)

    def test_corrupt_docx(self) -> None:
        bad = self.tmp / "bad.docx"
        bad.write_bytes(b"not a real docx")
        result = runner.safe_convert(bad, to="pdf")
        self.assertFalse(result.ok)
        self.assertTrue(result.error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
