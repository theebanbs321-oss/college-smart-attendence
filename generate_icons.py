"""
generate_icons.py — Create PWA app icons for AVS Engineering College, Salem.

If static/images/avs_logo.png (or .jpg/.jpeg/.webp) exists, icons are built from
that logo centered on a clean white background. Otherwise a crisp AVS blue-and-white
app icon crest is generated so Android & desktop PWA installation works immediately.
"""

from __future__ import annotations

import os
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGES_DIR = os.path.join(BASE_DIR, "static", "images")
ICONS_DIR = os.path.join(BASE_DIR, "static", "icons")

LOGO_CANDIDATES = (
    "avs_logo.png",
    "avs_logo.jpg",
    "avs_logo.jpeg",
    "avs_logo.webp",
    "logo.png",
    "logo.jpg",
    "logo.jpeg",
)


def find_logo() -> str | None:
    for name in LOGO_CANDIDATES:
        path = os.path.join(IMAGES_DIR, name)
        if os.path.isfile(path):
            return path
    return None


def make_from_logo(logo_path: str, size: int) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    logo = Image.open(logo_path).convert("RGBA")
    pad = int(size * 0.14)
    max_dim = size - pad * 2
    logo.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    x = (size - logo.width) // 2
    y = (size - logo.height) // 2
    canvas.paste(logo, (x, y), logo)
    return canvas.convert("RGB")


def make_avs_crest(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size), (11, 77, 184))
    draw = ImageDraw.Draw(img)

    # Smooth navy-to-royal vertical gradient
    for y in range(size):
        t = y / max(1, size - 1)
        r = int(10 + (29 - 10) * t)
        g = int(37 + (99 - 37) * t)
        b = int(88 + (220 - 88) * t)
        draw.line([(0, y), (size, y)], fill=(r, g, b))

    # Crisp white inner shield border
    margin = int(size * 0.1)
    radius = int(size * 0.16)
    draw.rounded_rectangle(
        [margin, margin, size - margin, size - margin],
        radius=radius,
        outline=(255, 255, 255),
        width=max(4, size // 36),
    )

    # White circular emblem badge
    cx, cy = size // 2, int(size * 0.44)
    ring_r = int(size * 0.24)
    draw.ellipse([cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r], fill=(255, 255, 255))

    # Load font safely
    def get_font(px: int) -> ImageFont.ImageFont:
        for font_name in ("arialbd.ttf", "DejaVuSans-Bold.ttf", "calibrib.ttf"):
            try:
                return ImageFont.truetype(font_name, px)
            except OSError:
                continue
        return ImageFont.load_default()

    font_big = get_font(int(size * 0.19))
    font_small = get_font(int(size * 0.085))

    avs_box = draw.textbbox((0, 0), "AVS", font=font_big)
    tw, th = avs_box[2] - avs_box[0], avs_box[3] - avs_box[1]
    draw.text((cx - tw // 2, cy - th // 2 - int(size * 0.02)), "AVS", fill=(11, 77, 184), font=font_big)

    sub_text = "ATTENDANCE"
    sub_box = draw.textbbox((0, 0), sub_text, font=font_small)
    sw = sub_box[2] - sub_box[0]
    draw.text((cx - sw // 2, int(size * 0.72)), sub_text, fill=(255, 255, 255), font=font_small)

    return img


def main() -> None:
    os.makedirs(ICONS_DIR, exist_ok=True)
    logo_path = find_logo()
    targets = {
        "icon-192.png": 192,
        "icon-512.png": 512,
        "apple-touch-icon.png": 180,
    }
    for filename, size in targets.items():
        img = make_from_logo(logo_path, size) if logo_path else make_avs_crest(size)
        img.save(os.path.join(ICONS_DIR, filename), format="PNG")
        print(f"Generated {filename} ({size}x{size}) from {'logo' if logo_path else 'AVS crest'}")


if __name__ == "__main__":
    main()
