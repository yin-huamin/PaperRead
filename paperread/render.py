from __future__ import annotations

import html
import re

from .article import (
    BODY_SECTIONS,
    FIG_MARKER_RE,
    FIG_MARKER_RE as FIG_RE,
    build_meta,
    figure_markers,
    parse_article,
    referenced_figures,
)

BLANK_P = '<p style="margin-bottom: 0px;"><span><br></span></p>'
HR_HTML = (
    '<hr style="border-style: solid; border-right-width: 0px; border-bottom-width: 0px; '
    'border-left-width: 0px; border-color: rgba(0, 0, 0, 0.1); transform-origin: 0px 0px; '
    'transform: scale(1, 0.5);">'
)
IMG_STYLE = (
    "width: 100%; max-width: 100%; height: auto !important; display: block; margin: 0 auto;"
)
CAPTION_STYLE = "text-align: center; margin-top: 4px; margin-bottom: 0px;"
CAPTION_SPAN_STYLE = "font-size: 14px; color: rgb(136, 136, 136);"


def _h2(label: str) -> str:
    return (
        '<h2 style="margin-bottom: 0px;"><span style="font-weight: bold;">'
        '<span style="font-size: 17px; color: rgb(64, 118, 0);">'
        f"{html.escape(label)}</span></span></h2>"
    )


def render_inline(text: str) -> str:
    """Render **bold** and ==red== (plus newlines) into inline HTML."""
    out: list[str] = []
    buf: list[str] = []
    i = 0
    n = len(text)

    def flush():
        if buf:
            out.append(html.escape("".join(buf), quote=False))
            buf.clear()

    while i < n:
        if text.startswith("**", i):
            j = text.find("**", i + 2)
            if j != -1 and j > i + 2:
                flush()
                out.append("<strong>" + render_inline(text[i + 2 : j]) + "</strong>")
                i = j + 2
                continue
        if text.startswith("==", i):
            j = text.find("==", i + 2)
            if j != -1 and j > i + 2:
                flush()
                out.append(
                    '<span style="color: rgb(255, 0, 0); font-weight: normal;">'
                    + render_inline(text[i + 2 : j])
                    + "</span>"
                )
                i = j + 2
                continue
        if text[i] == "\n":
            flush()
            out.append("<br />")
            i += 1
            continue
        buf.append(text[i])
        i += 1
    flush()
    return "".join(out)


def _decorate_caption(number: int, caption: str) -> str:
    c = (caption or "").strip()
    c = re.sub(r"^图\s*\d+\s*[|｜:：]\s*", "", c).strip()
    if not c or c == f"图{number}":
        return f"图{number}"
    return f"图{number} | {c}"


def _figure_html(number: int, caption: str, img_src, mode: str, warnings: list[str]) -> str:
    caption_line = _decorate_caption(number, caption)
    caption_html = (
        f'<p style="{CAPTION_STYLE}"><span style="{CAPTION_SPAN_STYLE}">'
        f"{html.escape(caption_line, quote=False)}</span></p>"
    )
    if not img_src:
        warnings.append(f"图{number} 没有可用的图片：已在原位置保留图注，请在图片栏替换或重新裁剪。")
        if mode == "copy":
            # Even without an image, keep the caption at the marker position.
            return caption_html
        placeholder = (
            '<section style="text-align: center; margin-bottom: 8px; padding: 26px 14px; '
            'border: 1px dashed #d8b4a6; border-radius: 8px; color: #9b5c42; '
            'background: #fbf5f0; font-size: 14px;">'
            f"缺少图{number}的图片：请在右侧图片栏替换、重新裁剪，或删除该标记"
            "</section>"
        )
        return placeholder + caption_html
    src_attr = html.escape(str(img_src), quote=True)
    image_html = (
        '<section style="text-align: center; margin-bottom: 0px;">'
        f'<img src="{src_attr}" alt="图{number}" style="{IMG_STYLE}" /></section>'
    )
    if caption_html:
        return image_html + caption_html
    return image_html


def _label_line_markdown(line: str):
    """Return markdown for a subheading line, or None if it's a normal paragraph."""
    s = line.strip()
    if not s:
        return None
    # Unexpected markdown subheading inside a section -> bold label
    m = re.match(r"^#{2,6}\s+(.+)$", s)
    if m:
        inner = m.group(1).strip().strip("*").strip()
        if inner:
            return f"**{inner}**"
    if s.startswith("**") and s.endswith("**") and s.count("**") == 2 and len(s) > 4:
        return s
    if re.match(r"^(?:（\d+）|\(\d+\)|\d+[.、)])\s*\*\*[^*]+\*\*\s*$", s):
        return s
    return None


