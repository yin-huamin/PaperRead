from __future__ import annotations

import io
import re
from collections import Counter
from pathlib import Path

try:  # PyMuPDF >= 1.24 exposes the pymupdf module name as well
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    import fitz  # type: ignore

from PIL import Image

CAPTION_RE = re.compile(r"^\s*(Fig\.?|Figure)\s*(\d+)\s*[|.:]", re.IGNORECASE)

TOP_BAND_RATIO = 0.055
BOTTOM_BAND_RATIO = 0.95
BODY_MIN_CHARS = 70       # body text blocks are longer than figure labels
BODY_SIZE_TOLERANCE = 0.9  # body text uses the document's dominant font size
SEED_GAP = 90.0           # max gap between a figure's edge and its caption
LABEL_MARGIN = 12.0       # how far figure labels may sit outside the graphics bbox
LABEL_MAX_CHARS = 130     # labels larger than this are treated as body text
PAD = 3.0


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


def _norm_text(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _page_blocks(page):
    """Extract text blocks with bboxes and dominant font sizes.

    Returns (blocks, size_counts). Font sizes are rounded to 0.5 pt and counted
    per non-whitespace character so the document's body font can be inferred.
    """
    blocks: list[dict] = []
    size_counts: Counter = Counter()
    try:
        data = page.get_text("dict", sort=True)
    except TypeError:  # older PyMuPDF
        data = page.get_text("dict")
    for raw in data.get("blocks", []):
        if raw.get("type") != 0:
            continue
        lines = raw.get("lines") or []
        texts: list[str] = []
        local_sizes: Counter = Counter()
        for line in lines:
            line_text = ""
            for span in line.get("spans") or []:
                txt = span.get("text") or ""
                line_text += txt
                if txt.strip():
                    try:
                        size = round(float(span.get("size") or 0) * 2) / 2
                    except (TypeError, ValueError):
                        continue
                    if not 4 <= size <= 20:
                        continue
                    local_sizes[size] += len(txt.strip())
                    size_counts[size] += len(txt.strip())
            texts.append(line_text)
        text = "\n".join(texts)
        norm = _norm_text(text)
        if not norm:
            continue
        first_line = ""
        for t in texts:
            if _norm_text(t):
                first_line = _norm_text(t)
                break
        bbox = fitz.Rect(raw.get("bbox"))
        blocks.append({
            "bbox": bbox,
            "text": text,
            "norm": norm,
            "chars": len(norm),
            "first_line": first_line,
            "size": local_sizes.most_common(1)[0][0] if local_sizes else 0.0,
        })
    blocks.sort(key=lambda b: (b["bbox"].y0, b["bbox"].x0))
    return blocks, size_counts


def _union_rect(rects):
    rect = fitz.Rect(rects[0])
    for r in rects[1:]:
        rect |= r
    return rect


def _is_body_block(block: dict, body_size: float | None) -> bool:
    if block["chars"] < BODY_MIN_CHARS:
        return False
    if body_size is None:
        return True
    return abs(block["size"] - body_size) <= BODY_SIZE_TOLERANCE


def _expand_labels(rect, blocks, lower_limit: float, upper_limit: float, body_size: float | None):
    """Grow a figure box for short labels that sit just outside the graphics."""
    rect = fitz.Rect(rect)
    for _ in range(4):
        changed = False
        for b in blocks:
            r = b["bbox"]
            if r.y1 > lower_limit or r.y0 < upper_limit:
                continue
            if b["chars"] > LABEL_MAX_CHARS:
                continue
            if body_size is not None and _is_body_block(b, body_size):
                continue
            touches = (
                r.x0 < rect.x1 + LABEL_MARGIN
                and r.x1 > rect.x0 - LABEL_MARGIN
                and r.y0 < rect.y1 + LABEL_MARGIN
                and r.y1 > rect.y0 - LABEL_MARGIN
            )
            if not touches:
                continue
            merged = rect | r
            if merged != rect:
                rect = merged
                changed = True
        if not changed:
            break
    return rect


def _find_captions(blocks_by_page) -> list[dict]:
    found: list[dict] = []
    for pno, blocks in enumerate(blocks_by_page):
        for block in blocks:
            first = block["first_line"]
            if not first:
                continue
            match = CAPTION_RE.match(first)
            if not match:
                continue
            if re.search(r"(extended\s+data|supplementary|supplemental)", first, re.I):
                continue
            found.append({
                "number": int(match.group(2)),
                "page": pno + 1,
                "page_index": pno,
                "caption": block["norm"],
                "block": block,
            })
    return found


def _same_page_figure(page, cap: dict, blocks: list[dict], body_size: float | None):
    """Find the complete figure on the caption's page.

    The region reaches from the caption back to the previous body-text block (or
    the top margin) and includes every vector/raster element in that band, so
    large gaps between panels never cut the figure short.
    """
    cap_box = cap["block"]["bbox"]
    cap_top, cap_bottom = cap_box.y0, cap_box.y1
    top_limit = page.rect.height * TOP_BAND_RATIO
    bottom_limit = page.rect.height * BOTTOM_BAND_RATIO
    elements = _graphics_elements(page)

    def above() -> fitz.Rect | None:
        candidates = [r for r in elements if r.y1 <= cap_top + 1.5]
        if not candidates:
            return None
        if cap_top - max(r.y1 for r in candidates) > SEED_GAP:
            return None
        top_bound = top_limit
        for b in blocks:
            if b["bbox"].y1 <= cap_top + 2 and b["bbox"].y0 >= top_limit and _is_body_block(b, body_size):
                top_bound = max(top_bound, b["bbox"].y1 + 3)
        band = [r for r in candidates if r.y1 > top_bound]
        if not band:
            return None
        if cap_top - max(r.y1 for r in band) > SEED_GAP:
            return None
        rect = _union_rect(band)
        rect = _expand_labels(rect, blocks, cap_top - 1.5, top_bound, body_size)
        return fitz.Rect(rect.x0 - PAD, rect.y0 - PAD, rect.x1 + PAD, min(rect.y1 + PAD, cap_top - 1.5))

    def below() -> fitz.Rect | None:
        candidates = [r for r in elements if r.y0 >= cap_bottom - 1.5]
        if not candidates:
            return None
        if min(r.y0 for r in candidates) - cap_bottom > SEED_GAP:
            return None
        # Captions at the top of a page usually belong to the previous page.
        if cap_top < page.rect.height * 0.35:
            return None
        # If another caption sits below, the graphics belong to that caption.
        for b in blocks:
            if b is cap["block"]:
                continue
            if b["bbox"].y0 > cap_bottom + 2 and CAPTION_RE.match(b["first_line"]):
                return None
        bottom_bound = bottom_limit
        for b in blocks:
            if (
                b["bbox"].y0 >= cap_bottom - 2
                and b["bbox"].y1 <= bottom_limit
                and _is_body_block(b, body_size)
            ):
                bottom_bound = min(bottom_bound, b["bbox"].y0 - 3)
        band = [r for r in candidates if r.y0 < bottom_bound]
        if not band:
            return None
        if min(r.y0 for r in band) - cap_bottom > SEED_GAP:
            return None
        rect = _union_rect(band)
        rect = _expand_labels(rect, blocks, bottom_bound, cap_bottom + 1.5, body_size)
        return fitz.Rect(rect.x0 - PAD, max(rect.y0 - PAD, cap_bottom + 1.5), rect.x1 + PAD, rect.y1 + PAD)

    for finder, label in ((above, "above"), (below, "below")):
        rect = finder()
        if rect is not None and rect.width >= 36 and rect.height >= 28:
            return rect, label
    return None


def _body_free_bands(blocks: list[dict], top_limit: float, bottom_limit: float,
                     body_size: float | None) -> list[tuple[float, float]]:
    intervals: list[tuple[float, float]] = []
    for b in blocks:
        r = b["bbox"]
        if r.y1 <= top_limit or r.y0 >= bottom_limit:
            continue
        if not _is_body_block(b, body_size):
            continue
        intervals.append((max(top_limit, r.y0), min(bottom_limit, r.y1)))
    intervals.sort()
    merged: list[tuple[float, float]] = []
    for y0, y1 in intervals:
        if merged and y0 <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], y1))
        else:
            merged.append((y0, y1))
    bands: list[tuple[float, float]] = []
    cursor = top_limit
    for y0, y1 in merged:
        if y0 > cursor + 2:
            bands.append((cursor, y0))
        cursor = max(cursor, y1)
    if cursor < bottom_limit - 2:
        bands.append((cursor, bottom_limit))
    return bands


