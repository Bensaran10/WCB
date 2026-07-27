from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "font"
OUT.mkdir(exist_ok=True)

TEXT = "World Crypto Bank"
THAI = "ตัวอย่างฟอนต์ข่าวคริปโต"
SUB = "ราคาบิตคอยน์ปรับตัว นักลงทุนจับตาตลาด"

FONT_CANDIDATES = [
    "/System/Library/Fonts/ThonburiUI.ttc",
    "/System/Library/Fonts/Supplemental/Thonburi.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Avenir Next Condensed.ttc",
    "/System/Library/Fonts/Optima.ttc",
    "/System/Library/Fonts/Supplemental/Georgia.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
    "/System/Library/Fonts/Supplemental/ChalkboardSE.ttc",
    "/System/Library/Fonts/Supplemental/Futura.ttc",
]


def font(path, size, index=0):
    kwargs = {}
    if hasattr(ImageFont, "Layout"):
        kwargs["layout_engine"] = ImageFont.Layout.RAQM
    try:
        return ImageFont.truetype(path, size, index=index, **kwargs)
    except TypeError:
        return ImageFont.truetype(path, size, index=index)


def centered(draw, xy, text, fnt, fill, stroke_width=0, stroke_fill=None):
    x, y, w = xy
    box = draw.textbbox((0, 0), text, font=fnt, stroke_width=stroke_width)
    tw = box[2] - box[0]
    draw.text(
        (x + (w - tw) / 2, y),
        text,
        font=fnt,
        fill=fill,
        stroke_width=stroke_width,
        stroke_fill=stroke_fill,
    )


styles = [
    ("01_clean_news", 0, (246, 248, 250), (18, 24, 38), (0, 114, 206), "Clean News"),
    ("02_bold_market", 1, (14, 23, 34), (250, 252, 255), (31, 191, 140), "Bold Market"),
    ("03_editorial_serif", 6, (255, 252, 245), (32, 32, 32), (190, 52, 85), "Editorial Serif"),
    ("04_condensed_alert", 4, (255, 244, 238), (101, 33, 18), (225, 88, 44), "Condensed Alert"),
    ("05_luxury_gold", 5, (22, 22, 24), (245, 228, 167), (171, 126, 47), "Luxury Gold"),
    ("06_tech_mono", 2, (236, 246, 244), (11, 58, 73), (49, 162, 154), "Tech Thai"),
    ("07_soft_round", 8, (246, 244, 255), (62, 49, 96), (113, 89, 193), "Soft Round"),
    ("08_classic_press", 7, (250, 249, 246), (24, 24, 24), (185, 30, 48), "Classic Press"),
    ("09_future_display", 9, (9, 16, 28), (233, 247, 255), (54, 210, 235), "Future Display"),
    ("10_social_pop", 0, (255, 248, 230), (24, 38, 52), (255, 184, 46), "Social Pop"),
]

cards = []

for idx, (slug, font_idx, bg, fg, accent, label) in enumerate(styles, 1):
    img = Image.new("RGB", (1200, 720), bg)
    draw = ImageDraw.Draw(img)
    f_head = font(FONT_CANDIDATES[font_idx], 72)
    f_thai = font(FONT_CANDIDATES[font_idx], 64)
    f_sub = font(FONT_CANDIDATES[0], 34)
    f_label = font(FONT_CANDIDATES[0], 28)

    draw.rounded_rectangle((54, 54, 1146, 666), radius=22, outline=accent, width=4)
    draw.rectangle((54, 54, 1146, 128), fill=accent)
    draw.text((82, 76), f"{idx:02d}  {label}", font=f_label, fill=bg)

    if idx in {2, 5, 9}:
        glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        centered(gd, (90, 190, 1020), TEXT, f_head, accent + (210,), 2, accent + (230,))
        glow = glow.filter(ImageFilter.GaussianBlur(8))
        img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
        draw = ImageDraw.Draw(img)

    stroke = 2 if idx in {4, 7, 10} else 0
    centered(draw, (90, 186, 1020), TEXT, f_head, fg, stroke, accent if stroke else None)
    centered(draw, (90, 318, 1020), THAI, f_thai, fg, stroke, accent if stroke else None)
    centered(draw, (90, 466, 1020), SUB, f_sub, fg)

    draw.line((168, 596, 1032, 596), fill=accent, width=5)
    path = OUT / f"{slug}.png"
    img.save(path)
    cards.append((slug, path))

thumb_w, thumb_h = 480, 288
sheet = Image.new("RGB", (thumb_w * 2, thumb_h * 5), (245, 246, 248))
for i, (_, path) in enumerate(cards):
    im = Image.open(path).resize((thumb_w, thumb_h))
    sheet.paste(im, ((i % 2) * thumb_w, (i // 2) * thumb_h))
sheet.save(OUT / "font_options_contact_sheet.png")

print(f"Created {len(cards)} font samples in {OUT}")
