"""生成应用图标（多尺寸 .ico）。仅构建期使用一次。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
ASSETS.mkdir(exist_ok=True)

SIZE = 256


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def gradient(size: int, top: str, bottom: str) -> Image.Image:
    image = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(image)
    start, end = hex_rgb(top), hex_rgb(bottom)
    for y in range(size):
        ratio = y / max(1, size - 1)
        color = tuple(int(start[i] + (end[i] - start[i]) * ratio) for i in range(3))
        draw.line([(0, y), (size, y)], fill=color)
    return image


def rounded_mask(size: int, radius: int, inset: int = 0) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [inset, inset, size - 1 - inset, size - 1 - inset], radius=radius, fill=255
    )
    return mask


def build_icon() -> Image.Image:
    base = gradient(SIZE, "#1E7BE8", "#0A4EA8")
    card = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    card.paste(base, (0, 0), rounded_mask(SIZE, 56))

    draw = ImageDraw.Draw(card)

    # 两张"文档"卡片
    def sheet(box, color, radius=10):
        layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        ImageDraw.Draw(layer).rounded_rectangle(box, radius=radius, fill=color)
        card.alpha_composite(layer)

    sheet((48, 60, 150, 196), (255, 255, 255, 60))
    sheet((78, 44, 196, 180), (255, 255, 255, 235))

    for i, y in enumerate(range(70, 130, 18)):
        width = 86 - i * 14
        draw.rounded_rectangle([96, y, 96 + width, y + 8], radius=4, fill=(30, 123, 232, 190))
    draw.rounded_rectangle([96, 146, 160, 154], radius=4, fill=(200, 214, 232, 255))

    # 转换箭头
    arrow = (255, 214, 10, 255)
    draw.polygon([(146, 168), (206, 206), (146, 244)], fill=arrow)
    draw.rounded_rectangle([104, 196, 150, 216], radius=10, fill=arrow)

    return card


def build_splash() -> Image.Image:
    width, height = 620, 300
    splash = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    card = gradient(max(width, height), "#1E7BE8", "#0A4EA8").resize((width, height))
    splash.paste(card, (0, 0))
    draw = ImageDraw.Draw(splash)
    icon = build_icon().resize((96, 96), Image.LANCZOS)
    splash.alpha_composite(icon, (36, 96))
    try:
        font_title = ImageFont.truetype("C:/Windows/Fonts/msyhbd.ttc", 34)
        font_sub = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 16)
    except Exception:
        font_title = font_sub = ImageFont.load_default()
    draw.text((152, 108), "YiStarLine 文件格式转换器", font=font_title, fill=(255, 255, 255, 255))
    draw.text((154, 158), "支持 85 种格式 · 文档 表格 图片 数据 源码 安装包", font=font_sub,
              fill=(214, 231, 252, 255))
    draw.text((154, 184), "正在启动，请稍候……", font=font_sub, fill=(214, 231, 252, 255))
    draw.rounded_rectangle([152, 232, 584, 240], radius=4, fill=(255, 255, 255, 60))
    return splash


def main() -> None:
    icon = build_icon()
    icon.save(ASSETS / "app.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    icon.save(ASSETS / "app.png")
    splash = build_splash()
    splash.save(ASSETS / "splash.png")
    print("图标已生成:", ASSETS / "app.ico", icon.size)
    print("启动画面已生成:", ASSETS / "splash.png", splash.size)


if __name__ == "__main__":
    main()
