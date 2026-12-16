from __future__ import annotations

import re

SECTION_ORDER = [
    "题目",
    "导读",
    "文献信息",
    "摘要概述",
    "研究方法",
    "主要研究结果",
    "创新点",
    "局限性",
    "结语",
]
BODY_SECTIONS = SECTION_ORDER[1:]
FIELD_NAMES = ["论文题目", "发布日期", "期刊", "作者", "主要单位", "DOI"]
FIELD_NAMES_LOOSE = {name.lower(): name for name in FIELD_NAMES}

MD_HEADING_RE = re.compile(r"^\s{0,3}#{2,4}\s*(.+?)\s*$")
BOLD_HEADING_RE = re.compile(r"^\s*\*\*(.+?)\*\*\s*[:：]?\s*(.*?)\s*$")
PLAIN_HEADING_RE = re.compile(r"^\s*(题目|导读|文献信息|摘要概述|研究方法|主要研究结果|创新点|局限性|结语)\s*[:：]?\s*$")
FIG_MARKER_RE = re.compile(r"\[\[\s*FIG\s*[:：]\s*(\d+)\s*(?:\|\s*(.*?)\s*)?\]\]", re.IGNORECASE)
DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\]\)>\"']+")


def _strip_fences(text: str) -> str:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    for line in lines:
        if re.match(r"^\s*```", line):
            continue
        out.append(line)
    return "\n".join(out)


def _clean_label(label: str) -> str:
    s = label.strip()
    s = s.strip("*").strip()
    s = re.sub(r"^\s*#+\s*", "", s)
    s = s.rstrip(":：").strip()
    return s


def _heading_match(line: str, allow_bold: bool, allow_plain: bool):
    """Return (label, remainder) when this line is a known section heading."""
    m = MD_HEADING_RE.match(line)
    if m:
        raw = m.group(1)
        label = _clean_label(raw)
        # The whole heading may contain a colon with content, e.g. ## 题目：xxx
        if "：" in label or ":" in label:
            for sep in ("：", ":"):
                if sep in label:
                    left, right = label.split(sep, 1)
                    left_clean = _clean_label(left)
                    if left_clean in SECTION_ORDER:
                        return left_clean, right.strip()
        if label in SECTION_ORDER:
            return label, ""
        # heading with inline content like "## 题目 xxx"? not supported
        return None
    if allow_bold:
        s = line.strip()
        m = re.match(r"^\*\*([^*]+?)\*\*\s*[:：]?\s*(.*?)\s*$", s)
        if m:
            label = _clean_label(m.group(1))
            if label in SECTION_ORDER:
                return label, m.group(2).strip()
    if allow_plain:
        m = PLAIN_HEADING_RE.match(line)
        if m:
            return m.group(1), ""
    return None


def _detect_headings(lines: list[str]):
    # Prefer Markdown ## headings
    for allow_bold, allow_plain in ((False, False), (True, False), (True, True)):
        hits = []
        for idx, line in enumerate(lines):
            res = _heading_match(line, allow_bold=allow_bold, allow_plain=allow_plain)
            if res:
                hits.append((idx, res[0], res[1]))
        if len(hits) >= 2:
            return hits
    return []


