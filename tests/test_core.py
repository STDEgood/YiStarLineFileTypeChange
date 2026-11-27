"""基础单元测试：格式表、注册表、工具函数、内置 YAML。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from yslconvert import formats, runner, util  # noqa: E402
from yslconvert.converters import yamlmini  # noqa: E402
from yslconvert.registry import Options  # noqa: E402
from yslconvert.util import human_size  # noqa: E402


class FormatTests(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(formats.normalize(".PDF"), "pdf")
        self.assertEqual(formats.normalize("jpeg"), "jpg")
        self.assertEqual(formats.normalize("JPG"), "jpg")
        self.assertEqual(formats.normalize("yml"), "yaml")
        self.assertEqual(formats.normalize("htm"), "html")
        self.assertEqual(formats.normalize("tiff"), "tif")
        self.assertEqual(formats.normalize("markdown"), "md")

    def test_ext_of_compound(self) -> None:
        self.assertEqual(formats.ext_of("备份.tar.gz"), "tar.gz")
        self.assertEqual(formats.ext_of("a.TAR.GZ"), "tar.gz")
        self.assertEqual(formats.ext_of(r"C:\tmp\报告.DOCX"), "docx")
        self.assertEqual(formats.ext_of("noext"), "")

    def test_registry_covers_families(self) -> None:
        for ext in ("txt", "md", "html", "docx", "pdf", "epub", "csv", "xlsx", "json", "png"):
            self.assertIsNotNone(formats.get(ext), ext)
            self.assertTrue(runner.supported_targets(ext), f"{ext} 没有可转换目标")

    def test_cross_family_paths(self) -> None:
        # 跨类转换应当通过中间模型自动规划出来
        self.assertTrue(runner.registry.can_convert("xlsx", "pdf"))
        self.assertTrue(runner.registry.can_convert("png", "docx"))
        self.assertTrue(runner.registry.can_convert("md", "xlsx"))
        self.assertTrue(runner.registry.can_convert("csv", "json"))
        self.assertTrue(runner.registry.can_convert("docx", "epub"))

    def test_rejects_unknown(self) -> None:
        self.assertFalse(runner.registry.can_convert("docx", "xyz"))
        self.assertIsNone(formats.get("xyz"))


class UtilTests(unittest.TestCase):
    def test_human_size(self) -> None:
        self.assertEqual(human_size(0), "0 B")
        self.assertEqual(human_size(1023), "1023 B")
        self.assertIn("KB", human_size(2048))
        self.assertIn("MB", human_size(5 * 1024 * 1024))

    def test_replace_ext(self) -> None:
        self.assertEqual(util.replace_ext("a/b.md", "pdf").name, "b.pdf")
        self.assertEqual(util.replace_ext("备份.tar.gz", "zip").name, "备份.zip")

    def test_read_text_fallback(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gbk.txt"
            path.write_bytes("中文内容".encode("gbk"))
            text, encoding = util.read_text(path)
            self.assertEqual(text.strip(), "中文内容")
            self.assertIn(encoding, ("gb18030", "gbk", "cp936", "utf-8"))

    def test_unique_path(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.txt"
            path.write_text("x", encoding="utf-8")
            second = util.unique_path(path)
            self.assertNotEqual(second, path)
            self.assertTrue(second.name.endswith(".txt"))


class YamlTests(unittest.TestCase):
    def test_roundtrip(self) -> None:
        data = {
            "name": "星链",
            "version": 1.2,
            "enabled": True,
            "empty": None,
            "tags": ["a", "b", 3],
            "nested": {"key": "value", "deep": {"n": 1}},
            "items": [{"id": 1, "name": "一"}, {"id": 2, "name": "二"}],
        }
        text = yamlmini.dumps(data)
        self.assertEqual(yamlmini.loads(text), data)

    def test_parse_common_shapes(self) -> None:
        text = """
# 注释
title: 测试
list:
  - one
  - two
nested:
  a: 1
  b: [1, 2, 3]
flow: {x: 1, y: 2}
text: |
  第一行
  第二行
"""
        data = yamlmini.loads(text)
        self.assertEqual(data["title"], "测试")
        self.assertEqual(data["list"], ["one", "two"])
        self.assertEqual(data["nested"]["b"], [1, 2, 3])
        self.assertEqual(data["flow"], {"x": 1, "y": 2})
        self.assertIn("第一行", data["text"])


class OptionsTests(unittest.TestCase):
    def test_merged(self) -> None:
        opts = Options(quality=70)
        other = opts.merged(quality=95)
        self.assertEqual(opts.quality, 70)
        self.assertEqual(other.quality, 95)


if __name__ == "__main__":
    unittest.main(verbosity=2)
