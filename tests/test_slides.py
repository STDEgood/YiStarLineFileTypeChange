"""PPTX → 放映页 / 打包 / exe ⇄ apkproj 互转 的测试。"""

from __future__ import annotations

import io
import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import unittest  # noqa: E402

from yslconvert.converters import packaging, slides  # noqa: E402
from yslconvert.registry import Options  # noqa: E402

try:
    from pptx import Presentation
    from pptx.util import Emu, Inches
    HAVE_PPTX = True
except Exception:  # pragma: no cover
    HAVE_PPTX = False


def _tiny_png() -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (120, 80), (11, 102, 217)).save(buffer, "PNG")
    return buffer.getvalue()


TIMING_XML = (
    '<p:timing><p:tnLst><p:par><p:cTn id="1" dur="indefinite" restart="never" nodeType="tmRoot">'
    '<p:childTnLst><p:seq concurrent="1" nextAc="seek"><p:cTn id="2" dur="indefinite" '
    'nodeType="mainSeq"><p:childTnLst><p:par><p:cTn id="3" fill="hold">'
    '<p:stCondLst><p:cond delay="1500"/></p:stCondLst><p:childTnLst><p:par><p:cTn id="4" fill="hold">'
    '<p:stCondLst><p:cond delay="0"/></p:stCondLst><p:childTnLst>'
    '<p:animEffect transition="in" filter="fade"><p:cBhvr><p:cTn id="5" dur="500"/>'
    '<p:tgtEl><p:spTgt spid="__SPID__"/></p:tgtEl></p:cBhvr></p:animEffect>'
    '</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:seq>'
    '</p:childTnLst></p:cTn></p:par></p:tnLst></p:timing>'
)


def build_rich_deck(path: Path) -> Path:
    """造一份带图片、超链接、表格、切换和动画的 PPTX。"""
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)

    first = prs.slides.add_slide(prs.slide_layouts[6])
    box = first.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(11), Inches(1.4))
    box.text_frame.text = "演示标题：动画与超链接"

    second = prs.slides.add_slide(prs.slide_layouts[6])
    image_path = path.with_suffix(".png")
    image_path.write_bytes(_tiny_png())
    second.shapes.add_picture(str(image_path), Inches(1), Inches(1.4), width=Inches(4))
    link_box = second.shapes.add_textbox(Inches(6), Inches(1.6), Inches(6), Inches(1))
    run = link_box.text_frame.paragraphs[0].add_run()
    run.text = "打开 YiStarLine 官网"
    run.hyperlink.address = "https://yistarline.example.com"

    third = prs.slides.add_slide(prs.slide_layouts[6])
    table = third.shapes.add_table(2, 2, Inches(1), Inches(1.5), Inches(6), Inches(1.5)).table
    table.cell(0, 0).text = "格式"
    table.cell(0, 1).text = "数量"
    table.cell(1, 0).text = "PPTX"
    table.cell(1, 1).text = "85"
    prs.save(str(path))

    # 往第 2 页注入切换 + 定时动画（python-pptx 没有现成 API）
    shape_id = str(second.shapes[0].shape_id)
    buffer = path.with_suffix(".tmp")
    with zipfile.ZipFile(path) as src, zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "ppt/slides/slide2.xml":
                text = data.decode("utf-8")
                extra = ('<p:transition spd="med"><p:fade/></p:transition>'
                         + TIMING_XML.replace("__SPID__", shape_id))
                text = text.replace("</p:sld>", extra + "</p:sld>")
                data = text.encode("utf-8")
            dst.writestr(item, data)
    buffer.replace(path)
    return path


class DeckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not HAVE_PPTX:
            raise unittest.SkipTest("环境里没有 python-pptx")
        cls.dir = ROOT / "samples" / "_slide_test"
        cls.dir.mkdir(parents=True, exist_ok=True)
        cls.pptx = build_rich_deck(cls.dir / "rich.pptx")
        cls.html = slides.build_deck_html(cls.pptx, title="测试")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_three_slides(self) -> None:
        self.assertEqual(self.html.count('<section class="slide"'), 3)

    def test_image_inlined(self) -> None:
        self.assertIn("data:image/png;base64,", self.html)
        self.assertIn('<img src="data:image/png', self.html)

    def test_hyperlink_kept(self) -> None:
        self.assertIn('href="https://yistarline.example.com"', self.html)

    def test_table_rendered(self) -> None:
        self.assertIn("<table>", self.html)
        self.assertIn("<td>", self.html)
        self.assertIn("85", self.html)

    def test_transition_detected(self) -> None:
        self.assertIn('data-transition="fade"', self.html)

    def test_animation_delay_extracted(self) -> None:
        self.assertIn("animation-delay:1.50s", self.html)
        self.assertIn(" anim", self.html)

    def test_es5_only_runtime(self) -> None:
        """IE11（EXE 里的 WebBrowser）不支持箭头函数/模板字符串。"""
        for token in ("=>", "`", "let ", "const "):
            self.assertNotIn(token, self.html.split("<script>")[-1])


class TimingTests(unittest.TestCase):
    def test_chain_delay(self) -> None:
        from xml.etree import ElementTree as ET

        wrapper = (
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
            + TIMING_XML.replace("__SPID__", "7") + "</p:sld>"
        )
        root = ET.fromstring(wrapper)
        delays = slides._timing_delays(root)
        self.assertIn("7", delays)
        self.assertAlmostEqual(delays["7"], 1.5, places=3)

    def test_no_timing(self) -> None:
        from xml.etree import ElementTree as ET

        root = ET.fromstring(
            '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'
        )
        self.assertEqual(slides._timing_delays(root), {})


class PackRoundTripTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not HAVE_PPTX:
            raise unittest.SkipTest("环境里没有 python-pptx")
        if packaging.find_csc() is None:
            raise unittest.SkipTest("没有 csc.exe，跳过打包测试")
        cls.dir = ROOT / "samples" / "_pack_test"
        cls.dir.mkdir(parents=True, exist_ok=True)
        cls.pptx = build_rich_deck(cls.dir / "deck.pptx")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_pptx_to_exe_embeds_payload(self) -> None:
        exe = self.dir / "deck.exe"
        packaging.pack_exe(self.pptx, exe, Options(overwrite=True))
        found = packaging.extract_payload(exe)
        self.assertIsNotNone(found)
        data, ext = found
        self.assertEqual(ext, "html")
        self.assertIn(b"<section class=\"slide\"", data)

    def test_exe_to_android_and_back(self) -> None:
        exe = self.dir / "deck.exe"
        packaging.pack_exe(self.pptx, exe, Options(overwrite=True))
        apk = self.dir / "deck.apkproj"
        packaging.exe_to_android(exe, apk, Options(overwrite=True))
        with zipfile.ZipFile(apk) as archive:
            names = archive.namelist()
            self.assertTrue(any(n.endswith("assets/index.html") for n in names))
            self.assertTrue(any(n.endswith("MainActivity.java") for n in names))

        back = self.dir / "back.exe"
        packaging.android_to_exe(apk, back, Options(overwrite=True))
        original, _ = packaging.extract_payload(exe)
        restored, ext = packaging.extract_payload(back)
        self.assertEqual(ext, "html")
        self.assertEqual(original, restored)

    def test_foreign_exe_is_rejected(self) -> None:
        stranger = self.dir / "stranger.exe"
        stranger.write_bytes(Path(sys.executable).read_bytes()[:200000])
        self.assertIsNone(packaging.extract_payload(stranger))
        with self.assertRaises(RuntimeError):
            packaging.exe_to_android(stranger, self.dir / "x.apkproj", Options(overwrite=True))


if __name__ == "__main__":
    unittest.main(verbosity=2)
