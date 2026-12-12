"""Build crisp multi-size Windows BMP ICO + PNG icon from the official A3MELY transparent logo."""
from __future__ import annotations

import struct
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
LOGO_PATH = ASSETS / "a3mely_logo.png"
ICON_PNG = ASSETS / "a3mely_icon.png"
ICON_ICO = ASSETS / "a3mely_icon.ico"
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def build_brand_icons() -> None:
    if not LOGO_PATH.is_file():
        raise FileNotFoundError(f"Missing official logo: {LOGO_PATH}")

    logo = Image.open(LOGO_PATH).convert("RGBA")
    # Left ~35.5% of transparent a3mely_logo.png holds the blue+teal A3MELY emblem
    emblem_region = logo.crop((0, 0, int(logo.width * 0.355), logo.height))
    bbox = emblem_region.getbbox()
    emblem = emblem_region.crop(bbox) if bbox else emblem_region

    canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((8, 8, 248, 248), radius=54, fill=(15, 23, 42, 255))
    emblem.thumbnail((192, 192), Image.Resampling.LANCZOS)
    ox = (256 - emblem.width) // 2
    oy = (256 - emblem.height) // 2
    canvas.alpha_composite(emblem, (ox, oy))

    canvas.save(ICON_PNG, format="PNG")
    # Classic Windows BMP bitmap_format guarantees Windows Explorer + PyInstaller render the logo at EVERY zoom size
    canvas.save(ICON_ICO, format="ICO", sizes=ICO_SIZES, bitmap_format="bmp")

    raw = ICON_ICO.read_bytes()
    _, ico_type, count = struct.unpack_from("<HHH", raw, 0)
    if ico_type != 1 or count < 5:
        raise RuntimeError(f"Invalid ICO generated: type={ico_type}, count={count}")
    print(f"Built branded A3MELY icons: {ICON_PNG.name} & {ICON_ICO.name} ({count} BMP sizes, {len(raw)} bytes)")


if __name__ == "__main__":
    build_brand_icons()
