from __future__ import annotations

import io
import re
from pathlib import Path

try:  # PyMuPDF >= 1.24 exposes the pymupdf module name as well
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore

from PIL import Image

CAPTION_RE = re.compile(r"^\s*(Fig\.?|Figure)\s*(\d+)\s*[|.:]", re.IGNORECASE)

TOP_BAND_RATIO = 0.055
BOTTOM_BAND_RATIO = 0.95
SEED_GAP = 65.0          # max gap between a figure's bottom and its caption's top
CHAIN_GAP = 24.0         # max gap between graphic elements that belong together
LABEL_MARGIN = 12.0      # how far figure labels may sit outside the graphics bbox


class FigureExtractionError(RuntimeError):
    pass


def extract_text(pdf_path: str | Path) -> str:
    doc = fitz.open(str(pdf_path))
    try:
        parts: list[str] = []
        for i, page in enumerate(doc):
            parts.append(f"\n===== 第 {i + 1} 页 =====\n")
            parts.append(page.get_text("text"))
        return "".join(parts)
    finally:
        doc.close()


def _inside_content_band(r, page) -> bool:
    top_limit = page.rect.height * TOP_BAND_RATIO
    bottom_limit = page.rect.height * BOTTOM_BAND_RATIO
    return r.y1 >= top_limit and r.y0 <= bottom_limit


def _graphics_elements(page) -> list:
    """Return candidate graphic rectangles (drawings + images), in page points."""
    page_area = abs(page.rect)
    top_limit = page.rect.height * TOP_BAND_RATIO
    bottom_limit = page.rect.height * BOTTOM_BAND_RATIO
    elements: list = []

    try:
        drawings = page.get_drawings()
    except Exception:
        drawings = []
    for d in drawings:
        try:
            r = fitz.Rect(d["rect"])
        except Exception:
            continue
        if not r.is_valid or r.is_empty:
            continue
        if r.width < 0.2 and r.height < 0.2:
            continue
        if r.get_area() > page_area * 0.85:
            continue
        if r.y1 < top_limit or r.y0 > bottom_limit:
            continue
        elements.append(r)

    try:
        images = page.get_image_info(xrefs=True)
    except Exception:
        images = []
    for im in images:
        try:
            r = fitz.Rect(im["bbox"])
        except Exception:
            continue
        if not r.is_valid or r.width <= 1 or r.height <= 1:
            continue
        if r.y1 < top_limit or r.y0 > bottom_limit:
            continue
        elements.append(r)
    return elements


def _cluster_graphics(caption_top: float, caption_bottom: float, elements: list):
    """Find the graphic cluster directly above (or below) a caption."""
    above = [r for r in elements if r.y1 <= caption_top + 1.5]
    above.sort(key=lambda r: r.y1, reverse=True)
    cluster = None
    for r in above:
        if cluster is None:
            if caption_top - r.y1 > SEED_GAP:
                break
            cluster = fitz.Rect(r)
        else:
            if r.y1 >= cluster.y0 - CHAIN_GAP:
                cluster |= r
            else:
                break
    if cluster is not None:
        return cluster, "above"

    # Fallback: some journals put captions above the figure
    below = [r for r in elements if r.y0 >= caption_bottom - 1.5]
    below.sort(key=lambda r: r.y0)
    cluster = None
    for r in below:
        if cluster is None:
            if r.y0 - caption_bottom > SEED_GAP:
                break
            cluster = fitz.Rect(r)
        else:
            if r.y0 <= cluster.y1 + CHAIN_GAP:
                cluster |= r
            else:
                break
    if cluster is not None:
        return cluster, "below"
    return None, None