def _adjacent_page_figure(doc, page_index: int, blocks_by_page, body_size: float | None,
                          caption_pages: set[int], used_pages: set[int]):
    """Find the orphaned figure on a page next to its caption.

    Some layouts place a full-page figure on the page before/after the caption.
    The page is split into vertical bands that contain no body text; the band
    with the largest graphic area is treated as the figure.
    """
    if page_index < 0 or page_index >= doc.page_count:
        return None
    if page_index in caption_pages or page_index in used_pages:
        return None
    page = doc[page_index]
    blocks = blocks_by_page[page_index]
    if any(CAPTION_RE.match(b["first_line"]) for b in blocks):
        return None
    elements = _graphics_elements(page)
    if not elements:
        return None
    top_limit = page.rect.height * TOP_BAND_RATIO
    bottom_limit = page.rect.height * BOTTOM_BAND_RATIO
    best: tuple[float, fitz.Rect] | None = None
    for band_top, band_bottom in _body_free_bands(blocks, top_limit, bottom_limit, body_size):
        if band_bottom - band_top < 60:
            continue
        band_elements = [r for r in elements if r.y0 >= band_top - 2 and r.y1 <= band_bottom + 2]
        if not band_elements:
            continue
        rect = _union_rect(band_elements)
        rect = _expand_labels(rect, blocks, band_bottom, band_top, body_size)
        rect = fitz.Rect(rect.x0 - PAD, max(rect.y0 - PAD, band_top), rect.x1 + PAD, min(rect.y1 + PAD, band_bottom))
        if rect.width < 200 or rect.height < 100:
            continue
        area = rect.width * rect.height
        if best is None or area > best[0]:
            best = (area, rect)
    return best[1] if best else None