def _render_section_body(label: str, body: str, ctx: dict) -> str:
    warnings = ctx["warnings"]
    out: list[str] = []
    para_lines: list[str] = []
    para_figs: list[tuple[int, str]] = []
    list_type: str | None = None
    list_items: list[str] = []

    def emit_figures(pairs):
        for number, caption in pairs:
            src = ctx["img_src_fn"](number) if number in ctx["figure_numbers"] else None
            out.append(_figure_html(number, caption, src, ctx["mode"], warnings))

    def flush_para():
        nonlocal para_lines, para_figs
        if para_lines:
            text = "\n".join(para_lines).strip()
            if text:
                out.append(
                    '<p style="margin-bottom: 0px;"><span style="font-size: 15px;">'
                    + "&nbsp; &nbsp; "
                    + render_inline(text)
                    + "</span></p>"
                )
        if para_figs:
            emit_figures(para_figs)
        para_lines = []
        para_figs = []

    def flush_list():
        nonlocal list_type, list_items
        if list_type == "ul":
            out.append('<ul class="list-paddingleft-1">')
            for item in list_items:
                out.append(
                    '<li><p style="margin-bottom: 0px;"><span style="font-size: 15px;">'
                    + render_inline(item)
                    + "</span></p></li>"
                )
            out.append("</ul>")
        elif list_type == "ol":
            out.append('<ol class="list-paddingleft-1">')
            for item in list_items:
                out.append(
                    '<li><p style="margin-bottom: 0px;"><span style="font-size: 15px;">'
                    + render_inline(item)
                    + "</span></p></li>"
                )
            out.append("</ol>")
        list_type = None
        list_items = []

    for raw_line in (body or "").split("\n"):
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_para()
            flush_list()
            continue

        lm = re.match(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$", line)
        if lm:
            flush_para()
            ltype = "ul" if lm.group(2) in "-*+" else "ol"
            if list_type != ltype:
                flush_list()
                list_type = ltype
            item_text = lm.group(3).strip()
            # Image markers inside lists are not expected; strip but warn if present.
            if FIG_RE.search(item_text):
                warnings.append("列表项里出现了图片标记，已忽略；请把图片标记单独放一行。")
                item_text = FIG_RE.sub("", item_text).strip()
            list_items.append(item_text)
            continue

        # A line that contains only one or more image markers
        if FIG_RE.search(stripped):
            residual = FIG_RE.sub("", stripped).strip()
            if not residual:
                flush_para()
                flush_list()
                emit_figures(figure_markers(stripped))
                continue

        label_md = _label_line_markdown(stripped)
        if label_md is not None:
            flush_para()
            flush_list()
            out.append(
                '<p style="margin-bottom: 0px;"><span style="font-size: 15px;">'
                + render_inline(label_md)
                + "</span></p>"
            )
            continue

        # Normal paragraph line
        flush_list()
        if FIG_RE.search(stripped):
            figs = figure_markers(stripped)
            residual = FIG_RE.sub("", stripped).strip()
            if residual:
                para_lines.append(residual)
            para_figs.extend(figs)
        else:
            para_lines.append(stripped)

    flush_para()
    flush_list()
    return "".join(out)


def render_article(
    markdown_text: str,
    cfg: dict,
    figure_numbers,
    img_src_fn,
    mode: str = "preview",
    fallback_title: str = "",
) -> dict:
    parsed = parse_article(markdown_text or "", fallback_title=fallback_title)
    warnings = list(parsed.get("warnings", []))
    figure_numbers = set(figure_numbers or [])
    ctx = {
        "warnings": warnings,
        "img_src_fn": img_src_fn,
        "figure_numbers": figure_numbers,
        "mode": mode,
    }

    parts: list[str] = []
    rendered_sections = []
    for label in BODY_SECTIONS:
        if label not in parsed["sections"]:
            continue
        rendered_sections.append(label)
        parts.append(_h2(label))
        parts.append(_render_section_body(label, parsed["sections"][label], ctx))
        parts.append(BLANK_P)

    if not rendered_sections:
        warnings.append("没有可渲染的正文栏目，请检查模型输出或手动添加二级标题。")

    hr = (
        '<section style="margin-bottom: 0px;">'
        + HR_HTML
        + '<p style="margin-bottom: 0px;"><strong style="letter-spacing: 0.034em;">'
        '<span style="font-size: 15px;">声明：</span></strong></p>'
        '<p style="margin-bottom: 0px;"><span style="font-size: 15px;">'
        + html.escape(cfg.get("disclaimer", ""), quote=False)
        + "</span></p>"
        + BLANK_P
        + "</section>"
    )
    parts.append(hr)

    meta = build_meta(parsed, cfg, fallback_title=fallback_title)
    referenced = referenced_figures(markdown_text or "")
    missing = sorted(n for n in referenced if n not in figure_numbers)
    meta["used_figures"] = sorted(set(referenced))
    meta["missing_figures"] = missing
    meta["fields"] = parsed.get("fields", {})
    meta["sections_present"] = [s for s in parsed["sections"].keys()]
    meta["missing_sections"] = parsed.get("missing_sections", [])

    return {
        "html": "".join(parts),
        "meta": meta,
        "warnings": warnings,
    }


def _plain_markdown(text: str) -> str:
    s = text or ""
    s = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)

    def _figure_plain(m):
        number = m.group(1)
        caption = (m.group(2) or "").strip()
        caption = re.sub(r"^图\s*\d+\s*[|｜:：]\s*", "", caption).strip()
        return f"【图{number}：{caption}】" if caption else f"【图{number}】"

    s = FIG_MARKER_RE.sub(_figure_plain, s)
    s = re.sub(r"^\s{0,3}#{1,6}\s*", "", s, flags=re.M)
    s = re.sub(r"^\s{0,3}>\s?", "", s, flags=re.M)
    s = s.replace("**", "").replace("==", "")
    s = re.sub(r"\s*`([^`]*)`\s*", r"\1", s)
    return s.strip()