def _expand_with_labels(cluster, blocks, caption_top: float, top_limit: float):
    """Grow the box for short figure labels that sit just outside the graphics."""
    rect = fitz.Rect(cluster)
    for _ in range(4):
        changed = False
        for b in blocks:
            if b[6] != 0:
                continue
            txt = (b[4] or "").strip()
            if not txt:
                continue
            r = fitz.Rect(b[0], b[1], b[2], b[3])
            if r.y0 >= caption_top - 2 or r.y1 <= top_limit:
                continue
            touches = (
                r.x0 < rect.x1 + LABEL_MARGIN
                and r.x1 > rect.x0 - LABEL_MARGIN
                and r.y0 < rect.y1 + LABEL_MARGIN
                and r.y1 > rect.y0 - LABEL_MARGIN
            )
            if not touches:
                continue
            # Body text is long; figure labels are short.
            if len(re.sub(r"\s+", " ", txt)) > 70:
                continue
            new_rect = rect | r
            if new_rect != rect:
                rect = new_rect
                changed = True
        if not changed:
            break
    return rect


def _find_captions(doc):
    found = []
    for pno, page in enumerate(doc):
        try:
            blocks = page.get_text("blocks", sort=True)
        except TypeError:  # older PyMuPDF
            blocks = page.get_text("blocks")
        for bi, b in enumerate(blocks):
            if b[6] != 0:
                continue
            txt = (b[4] or "").strip()
            if not txt:
                continue
            first = txt.splitlines()[0].strip()
            m = CAPTION_RE.match(first)
            if not m:
                continue
            if re.search(r"(extended\s+data|supplementary|supplemental)", first, re.I):
                continue
            number = int(m.group(2))
            found.append({
                "number": number,
                "page": pno + 1,
                "page_index": pno,
                "caption": re.sub(r"\s+", " ", txt).strip(),
                "block": b,
                "blocks": blocks,
            })
    return found


def extract_figures(pdf_path: str | Path, out_dir: str | Path, dpi: int = 200) -> list[dict]:
    """Extract main-text figures into out_dir/figures/figN.png.

    Each figure is located by its caption ("Fig. N |", "Figure N.") and the
    graphic cluster/vector drawing immediately above it is rendered from the
    page, so both raster and vector figures work.
    """
    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(str(pdf_path))
    results: list[dict] = []
    seen: set[int] = set()
    try:
        captions = _find_captions(doc)
        captions.sort(key=lambda c: (c["page_index"], c["block"][1]))
        for cap in captions:
            number = cap["number"]
            if number in seen:
                continue
            page = doc[cap["page_index"]]
            blocks = cap["blocks"]
            cap_block = cap["block"]
            cap_top = float(cap_block[1])
            cap_bottom = float(cap_block[3])
            top_limit = page.rect.height * TOP_BAND_RATIO

            elements = _graphics_elements(page)
            cluster, where = _cluster_graphics(cap_top, cap_bottom, elements)
            if cluster is None:
                continue

            if where == "above":
                cluster = _expand_with_labels(cluster, blocks, cap_top, top_limit)
            # pad, but never include the caption
            pad = 3.0
            rect = fitz.Rect(
                cluster.x0 - pad,
                cluster.y0 - pad,
                cluster.x1 + pad,
                cluster.y1 + pad,
            )
            if where == "above":
                rect.y1 = min(rect.y1, cap_top - 1.5)
            else:
                rect.y0 = max(rect.y0, cap_bottom + 1.5)
            rect = rect & page.rect
            if rect.width < 36 or rect.height < 28:
                continue

            zoom = dpi / 72.0
            try:
                pix = page.get_pixmap(clip=rect, matrix=fitz.Matrix(zoom, zoom), alpha=False)
            except Exception:
                continue
            filename = f"fig{number}.png"
            target = fig_dir / filename
            pix.save(str(target))
            if not target.exists() or target.stat().st_size < 500:
                continue

            seen.add(number)
            results.append({
                "number": number,
                "page": cap["page"],
                "file": f"figures/{filename}",
                "width": int(pix.width),
                "height": int(pix.height),
                "bbox": [round(rect.x0, 2), round(rect.y0, 2), round(rect.x1, 2), round(rect.y1, 2)],
                "page_size": [round(page.rect.width, 2), round(page.rect.height, 2)],
                "caption": cap["caption"][:600],
                "source": "auto",
            })
    finally:
        doc.close()

    results.sort(key=lambda f: f["number"])
    return results