def extract_figures(pdf_path: str | Path, out_dir: str | Path, dpi: int = 200) -> list[dict]:
    """Extract complete main-text figures into out_dir/figures/figN.png.

    Each figure is located by its caption ("Fig. N |", "Figure N."). The whole
    figure band is rendered: raster images, vector drawings, and labels. When a
    caption sits on the page next to its figure (common in Nature "Article in
    Press" PDFs), the adjacent page is searched for the orphaned figure.
    """
    pdf_path = Path(pdf_path)
    out_dir = Path(out_dir)
    fig_dir = out_dir / "figures"
    fig_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(str(pdf_path))
    results: list[dict] = []
    seen: set[int] = set()
    try:
        blocks_by_page = []
        size_counts: Counter = Counter()
        for page in doc:
            blocks, counts = _page_blocks(page)
            blocks_by_page.append(blocks)
            size_counts.update(counts)
        body_size = size_counts.most_common(1)[0][0] if size_counts else None

        captions = _find_captions(blocks_by_page)
        captions.sort(key=lambda c: (c["number"], c["page_index"], c["block"]["bbox"].y0))
        caption_pages = {c["page_index"] for c in captions}
        used_adjacent: set[int] = set()

        for cap in captions:
            number = cap["number"]
            if number in seen:
                continue
            caption_page = doc[cap["page_index"]]
            caption_box = cap["block"]["bbox"]
            found = _same_page_figure(caption_page, cap, blocks_by_page[cap["page_index"]], body_size)
            figure_index = cap["page_index"]
            if found is not None:
                rect, _ = found
            else:
                rect = None
                height = caption_page.rect.height
                if caption_box.y0 < height * 0.35:
                    directions = (-1,)
                elif caption_box.y1 > height * 0.65:
                    directions = (1,)
                else:
                    directions = (-1, 1)
                for direction in directions:
                    candidate_index = cap["page_index"] + direction
                    candidate = _adjacent_page_figure(
                        doc, candidate_index, blocks_by_page, body_size,
                        caption_pages, used_adjacent,
                    )
                    if candidate is not None:
                        rect = candidate
                        figure_index = candidate_index
                        used_adjacent.add(candidate_index)
                        break
            if rect is None:
                continue

            page = doc[figure_index]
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
                "page": figure_index + 1,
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