def parse_article(raw: str, fallback_title: str = "") -> dict:
    text = _strip_fences(raw or "")
    lines = text.split("\n")
    hits = _detect_headings(lines)
    sections: dict[str, str] = {}
    warnings: list[str] = []
    order_seen: list[str] = []

    if not hits:
        return {
            "sections": {},
            "title": fallback_title.strip(),
            "fields": {},
            "doi": "",
            "warnings": ["没有识别到栏目标题（需要 9 个二级标题）。"],
            "missing_sections": SECTION_ORDER[:],
            "preamble": text.strip(),
        }

    preamble = "\n".join(lines[: hits[0][0]]).strip()
    if preamble:
        warnings.append("首个栏目之前有额外文字，已忽略。")

    for hi, (idx, label, remainder) in enumerate(hits):
        end = hits[hi + 1][0] if hi + 1 < len(hits) else len(lines)
        body_lines = []
        if remainder:
            body_lines.append(remainder)
        body_lines.extend(lines[idx + 1 : end])
        body = "\n".join(body_lines).strip("\n")
        if label in sections:
            warnings.append(f"栏目「{label}」重复出现，后一次已合并到前一次。")
            sections[label] = (sections[label] + "\n\n" + body).strip("\n")
        else:
            sections[label] = body
            order_seen.append(label)

    missing = [s for s in SECTION_ORDER if s not in sections]
    if missing:
        warnings.append("缺少栏目：" + "、".join(missing))

    # Title
    title = ""
    title_body = sections.get("题目", "").strip()
    if title_body:
        for line in title_body.splitlines():
            line = line.strip()
            if not line:
                continue
            line = re.sub(r"^\s*题目\s*[:：]\s*", "", line)
            line = line.strip().strip("*").strip()
            if line:
                title = line
                break
    if not title:
        title = fallback_title.strip()
        if "题目" in sections:
            warnings.append("「题目」栏为空。")
    elif title_body and len(title_body.splitlines()) > 1 and title_body.count("|") == 0:
        # Multi-line title: collapse continuation lines if they don't look like a section start
        rest = "".join(l.strip() for l in title_body.splitlines()[1:] if l.strip())
        if rest:
            title = (title + " " + rest).strip()

    # Literature info fields
    fields: dict[str, str] = {}
    info_body = sections.get("文献信息", "")
    for raw_line in info_body.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"^[-*+•]\s*", "", line)
        line = re.sub(r"^\d+[.、)]\s*", "", line)
        m = re.match(r"^\*\*(.+?)\*\*\s*[:：]\s*(.*)$", line)
        if not m:
            m = re.match(r"^\*\*(.+?)[:：]\*\*\s*(.*)$", line)
        if not m:
            m = re.match(r"^([^:：]{1,30}?)\s*[:：]\s*(.*)$", line)
        if not m:
            continue
        label = re.sub(r"\s+", "", _clean_label(m.group(1)))
        value = m.group(2).strip()
        canonical = FIELD_NAMES_LOOSE.get(label.lower())
        if canonical:
            fields[canonical] = value
    if "文献信息" in sections:
        missing_fields = [f for f in FIELD_NAMES if not fields.get(f)]
        if missing_fields:
            warnings.append("文献信息缺少字段：" + "、".join(missing_fields))

    doi = extract_doi(fields.get("DOI", ""))
    if "文献信息" in sections and not doi:
        warnings.append("没有找到 DOI，无法生成原文链接。")

    if order_seen != [s for s in SECTION_ORDER if s in order_seen]:
        warnings.append("栏目顺序与约定不一致。")

    return {
        "sections": sections,
        "title": title,
        "fields": fields,
        "doi": doi,
        "warnings": warnings,
        "missing_sections": missing,
        "preamble": preamble,
        "order_seen": order_seen,
    }


def extract_doi(text: str) -> str:
    if not text:
        return ""
    text = str(text).strip()
    m = DOI_RE.search(text)
    if not m:
        return ""
    doi = m.group(0).strip().rstrip(".,;，。；)]}>")
    return doi


def figure_markers(text: str) -> list[tuple[int, str]]:
    return [(int(m.group(1)), (m.group(2) or "").strip()) for m in FIG_MARKER_RE.finditer(text or "")]


def referenced_figures(text: str) -> list[int]:
    return sorted({n for n, _ in figure_markers(text)})


def build_meta(parsed: dict, cfg: dict, fallback_title: str = "") -> dict:
    title = parsed.get("title") or fallback_title
    fields = parsed.get("fields", {})
    doi = parsed.get("doi", "")
    return {
        "title": title,
        "author": cfg.get("author", ""),
        "digest": title,
        "original_url": f"https://doi.org/{doi}" if doi else "",
        "doi": doi,
        "fields": fields,
    }


def section_title_order_present(parsed: dict) -> bool:
    return all(s in parsed.get("sections", {}) for s in SECTION_ORDER)