def recrop_figure(pdf_path: str | Path, page_no: int, rect_norm, out_path: str | Path, dpi: int = 200) -> tuple[int, int]:
    """Render a crop from a page using normalized [x0,y0,x1,y1] coordinates."""
    if not (isinstance(rect_norm, (list, tuple)) and len(rect_norm) == 4):
        raise ValueError("裁剪区域格式不正确")
    x0, y0, x1, y1 = [float(v) for v in rect_norm]
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("裁剪区域超出页面范围")
    if (x1 - x0) < 0.03 or (y1 - y0) < 0.02:
        raise ValueError("裁剪区域太小")
    doc = fitz.open(str(pdf_path))
    try:
        page = doc[int(page_no) - 1]
    except Exception as exc:
        raise ValueError("页码超出范围") from exc
    try:
        w, h = page.rect.width, page.rect.height
        clip = fitz.Rect(x0 * w, y0 * h, x1 * w, y1 * h)
        zoom = dpi / 72.0
        pix = page.get_pixmap(clip=clip, matrix=fitz.Matrix(zoom, zoom), alpha=False)
        Path(out_path).parent.mkdir(parents=True, exist_ok=True)
        pix.save(str(out_path))
        return int(pix.width), int(pix.height)
    finally:
        doc.close()


def render_page_jpeg(pdf_path: str | Path, page_no: int, dpi: int = 130) -> bytes:
    doc = fitz.open(str(pdf_path))
    try:
        page = doc[int(page_no) - 1]
        zoom = dpi / 72.0
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=88)
        return buf.getvalue()
    finally:
        doc.close()


def save_replacement_image(data: bytes, out_path: str | Path) -> tuple[int, int]:
    """Validate an uploaded image and store it as PNG (white background)."""
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as exc:
        raise ValueError("无法识别的图片文件") from exc
    if im.width < 20 or im.height < 20:
        raise ValueError("图片尺寸太小")
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[-1])
        im = bg
    else:
        im = im.convert("RGB")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, format="PNG", optimize=True)
    return im.width, im.height


def _default_cover_rect(width: int, height: int, ratio: float):
    """Default 2.35:1 crop: full width, anchored at the top (like the reference)."""
    if width <= 0 or height <= 0:
        return (0.0, 0.0, 1.0, 1.0)
    if width / height >= ratio:
        # wider than target: keep full height, crop width centred
        new_w = int(round(height * ratio))
        x0 = max(0, (width - new_w) // 2)
        return (x0 / width, 0.0, (x0 + new_w) / width, 1.0)
    # taller than target: keep full width, take a top band
    new_h = int(round(width / ratio))
    new_h = min(new_h, height)
    return (0.0, 0.0, 1.0, new_h / height)


def make_cover(src_image: str | Path, out_path: str | Path, ratio: float = 2.35, rect_norm=None) -> dict:
    im = Image.open(src_image)
    im.load()
    if im.mode != "RGB":
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        else:
            im = im.convert("RGB")
    w, h = im.size
    if rect_norm is None:
        rect_norm = list(_default_cover_rect(w, h, ratio))
    x0, y0, x1, y1 = [float(v) for v in rect_norm]
    if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
        raise ValueError("裁剪区域超出图片范围")
    if (x1 - x0) < 0.1 or (y1 - y0) < 0.05:
        raise ValueError("裁剪区域太小")
    box = (int(round(x0 * w)), int(round(y0 * h)), int(round(x1 * w)), int(round(y1 * h)))
    cropped = im.crop(box)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cropped.save(out, format="JPEG", quality=92, optimize=True, subsampling=0)
    return {
        "width": cropped.width,
        "height": cropped.height,
        "rect": [round(v, 4) for v in (x0, y0, x1, y1)],
        "ratio": round(cropped.width / cropped.height, 4) if cropped.height else None,
    }


def image_size(path: str | Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def image_to_data_uri(path: str | Path, max_width: int = 1080, quality: int = 88) -> str:
    """Compact JPEG data URI for the clipboard / standalone HTML payloads."""
    import base64

    with Image.open(path) as im:
        im.load()
        if im.mode != "RGB":
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
        if im.width > max_width:
            new_h = max(1, int(round(im.height * max_width / im.width)))
            im = im.resize((max_width, new_h), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=quality, optimize=True, subsampling=0)
        data = buf.getvalue()
    return "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
