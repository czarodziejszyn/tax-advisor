"""Extract body-text lines from ISAP consolidated-text PDFs (Kancelaria Sejmu "ujednolicony" layout).

Layout facts (A4, points; exact margins differ between PDFs, so they are detected per page):
- body text: 12pt; left margin and indent differ per PDF (57/82 for PIT, 71/97 for ryczałt)
- page header ("©Kancelaria Sejmu", "s. N/M") above a full-width rule; date footer ("2026-09-16") below body
- "Opracowano na podstawie" sidebar on page 1 at x≥475 (10pt)
- tables: 10pt cells inside the body area (kept, cells joined with " | ")
- footnotes: below a short (~144pt) rule at the left margin, 10pt text with superscript markers (dropped)
"""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pymupdf

BODY_MIN_SIZE = 9.5
TABLE_MAX_SIZE = 11.0
SUPERSCRIPT_FLAG = 1
BODY_MAX_X = 473.0
SAME_LINE_TOLERANCE = 2.5

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(slots=True)
class Line:
    text: str
    x0: float
    bold: bool
    page: int
    table: bool = False


def _body_bounds(page: pymupdf.Page, spans: list[dict]) -> tuple[float, float]:
    """(top, bottom) of the body area: below the header rule, above the footnote rule / date footer."""
    width = page.rect.width
    hlines = [d["rect"] for d in page.get_drawings() if d["rect"].height < 2 and d["rect"].width > 50]
    header_rules = [r.y0 for r in hlines if r.width > width * 0.6 and r.y0 < 120]
    top = (max(header_rules) if header_rules else 60.0) + 2

    dates = [s["bbox"][1] for s in spans if _DATE_RE.match(s["text"].strip()) and s["bbox"][1] > 700]
    bottom = (min(dates) if dates else page.rect.height - 60) - 2

    # Footnote separator: short rule starting at the left text margin, with only small text below it.
    body_x = [s["bbox"][0] for s in spans if s["size"] >= TABLE_MAX_SIZE]
    left = min(body_x) if body_x else 57.0
    for r in sorted(hlines, key=lambda r: r.y0):
        if 120 <= r.width <= 170 and abs(r.x0 - left) < 6 and top < r.y0 < bottom:
            below = [s for s in spans if r.y0 < s["bbox"][1] < bottom]
            if below and all(s["size"] < TABLE_MAX_SIZE for s in below):
                bottom = r.y0
                break
    return top, bottom


def _span_is_body(span: dict, top: float, bottom: float) -> bool:
    x0, y0, _, _ = span["bbox"]
    return (
        span["size"] >= BODY_MIN_SIZE
        and not span["flags"] & SUPERSCRIPT_FLAG
        and x0 < BODY_MAX_X
        and top < y0 < bottom
        and span["text"].strip() != ""
    )


def extract_lines(pdf_path: Path) -> list[Line]:
    """Return body lines in reading order. Visual lines split into several PDF lines
    (e.g. the "1)" label and its text) are merged by y-coordinate."""
    doc = pymupdf.open(pdf_path)
    out: list[Line] = []
    for page_no, page in enumerate(doc):
        blocks = page.get_text("dict")["blocks"]
        all_spans = [s for b in blocks for ln in b.get("lines", []) for s in ln["spans"] if s["text"].strip()]
        top, bottom = _body_bounds(page, all_spans)
        raw: list[tuple[float, float, str, bool, bool]] = []  # (y, x, text, bold, table)
        for block in blocks:
            for line in block.get("lines", []):
                spans = [s for s in line["spans"] if _span_is_body(s, top, bottom)]
                if not spans:
                    continue
                text = "".join(s["text"] for s in spans)
                bold = "Bold" in spans[0]["font"] or bool(spans[0]["flags"] & 16)
                table = spans[0]["size"] < TABLE_MAX_SIZE
                raw.append((spans[0]["bbox"][1], spans[0]["bbox"][0], text, bold, table))
        raw.sort(key=lambda r: (r[0], r[1]))

        merged: list[list] = []  # [y, x0, text, bold, table]
        for y, x, text, bold, table in raw:
            if merged and abs(merged[-1][0] - y) <= SAME_LINE_TOLERANCE:
                sep = " | " if table and merged[-1][4] else " "
                merged[-1][2] = merged[-1][2].rstrip() + sep + text.strip()
            else:
                merged.append([y, x, text, bold, table])
        for _, x, text, bold, table in merged:
            text = re.sub(r"[ \t\u00a0]+", " ", text).strip()
            if text:
                out.append(Line(text=text, x0=x, bold=bold, page=page_no + 1, table=table))
    return out


def extract_consolidated_date(pdf_path: Path) -> date | None:
    """The footer of each page carries the date the consolidated text was prepared (e.g. 2026-09-16)."""
    page = pymupdf.open(pdf_path)[0]
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                t = span["text"].strip()
                if _DATE_RE.match(t):
                    return date.fromisoformat(t)
    return None
