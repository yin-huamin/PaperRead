"""Generate assets/paperread.ico and assets/paperread-256.png.

Run from anywhere:  python tools/make_icon.py
Requires Pillow (already a project dependency).
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SIZE = 1024
MARGIN = 34
RADIUS = 228

TOP = (100, 164, 24)
BOTTOM = (42, 82, 0)


def _font(size: int) -> ImageFont.FreeTypeFont | None:
    for name in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        candidate = Path("C:/Windows/Fonts") / name
        try:
            if candidate.exists():
                return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    return None


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)

    # Vertical green gradient inside a rounded-square mask.
    grad = Image.new("RGB", (SIZE, SIZE), TOP)
    gd = ImageDraw.Draw(grad)
    for y in range(SIZE):
        t = y / (SIZE - 1)
        color = tuple(round(TOP[i] * (1 - t) + BOTTOM[i] * t) for i in range(3))
        gd.line([(0, y), (SIZE, y)], fill=color)

    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [MARGIN, MARGIN, SIZE - MARGIN, SIZE - MARGIN], radius=RADIUS, fill=255
    )
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    image.paste(grad, (0, 0), mask)

    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        [MARGIN + 7, MARGIN + 7, SIZE - MARGIN - 7, SIZE - MARGIN - 7],
        radius=RADIUS - 7,
        outline=(255, 255, 255, 36),
        width=5,
    )

    font = _font(760)
    if font is not None:
        bbox = draw.textbbox((0, 0), "P", font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        cx, cy = 500, 566
        draw.text(
            (cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]),
            "P",
            font=font,
            fill=(255, 255, 255, 255),
        )
    else:  # very defensive fallback: a plain block letter
        draw.rectangle([330, 250, 650, 830], fill=(255, 255, 255, 255))

    # Small leaf-green dot, echoing the website favicon.
    dx, dy, r = 793, 282, 66
    draw.ellipse([dx - r, dy - r, dx + r, dy + r], fill=(222, 243, 196, 255))

    ico = ASSETS / "paperread.ico"
    png = ASSETS / "paperread-256.png"
    image.save(
        ico,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)],
    )
    image.resize((256, 256), Image.LANCZOS).save(png)
    print("wrote", ico)
    print("wrote", png)


if __name__ == "__main__":
    main()