def plain_text_from_markdown(markdown_text: str) -> str:
    parsed = parse_article(markdown_text or "")
    lines = []
    title = parsed.get("title")
    if title:
        lines.append(title)
        lines.append("")
    for label in BODY_SECTIONS:
        body = parsed["sections"].get(label)
        if body is None:
            continue
        lines.append(label)
        lines.append(_plain_markdown(body))
        lines.append("")
    return "\n".join(lines).strip() + "\n"


STANDALONE_CSS = """
* { box-sizing: border-box; }
html, body { margin: 0; padding: 0; }
body {
  background: #f2f3f0;
  color: #181818;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
    "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
  -webkit-font-smoothing: antialiased;
}
.page { width: 100%; max-width: 677px; margin: 0 auto; background: #ffffff;
  padding: 34px 24px 64px; min-height: 100vh; }
.article-title { font-size: 23px; line-height: 1.45; font-weight: 600;
  margin: 0 0 10px; letter-spacing: 0.01em; }
.byline { font-size: 14px; color: #8a8a8a; margin: 0 0 26px; }
.article-body { font-size: 15px; line-height: 1.75; color: #161616;
  word-break: break-word; }
.article-body p { margin: 10px 0 0; }
.article-body h2 { line-height: 1.5; }
.article-body ul, .article-body ol { margin: 10px 0 0; padding-left: 26px; }
.article-body li { margin: 4px 0; }
.article-body section[style*="text-align: center"] { margin-top: 14px; }
.article-body img { max-width: 100%; height: auto; }
.article-body hr { margin: 22px 0 14px; }
@media (max-width: 520px) {
  .page { padding: 24px 18px 48px; }
  .article-title { font-size: 21px; }
}
"""


def _standalone_html(title: str, body_html: str, cfg: dict) -> str:
    title_html = html.escape(title or "", quote=False)
    byline = " · ".join(x for x in [cfg.get("author", "").strip(), cfg.get("account_name", "").strip()] if x)
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title_html}</title>\n<style>{STANDALONE_CSS}</style>\n</head>\n<body>\n"
        '<main class="page">\n'
        f'<h1 class="article-title">{title_html}</h1>\n'
        + (f'<div class="byline">{html.escape(byline, quote=False)}</div>\n' if byline else "")
        + f'<div class="article-body">\n{body_html}\n</div>\n'
        "</main>\n</body>\n</html>\n"
    )


# Re-exported helper for API layers that only need the HTML fragment and meta
__all__ = [
    "render_article",
    "plain_text_from_markdown",
    "_standalone_html",
    "STANDALONE_CSS",
    "render_inline",
]
