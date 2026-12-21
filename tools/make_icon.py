"""Generate the PaperRead logo assets with Pillow.

Run from anywhere:  python tools/make_icon.py

Outputs:
  assets/paperread-icon.ico  (primary shortcut icon)
  assets/paperread.ico       (compatibility alias for older shortcuts)
  assets/paperread-512.png   (large preview)
  assets/paperread-256.png   (preview / docs)
  assets/paperread-logo.svg  (vector logo)
  web/logo.svg               (topbar logo)
  web/favicon.svg            (browser favicon)
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
WEB = ROOT / "web"

# Design artwork is described in a 1024 x 1024 space, then rendered at 2x
# and downsampled so edges and rounded corners stay smooth.
S = 2048
MARGIN = 56
RADIUS = 460

# Green gradient from fresh lime to deep forest green.
STOPS = [
    (0.0, (116, 178, 48)),
    (0.52, (65, 123, 10)),
    (1.0, (31, 67, 0)),
]
GLOW_COLOR = (210, 255, 145)
GLOW_STRENGTH = 0.17
WHITE = (255, 255, 255, 255)
FOLD_COLOR = (214, 239, 177, 255)
SPARK_COLOR = (223, 246, 190, 255)


def _scaled(points):
    return [tuple(int(round(v * 2)) for v in point) for point in points]


def _gradient_image() -> Image.Image:
    """Low-frequency gradient computed small, then upsampled to 2048 px."""
    size = 512
    image = Image.new("RGB", (size, size))
    px = image.load()
    for y in range(size):
        ny = y / (size - 1)
        for x in range(size):
            nx = x / (size - 1)
            t = min(1.0, max(0.0, nx * 0.55 + ny * 0.75)) ** 1.15
            c0, c1 = STOPS[0], STOPS[1]
            if t > STOPS[1][0]:
                c0, c1 = STOPS[1], STOPS[2]
            local = (t - c0[0]) / (c1[0] - c0[0]) if c1[0] != c0[0] else 0.0
            rgb = [c0[1][i] + (c1[1][i] - c0[1][i]) * local for i in range(3)]
            glow = math.exp(-(((nx - 0.23) ** 2 + (ny - 0.18) ** 2) / 0.16)) * GLOW_STRENGTH
            vignette = min(1.0, max(0.0, ((nx - 0.15) + (ny - 0.25)) * 0.28))
            factor = 1.0 - 0.12 * vignette
            for ch in range(3):
                rgb[ch] = (rgb[ch] + glow * GLOW_COLOR[ch]) * factor
            px[x, y] = tuple(max(0, min(255, round(v))) for v in rgb)
    return image.resize((S, S), Image.LANCZOS)


def _sparkle(draw: ImageDraw.ImageDraw, cx: float, cy: float, radius: float,
             color, inner: float = 0.30) -> None:
    points = []
    for i in range(8):
        angle = i * math.pi / 4
        r = radius if i % 2 == 0 else radius * inner
        points.append((int(round(cx + math.cos(angle) * r)), int(round(cy + math.sin(angle) * r))))
    draw.polygon(points, fill=color)


def _render_logo() -> Image.Image:
    # Rounded-square tile with diagonal green gradient.
    tile_mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle(
        [MARGIN, MARGIN, S - MARGIN, S - MARGIN], radius=RADIUS, fill=255
    )
    tile = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    tile.paste(_gradient_image(), (0, 0), tile_mask)

    # Soft top gloss, clipped to the tile.
    gloss = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(gloss).ellipse(
        [MARGIN + 60, MARGIN - 260, S - MARGIN - 60, MARGIN + 500],
        fill=(255, 255, 255, 16),
    )
    gloss.putalpha(ImageChops.multiply(gloss.getchannel("A"), tile_mask))
    tile.alpha_composite(gloss)

    # Subtle inner rim.
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(rim).rounded_rectangle(
        [MARGIN + 16, MARGIN + 16, S - MARGIN - 16, S - MARGIN - 16],
        radius=RADIUS - 16,
        outline=(255, 255, 255, 34),
        width=6,
    )
    tile.alpha_composite(rim)

    # The P is a sheet of paper: bowl + stem + counter, with a folded dog-ear.
    pmask = Image.new("L", (S, S), 0)
    pd = ImageDraw.Draw(pmask)
    pd.rounded_rectangle([230 * 2, 212 * 2, 790 * 2, 612 * 2], radius=112 * 2, fill=255)
    pd.rounded_rectangle([230 * 2, 212 * 2, 420 * 2, 812 * 2], radius=42 * 2, fill=255)
    pd.rounded_rectangle([420 * 2, 350 * 2, 610 * 2, 492 * 2], radius=62 * 2, fill=0)
    pd.polygon(_scaled([(660, 150), (850, 350), (850, 150)]), fill=0)
    pd.rectangle([230 * 2, 300 * 2, 420 * 2, 612 * 2], fill=255)

    mark = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    mark.paste(Image.new("RGBA", (S, S), WHITE), (0, 0), pmask)
    md = ImageDraw.Draw(mark)

    # Folded-over page corner.
    md.polygon(_scaled([(660, 212), (790, 342), (660, 342)]), fill=FOLD_COLOR)
    md.line(_scaled([(660, 212), (790, 342)]), fill=(80, 120, 35, 130), width=5)

    # Sparkle: the AI / insight accent.
    _sparkle(md, 815 * 2, 760 * 2, 84 * 2, SPARK_COLOR)
    md.ellipse(
        [(835 - 13) * 2, (705 - 13) * 2, (835 + 13) * 2, (705 + 13) * 2],
        fill=(223, 246, 190, 210),
    )
    tile.alpha_composite(mark)
    return tile


def _logo_svg() -> str:
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" role="img" aria-label="PaperRead">
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#74B230"/>
      <stop offset=".52" stop-color="#417B0A"/>
      <stop offset="1" stop-color="#1F4300"/>
    </linearGradient>
    <radialGradient id="glow" cx="23%" cy="18%" r="55%">
      <stop offset="0" stop-color="#D2FF92" stop-opacity=".18"/>
      <stop offset="1" stop-color="#D2FF92" stop-opacity="0"/>
    </radialGradient>
    <clipPath id="tile">
      <rect x="28" y="28" width="968" height="968" rx="230"/>
    </clipPath>
    <mask id="pMask" maskUnits="userSpaceOnUse" x="0" y="0" width="1024" height="1024">
      <rect x="230" y="212" width="560" height="400" rx="112" fill="#fff"/>
      <rect x="230" y="212" width="190" height="600" rx="42" fill="#fff"/>
      <rect x="230" y="300" width="190" height="312" fill="#fff"/>
      <rect x="420" y="350" width="190" height="142" rx="62" fill="#000"/>
      <polygon points="660,150 850,350 850,150" fill="#000"/>
    </mask>
  </defs>
  <g clip-path="url(#tile)">
    <rect x="28" y="28" width="968" height="968" fill="url(#bg)"/>
    <rect x="28" y="28" width="968" height="968" fill="url(#glow)"/>
    <ellipse cx="512" cy="155" rx="530" ry="330" fill="#FFFFFF" fill-opacity=".05"/>
  </g>
  <rect x="44" y="44" width="936" height="936" rx="214" fill="none" stroke="#FFFFFF" stroke-opacity=".14" stroke-width="3"/>
  <rect width="1024" height="1024" fill="#FFFFFF" mask="url(#pMask)"/>
  <path d="M660 212 L790 342 L660 342 Z" fill="#D6EFB1"/>
  <path d="M660 212 L790 342" fill="none" stroke="#507823" stroke-opacity=".5" stroke-width="2.5"/>
  <polygon points="899,760 832.8,777.8 815,844 797.2,777.8 731,760 797.2,742.2 815,676 832.8,742.2" fill="#DFF6BE"/>
  <circle cx="835" cy="705" r="13" fill="#DFF6BE" fill-opacity=".82"/>
</svg>
"""


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    WEB.mkdir(parents=True, exist_ok=True)
    logo = _render_logo()

    preview = logo.resize((512, 512), Image.LANCZOS)
    preview.save(ASSETS / "paperread-512.png")
    png256 = logo.resize((256, 256), Image.LANCZOS)
    png256.save(ASSETS / "paperread-256.png")

    # Same artwork under two names: the new name busts Windows icon caches,
    # while the old name keeps any pre-existing shortcuts looking current.
    # Use uncompressed BMP frames: Explorer's desktop icon path is stricter
    # about PNG-compressed frames than the Win32 icon-extraction APIs.
    for ico_name in ("paperread-icon.ico", "paperread.ico"):
        png256.save(
            ASSETS / ico_name,
            format="ICO",
            sizes=[
                (256, 256), (128, 128), (96, 96), (64, 64),
                (48, 48), (32, 32), (24, 24), (16, 16),
            ],
            bitmap_format="bmp",
        )

    svg = _logo_svg()
    (ASSETS / "paperread-logo.svg").write_text(svg, encoding="utf-8")
    (WEB / "logo.svg").write_text(svg, encoding="utf-8")
    (WEB / "favicon.svg").write_text(svg, encoding="utf-8")

    for name in (
        "paperread-icon.ico", "paperread.ico", "paperread-512.png",
        "paperread-256.png", "paperread-logo.svg",
    ):
        print("wrote", ASSETS / name)
    print("wrote", WEB / "logo.svg")
    print("wrote", WEB / "favicon.svg")


if __name__ == "__main__":
    main()
