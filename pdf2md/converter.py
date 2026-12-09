"""PDF -> Markdown conversion engine built on PyMuPDF (MuPDF, C core).

Pipeline per document
---------------------
1. Extract   spans per page (ligatures expanded, whitespace preserved), drop
             fake-bold overprints, carve out detected tables and images.
             Pages whose text is unmappable (or that are scans) go to OCR.
2. Analyse   body font size -> heading levels; doc-wide bold/mono usage.
3. Clean     repeated running headers/footers and page numbers.
4. Order     blocks into reading order (two-column layouts detected).
5. Rebuild   paragraphs from visual lines: indentation, vertical gaps and
             "did the next word fit?" decide paragraph vs. line breaks;
             hyphenated words are re-joined using the document's own vocabulary.
6. Stitch    paragraphs that continue across a page break.
7. Render    CommonMark/GFM with every special character escaped, then verify
             that all source letters/digits appear in the output.
"""
from __future__ import annotations

import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from itertools import groupby
from pathlib import Path

import pymupdf

from .ocr import (AUTO_LANGUAGE, FORCE_DETECT, detection_language, find_tessdata,
                  missing_ocr_languages, recognize_unicode_page)
from .text import alnum_counter, clean, collapse_spaces, garbled_ratio, is_cjk

__all__ = ["Options", "Report", "Result", "PasswordError", "convert", "convert_to_dict"]

TEXT_FLAGS = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP

GLYPH_BULLETS = frozenset("•●○◦▪▫■□‣⁃∙·➢➤►▶✓✔❖◆◇")
TERMINAL = tuple(".!?:;\"”’)]}।॥")
HYPHENS = ("-", "‐")
HYPHEN_PREFIXES = frozenset(
    "non pre post re co anti self ex sub inter intra multi semi quasi well cross "
    "counter over under mid pro vice half all high low long short full wide de un "
    "bi tri twenty thirty forty fifty sixty seventy eighty ninety".split()
)

_PAGE_NUMBER = re.compile(
    r"^(?:page|pg\.?|p\.)?\s*[-–—(\[]?\s*\d{1,4}\s*[-–—)\]]?\s*(?:(?:of|/)\s*\d{1,4})?$", re.I
)
_ROMAN = re.compile(r"^[ivxlcdm]{1,7}$", re.I)
_WORD = re.compile(r"[^\W\d_]+(?:[-‐][^\W\d_]+)*")
_TAIL_WORD = re.compile(r"[^\W\d_]+$")
_HEAD_WORD = re.compile(r"[^\W\d_]+")
_ESCAPE = re.compile(r"([\\`*_\[\]<>~|$])")
_ENTITY = re.compile(r"&(?=#?[A-Za-z0-9]+;)")
_ORDERED = re.compile(r"^(\d{1,9})([.)])(?=\s|$)")
_IMAGE_MD = re.compile(r"!\[\]\(<[^>]*>\)")
_MARKER = re.compile(r"<!-- page \d+ -->")
_WEB_IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp", "bmp"}
_OCR_SCRIPT_BLOCKS = {
    "hin": ("\u0900", "\u097f"),  # Devanagari
    "kan": ("\u0c80", "\u0cff"),  # Kannada
}

# --------------------------------------------------------------------------- #
# Public data types
# --------------------------------------------------------------------------- #
class PasswordError(RuntimeError):
    pass


@dataclass
class Options:
    ocr: str = "auto"              # auto | off | force | force-detect
    ocr_language: str = AUTO_LANGUAGE  # automatic, or Tesseract codes such as "eng+kan"
    ocr_dpi: int = 300
    remove_headers: bool = True    # running headers/footers + page numbers
    detect_columns: bool = True
    tables: bool = True
    images: bool = False           # export embedded images next to the .md
    page_markers: bool = False     # insert <!-- page N --> comments
    password: str | None = None
    min_image_px: int = 48
    ocr_quality: str = "quick"


@dataclass
class Report:
    pages: int = 0
    ocr_pages: list[int] = field(default_factory=list)
    scanned_pages: list[int] = field(default_factory=list)   # needed OCR, none available
    garbled_pages: list[int] = field(default_factory=list)   # unmappable glyphs remain
    tables: int = 0
    images: int = 0
    fidelity: float = 100.0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class Result:
    markdown: str
    assets: dict[str, bytes]   # relative path -> bytes (images)
    report: Report


# --------------------------------------------------------------------------- #
# Internal data types
# --------------------------------------------------------------------------- #
@dataclass
class Run:
    text: str
    bold: bool = False
    italic: bool = False
    mono: bool = False
    sup: bool = False

    def copy(self) -> "Run":
        return Run(self.text, self.bold, self.italic, self.mono, self.sup)


@dataclass
class Line:
    runs: list[Run]
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    horizontal: bool = True
    soft_hyphen: bool = False

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 1.0)

    @property
    def all_bold(self) -> bool:
        return all(r.bold for r in self.runs if r.text.strip())


@dataclass
class Item:
    kind: str                     # text | table | image
    x0: float
    y0: float
    x1: float
    y1: float
    lines: list[Line] = field(default_factory=list)
    rows: list[list[str]] | None = None
    image: str | None = None

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    def refit(self) -> None:
        self.x0 = min(l.x0 for l in self.lines)
        self.y0 = min(l.y0 for l in self.lines)
        self.x1 = max(l.x1 for l in self.lines)
        self.y1 = max(l.y1 for l in self.lines)


@dataclass
class Page:
    number: int
    width: float
    height: float
    items: list[Item]


@dataclass
class Element:
    kind: str                     # para | heading | list | table | image | marker
    runs: list[Run] = field(default_factory=list)
    level: int = 0
    rows: list[list[str]] | None = None
    image: str | None = None
    marker: str = ""
    x0: float = 0.0
    soft_end: bool = False

    @property
    def text(self) -> str:
        return "".join(r.text for r in self.runs)


# --------------------------------------------------------------------------- #
# Entry points
# --------------------------------------------------------------------------- #
def convert(source: str | Path | bytes, options: Options | None = None, name: str | None = None,
            *, checkpoint: Callable[[], None] | None = None) -> Result:
    """Convert a PDF, calling the optional checkpoint between units of work."""
    opts = options or Options()
    if checkpoint:
        checkpoint()
    if isinstance(source, (bytes, bytearray, memoryview)):
        doc = pymupdf.open(stream=bytes(source), filetype="pdf")
        stem = name or "document"
    else:
        path = Path(source)
        doc = pymupdf.open(path)
        stem = name or path.stem
    try:
        if doc.needs_pass and not doc.authenticate(opts.password or ""):
            raise PasswordError("PDF is password protected (use --password)")
        return _Converter(doc, opts, stem, checkpoint).run()
    finally:
        doc.close()


def convert_to_dict(data: bytes, options: Options, name: str) -> dict:
    """Process-pool friendly wrapper that never raises."""
    try:
        r = convert(data, options, name)
        return {"ok": True, "markdown": r.markdown, "assets": r.assets, "report": r.report.as_dict()}
    except Exception as exc:  # noqa: BLE001 - reported to the caller
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# --------------------------------------------------------------------------- #
# Converter
# --------------------------------------------------------------------------- #
class _Converter:
    def __init__(self, doc: pymupdf.Document, opts: Options, stem: str,
                 checkpoint: Callable[[], None] | None):
        self.doc = doc
        self.opts = opts
        self.stem = stem
        self.checkpoint = checkpoint or (lambda: None)
        self.ocr_error: str | None = None
        self.tessdata: str | None = None
        self.detect_language = opts.ocr == FORCE_DETECT or opts.ocr_language == AUTO_LANGUAGE
        self.force_ocr = opts.ocr in ("force", FORCE_DETECT)
        self.ocr_language = opts.ocr_language
        codes = _OCR_SCRIPT_BLOCKS if self.detect_language else opts.ocr_language.split("+")
        self.ocr_script_blocks = [_OCR_SCRIPT_BLOCKS[code] for code in codes if code in _OCR_SCRIPT_BLOCKS]
        self.report = Report(pages=len(doc))
        self.assets: dict[str, bytes] = {}
        self.img_no = 0
        self.body_size = 11.0
        self.heading_levels: dict[float, int] = {}
        self.use_bold = self.use_italic = self.use_mono = True
        self.vocab: set[str] = set()

    # ------------------------------------------------------------------ run
    def run(self) -> Result:
        pages = [self._extract(page) for page in self.doc]
        self._analyse_styles(pages)
        if self.opts.remove_headers and len(pages) > 0:
            self._strip_headers_footers(pages)
        ordered = [self._order(p) for p in pages]
        self._build_vocab(ordered)
        per_page = [self._page_elements(regions) for regions in ordered]
        elements = self._stitch(per_page)
        markdown = self._render(elements)

        self.report.fidelity = self._fidelity(pages, markdown)
        rep = self.report
        if rep.fidelity < 99.5:
            rep.warnings.append(f"Only {rep.fidelity:.2f}% of source characters found in output.")
        if rep.scanned_pages:
            rep.warnings.append(
                f"Pages {_ranges(rep.scanned_pages)} look scanned/unreadable but OCR was unavailable"
                + (f" ({self.ocr_error})" if self.ocr_error else " (OCR disabled)") + "."
            )
        if self.force_ocr and self.ocr_error and len(rep.ocr_pages) + len(rep.scanned_pages) < rep.pages:
            rep.warnings.append(f"Forced OCR was unavailable on some pages ({self.ocr_error}).")
        if rep.garbled_pages:
            rep.warnings.append(
                f"Pages {_ranges(rep.garbled_pages)} contain glyphs the PDF does not map to text; "
                "try --ocr force."
            )
        return Result(markdown, self.assets, rep)

    # -------------------------------------------------------------- extract
    def _flags(self) -> int:
        return TEXT_FLAGS | (pymupdf.TEXT_PRESERVE_IMAGES if self.opts.images else 0)

    def _ocr(self, page: pymupdf.Page) -> list[dict] | None:
        self.checkpoint()
        if self.ocr_error is not None:
            return None
        try:
            if self.tessdata is None:
                self.tessdata = find_tessdata() or pymupdf.get_tessdata()
                if self.detect_language:
                    self.ocr_language = detection_language(self.tessdata)
                    if not self.ocr_language:
                        raise RuntimeError("Automatic language recognition needs English, Hindi, or Kannada OCR data")
                missing = missing_ocr_languages(self.tessdata, self.ocr_language)
                if missing:
                    raise RuntimeError(f"Missing OCR language data: {', '.join(missing)}")
            if not (self.detect_language or self.opts.ocr_quality == "deep" or "kan" in self.ocr_language.split("+")):
                textpage = page.get_textpage_ocr(
                    flags=self._flags(), language=self.ocr_language,
                    dpi=self.opts.ocr_dpi, full=True, tessdata=self.tessdata,
                )
                return page.get_text("dict", textpage=textpage)["blocks"]
            first = recognize_unicode_page(page, self.ocr_language, self.opts.ocr_dpi, self.tessdata)
        except Exception as exc:  # Tesseract missing / language not installed
            self.ocr_error = f"{type(exc).__name__}: {exc}".strip()
            return None
        if self.opts.ocr_quality == "deep":
            self.checkpoint()
            try:
                refined = recognize_unicode_page(
                    page, self.ocr_language, max(400, self.opts.ocr_dpi), self.tessdata,
                    adaptive_threshold=True,
                )
                first = first.prefer(refined)
            except (RuntimeError, MemoryError, ValueError) as exc:
                self.report.warnings.append(f"Page {page.number + 1}: Deep Scan refinement failed ({exc}).")
        if self.opts.images:
            first.blocks.extend(b for b in page.get_text("dict", flags=self._flags())["blocks"] if b["type"] == 1)
        return first.blocks

    def _extract(self, page: pymupdf.Page) -> Page:
        self.checkpoint()
        pno = page.number + 1
        if page.rotation:
            try:
                page.remove_rotation()      # in-memory only; makes coordinates upright
            except Exception:
                pass
        rect = page.rect

        blocks = None
        if self.force_ocr:
            blocks = self._ocr(page)
            if blocks is not None:
                self.report.ocr_pages.append(pno)
        if blocks is None:
            blocks = page.get_text("dict", flags=self._flags(), sort=False)["blocks"]
            if self.opts.ocr != "off":
                plain = clean("".join(
                    s["text"] for b in blocks if b["type"] == 0
                    for l in b["lines"] for s in l["spans"]
                ))
                bad_ratio = garbled_ratio(plain)
                # A single unmapped conjunct can make an Indic word unreadable.
                script_with_bad_glyphs = bad_ratio > 0 and any(
                    start <= ch <= end for start, end in self.ocr_script_blocks for ch in plain
                )
                needs = bad_ratio > 0.05 or script_with_bad_glyphs or (
                    len(plain.strip()) < 20 and _image_coverage(page) > 0.3
                )
                hidden_scan = self.opts.ocr == "auto" and not needs and _has_hidden_scan_text(page)
                if needs or hidden_scan:
                    ocr_blocks = self._ocr(page) if self.opts.ocr == "auto" else None
                    if ocr_blocks is not None:
                        self.report.ocr_pages.append(pno)
                        if hidden_scan and not any(b["type"] == 0 for b in ocr_blocks):
                            self.report.warnings.append(
                                f"Page {pno}: OCR found no text in the scan. Kept the embedded text."
                            )
                        else:
                            blocks = ocr_blocks
                    else:
                        self.report.scanned_pages.append(pno)
            elif _image_coverage(page) > 0.3 and not any(b["type"] == 0 for b in blocks):
                self.report.scanned_pages.append(pno)

        self.checkpoint()
        tables = self._find_tables(page) if self.opts.tables else []
        boxes = [t[0] for t in tables]
        items: list[Item] = []
        seen: set[tuple] = set()

        for b in blocks:
            if b["type"] == 1:
                if self.opts.images:
                    it = self._image_item(b, pno)
                    if it:
                        items.append(it)
                continue
            lines = [ln for l in b["lines"] if (ln := self._make_line(l, seen, boxes))]
            if lines:
                it = Item("text", 0, 0, 0, 0, lines=lines)
                it.refit()
                items.append(it)

        for bbox, rows in tables:
            items.append(Item("table", *bbox, rows=rows))
            self.report.tables += 1

        page_text = "".join(l.text for it in items for l in it.lines)
        if garbled_ratio(page_text) > 0.02:
            self.report.garbled_pages.append(pno)
        return Page(pno, rect.width, rect.height, items)

    def _make_line(self, l: dict, seen: set, boxes: list) -> Line | None:
        dx, dy = l.get("dir", (1, 0))
        horizontal = abs(dy) < 0.2 and dx > 0
        runs: list[Run] = []
        sizes: Counter = Counter()
        x0 = y0 = float("inf")
        x1 = y1 = float("-inf")
        prev_bb = None

        for s in l["spans"]:
            raw_text = s["text"]
            if not raw_text.strip():
                if runs and not runs[-1].text.endswith(" "):
                    runs[-1].text += " "
                continue
            bb = s["bbox"]
            cx, cy = (bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2
            if any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes):
                continue                                   # belongs to a table
            rx, ry = round(bb[0]), round(bb[1])
            if any((raw_text, rx + i, ry + j) in seen for i in (-1, 0, 1) for j in (-1, 0, 1)):
                continue                                   # fake-bold overprint
            seen.add((raw_text, rx, ry))

            text = clean(raw_text)
            if not text:
                continue
            size = s["size"]
            if prev_bb is not None and horizontal and runs:
                gap = bb[0] - prev_bb[2]
                if gap > 0.15 * size and not runs[-1].text.endswith(" ") and not text.startswith(" "):
                    runs[-1].text += " "                   # missing space between spans
            flags = s["flags"]
            font = s.get("font", "").lower()
            runs.append(Run(
                text,
                bold=bool(flags & 16) or any(k in font for k in ("bold", "black", "heavy", "demi")),
                italic=bool(flags & 2) or "italic" in font or "oblique" in font,
                mono=bool(flags & 8) or any(k in font for k in ("mono", "courier", "consol")),
                sup=bool(flags & 1) and len(text.strip()) <= 4,
            ))
            sizes[round(size * 2) / 2] += len(text.strip())
            x0, y0 = min(x0, bb[0]), min(y0, bb[1])
            x1, y1 = max(x1, bb[2]), max(y1, bb[3])
            prev_bb = bb

        if not runs:
            return None

        # Collapse whitespace across runs, trim the line.
        out: list[Run] = []
        for r in runs:
            t = collapse_spaces(r.text)
            if out and out[-1].text.endswith(" ") and t.startswith(" "):
                t = t.lstrip(" ")
            if t:
                r.text = t
                out.append(r)
        if not out:
            return None
        out[0].text = out[0].text.lstrip(" ")
        out[-1].text = out[-1].text.rstrip(" ")

        soft = out[-1].text.endswith("\xad")
        for r in out:
            r.text = r.text.replace("\xad", "")
        out = [r for r in out if r.text]
        if not out:
            return None
        size = sizes.most_common(1)[0][0] if sizes else self.body_size
        return Line(out, x0, y0, x1, y1, size, horizontal, soft)

    def _find_tables(self, page: pymupdf.Page) -> list[tuple[tuple, list[list[str]]]]:
        try:
            if not page.get_cdrawings():           # no vector lines -> no ruled tables
                return []
            finder = page.find_tables()
        except Exception:
            return []
        found = []
        for t in finder.tables:
            try:
                rows = t.extract()
            except Exception:
                continue
            bbox = pymupdf.Rect(t.bbox)
            header = getattr(t, "header", None)
            if header is not None and getattr(header, "external", False):
                rows = [list(getattr(header, "names", []) or [])] + rows
                try:
                    bbox |= pymupdf.Rect(header.bbox)
                except Exception:
                    pass
            cells = [[_clean_cell(c) for c in row] for row in rows]
            cells = [r for r in cells if any(r)]
            if len(cells) < 2:
                continue
            ncols = max(len(r) for r in cells)
            cells = [r + [""] * (ncols - len(r)) for r in cells]
            keep = [j for j in range(ncols) if any(r[j] for r in cells)]
            if len(keep) < 2:
                continue
            cells = [[r[j] for j in keep] for r in cells]
            found.append((tuple(bbox), cells))
        return found

    def _image_item(self, b: dict, pno: int) -> Item | None:
        if b.get("width", 0) < self.opts.min_image_px or b.get("height", 0) < self.opts.min_image_px:
            return None
        data = b.get("image")
        if not data:
            return None
        ext = (b.get("ext") or "png").lower()
        if ext not in _WEB_IMAGE_EXT:              # jpx, jb2, ... -> png for viewers
            try:
                pix = pymupdf.Pixmap(data)
                if pix.n - pix.alpha >= 4:
                    pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
                data, ext = pix.tobytes("png"), "png"
            except Exception:
                pass
        self.img_no += 1
        rel = f"{self.stem}_assets/page{pno}_img{self.img_no}.{ext}"
        self.assets[rel] = data
        self.report.images += 1
        return Item("image", *b["bbox"], image=rel)

    # -------------------------------------------------------------- analyse
    def _analyse_styles(self, pages: list[Page]) -> None:
        sizes: Counter = Counter()
        total = bold = italic = mono = 0
        for p in pages:
            self.checkpoint()
            for it in p.items:
                for ln in it.lines:
                    sizes[ln.size] += len(ln.text.strip())
                    for r in ln.runs:
                        n = len(r.text.strip())
                        total += n
                        bold += n * r.bold
                        italic += n * r.italic
                        mono += n * r.mono
        if total:
            # Styles used for (almost) everything carry no meaning: don't mark them up.
            self.use_bold = bold / total < 0.6
            self.use_italic = italic / total < 0.6
            self.use_mono = mono / total < 0.3
        if not sizes:
            return
        self.body_size = sizes.most_common(1)[0][0]
        all_chars = sum(sizes.values())
        candidates = sorted(
            (s for s, n in sizes.items()
             if s >= self.body_size * 1.15 and s - self.body_size >= 1 and n <= 0.4 * all_chars),
            reverse=True,
        )
        self.heading_levels = {s: min(i + 1, 4) for i, s in enumerate(candidates)}

    def _strip_headers_footers(self, pages: list[Page]) -> None:
        n = len(pages)

        def in_margin(ln: Line, p: Page) -> bool:
            cy = (ln.y0 + ln.y1) / 2
            return cy < p.height * 0.08 or cy > p.height * 0.92

        def key(text: str) -> str:
            return re.sub(r"\d+", "#", collapse_spaces(text).strip().lower())

        counts: Counter = Counter()
        for p in pages:
            self.checkpoint()
            counts.update({key(ln.text) for it in p.items for ln in it.lines if in_margin(ln, p)} - {""})
        repeated = {k for k, c in counts.items() if n >= 3 and c >= max(3, 0.5 * n)}

        kept_once: set[str] = set()
        for p in pages:
            self.checkpoint()
            new_items = []
            for it in p.items:
                if it.kind != "text":
                    new_items.append(it)
                    continue
                keep_lines = []
                for ln in it.lines:
                    if in_margin(ln, p):
                        t = ln.text.strip()
                        if _PAGE_NUMBER.match(t) or _ROMAN.match(t):
                            continue
                        k = key(t)
                        if k in repeated:
                            if k in kept_once:     # keep the first occurrence only
                                continue
                            kept_once.add(k)
                    keep_lines.append(ln)
                if keep_lines:
                    it.lines = keep_lines
                    it.refit()
                    new_items.append(it)
            p.items = new_items

    # ---------------------------------------------------------------- order
    def _order(self, page: Page) -> list[list[Item]]:
        self.checkpoint()
        items = page.items
        if not items:
            return []
        gutter = self._find_gutter(items, page.width) if self.opts.detect_columns else None
        if gutter is None:
            return [_reading_sort(items)]

        g0, g1 = gutter
        mid = (g0 + g1) / 2
        # A PDF text block can contain lines from both columns on the same row.
        def column(line: Line) -> int:
            if line.x0 < g0 - 1 and line.x1 > g1 + 1:
                return 0
            return -1 if (line.x0 + line.x1) / 2 < mid else 1

        ordered_items = []
        for item in items:
            if item.kind != "text" or item.x0 >= g0 - 1 or item.x1 <= g1 + 1:
                ordered_items.append(item)
                continue
            for _, lines in groupby(item.lines, key=column):
                part = Item("text", 0, 0, 0, 0, lines=list(lines))
                part.refit()
                ordered_items.append(part)
        items = ordered_items
        spanning = sorted((it for it in items if it.x0 < g0 - 1 and it.x1 > g1 + 1), key=lambda it: it.y0)
        span_ids = {id(it) for it in spanning}
        others = [it for it in items if id(it) not in span_ids]

        regions: list[list[Item]] = []
        upper = float("-inf")
        for sep in spanning + [None]:
            lower = sep.cy if sep is not None else float("inf")
            band = [it for it in others if upper <= it.cy < lower]
            left = sorted((it for it in band if (it.x0 + it.x1) / 2 < mid), key=lambda it: (it.y0, it.x0))
            right = sorted((it for it in band if (it.x0 + it.x1) / 2 >= mid), key=lambda it: (it.y0, it.x0))
            if left:
                regions.append(left)
            if right:
                regions.append(right)
            if sep is not None:
                regions.append([sep])
                upper = lower
        return regions

    def _find_gutter(self, items: list[Item], width: float) -> tuple[float, float] | None:
        narrow = [line for item in items for line in item.lines
                  if line.horizontal and line.x1 - line.x0 < 0.6 * width]
        if len(narrow) < 6 or width < 50:
            return None
        cover = [0] * (int(width) + 2)
        for it in narrow:
            for x in range(max(0, int(it.x0)), min(len(cover), int(it.x1) + 1)):
                cover[x] += 1
        allow = len(narrow) // 8
        lo, hi = int(width * 0.25), int(width * 0.75)
        gaps, start = [], None
        for x in range(lo, hi + 2):
            free = x <= hi and cover[x] <= allow
            if free and start is None:
                start = x
            elif not free and start is not None:
                if x - start >= 6:
                    gaps.append((start, x))
                start = None
        for g0, g1 in sorted(gaps, key=lambda gap: gap[1] - gap[0], reverse=True):
            left = [line for line in narrow if line.x1 <= g0 + 1]
            right = [line for line in narrow if line.x0 >= g1 - 1]
            if len(left) < 3 or len(right) < 3:
                continue
            ly0, ly1 = min(line.y0 for line in left), max(line.y1 for line in left)
            ry0, ry1 = min(line.y0 for line in right), max(line.y1 for line in right)
            overlap = min(ly1, ry1) - max(ly0, ry0)
            if overlap >= 0.3 * min(ly1 - ly0, ry1 - ry0):
                return float(g0), float(g1)
        return None

    # ---------------------------------------------------------------- vocab
    def _build_vocab(self, ordered: list[list[list[Item]]]) -> None:
        prev_hyph = False
        for regions in ordered:
            self.checkpoint()
            for region in regions:
                for it in region:
                    for ln in it.lines:
                        text = ln.text
                        toks = _WORD.findall(text.casefold())
                        if prev_hyph and toks:
                            toks = toks[1:]
                        ends = ln.soft_hyphen or text.endswith(HYPHENS)
                        if ends and toks:
                            toks = toks[:-1]
                        for t in toks:
                            self.vocab.add(t)
                            if "-" in t:
                                self.vocab.update(t.split("-"))
                        prev_hyph = ends

    def _drop_hyphen(self, a: str, b: str) -> bool:
        a, b = a.casefold(), b.casefold()
        if f"{a}-{b}" in self.vocab:
            return False
        if a + b in self.vocab:
            return True
        if a in HYPHEN_PREFIXES:
            return False
        if len(a) > 1 and len(b) > 1 and a in self.vocab and b in self.vocab:
            return False                           # compound of two real words
        return True

    # ----------------------------------------------------------- paragraphs
    def _page_elements(self, regions: list[list[Item]]) -> list[Element]:
        self.checkpoint()
        out: list[Element] = []
        for region in regions:
            out.extend(self._region_elements(region))
        return out

    def _region_elements(self, region: list[Item]) -> list[Element]:
        lines = [ln for it in region for ln in it.lines if ln.horizontal]
        left, right, gap = _region_metrics(lines, self.body_size)
        out: list[Element] = []
        cur: Element | None = None
        prev: Line | None = None

        def flush() -> None:
            nonlocal cur
            if cur is not None and (cur.runs or cur.kind == "list"):
                if cur.kind == "heading" and (len(cur.text) > 300 or len(cur.text.strip()) < 2):
                    cur.kind, cur.level = "para", 0
                out.append(cur)
            cur = None

        for it in region:
            if it.kind == "table":
                flush()
                out.append(Element("table", rows=it.rows))
                prev = None
                continue
            if it.kind == "image":
                flush()
                out.append(Element("image", image=it.image))
                prev = None
                continue
            for ln in it.lines:
                kind, level, runs = self._classify(ln, left)
                decision = "new" if cur is None or prev is None else \
                    self._boundary(prev, ln, cur, kind, level, right, gap)
                if decision == "new":
                    flush()
                    cur = Element(kind, level=level, x0=ln.x0)
                    self._append(cur, runs, False, False)
                else:
                    self._append(cur, runs, prev.soft_hyphen, decision == "hard")
                cur.soft_end = ln.soft_hyphen
                prev = ln
        flush()
        return out

    def _classify(self, ln: Line, left: float) -> tuple[str, int, list[Run]]:
        text = ln.text
        first = text[:1]
        if first in GLYPH_BULLETS or (first in "-*+" and text[1:2] == " "):
            runs = _strip_leading_chars([r.copy() for r in ln.runs], 1)
            indent = int(max(0.0, ln.x0 - left) / max(ln.size * 1.5, 1.0))
            return "list", min(indent, 3), runs
        level = self.heading_levels.get(ln.size)
        if level and len(text) <= 200:
            return "heading", level, ln.runs
        return "para", 0, ln.runs

    def _boundary(self, prev: Line, ln: Line, cur: Element, kind: str, level: int,
                  right: float, gap: float) -> str:
        """'same' (join with space), 'hard' (line break) or 'new' (new block)."""
        if kind == "list":
            return "new"
        if cur.kind == "list" and kind == "para":
            pass                                   # possible continuation, checked below
        elif kind != cur.kind or (kind == "heading" and level != cur.level):
            return "new"
        if not (prev.horizontal and ln.horizontal):
            return "new"
        h = min(prev.height, ln.height)
        if ln.y0 < prev.y1 - 0.5 * h:              # same row or moved upwards
            return "new"
        if ln.y0 - prev.y1 > gap + max(2.0, 0.4 * h):
            return "new"                           # vertical paragraph gap
        if abs(ln.size - prev.size) > 1.0:
            return "new"
        if cur.kind == "heading":
            return "same"
        if cur.kind == "list":
            if not cur.runs:
                return "same"
            if ln.x0 <= cur.x0 + 1:                # back at bullet level, no bullet
                return "new"
        elif ln.x0 > prev.x0 + 0.8 * ln.size:      # first-line indent
            return "new"

        # Did the line end early on purpose? (the next word would have fitted)
        words = ln.text.split()
        need = (len(words[0]) + 1 if words else 1) * ln.size * 0.6 + 0.5 * ln.size
        room = right - prev.x1
        if room > need and room > 1.5 * ln.size:
            if prev.text.rstrip().endswith(TERMINAL) or (self.use_bold and prev.all_bold and not ln.all_bold):
                return "new" if cur.kind != "list" else "hard"
            return "hard"
        return "same"

    def _append(self, el: Element, line_runs: list[Run], soft_prev: bool, hard: bool) -> None:
        runs = [r.copy() for r in line_runs if r.text]
        if not runs:
            return
        if not el.runs:
            el.runs = runs
            return
        if hard:
            el.runs.append(Run("\n"))
            el.runs.extend(runs)
            return
        last, first = el.runs[-1], runs[0]
        lt, ft = last.text, first.text
        if lt == "\n" or soft_prev:
            pass
        elif lt.endswith(HYPHENS) and len(lt) >= 2 and not lt[-2].isspace() and ft[:1].isalnum():
            if ft[:1].islower():
                a, b = _TAIL_WORD.search(lt[:-1]), _HEAD_WORD.match(ft)
                if a and b and self._drop_hyphen(a.group(), b.group()):
                    last.text = lt[:-1]
            # otherwise keep the hyphen and join without a space
        elif is_cjk(lt[-1:]) and is_cjk(ft[:1]):
            pass
        elif not lt.endswith(" ") and not ft.startswith(" "):
            last.text = lt + " "
        el.runs.extend(runs)

    # --------------------------------------------------------------- stitch
    def _stitch(self, per_page: list[list[Element]]) -> list[Element]:
        out: list[Element] = []
        for pno, elems in enumerate(per_page, start=1):
            self.checkpoint()
            if self.opts.page_markers:
                out.append(Element("marker", marker=f"<!-- page {pno} -->"))
            elif out and elems and _continues(out[-1], elems[0]):
                head = elems[0]
                self._append(out[-1], head.runs, out[-1].soft_end, False)
                out[-1].soft_end = head.soft_end
                elems = elems[1:]
            out.extend(elems)
        return out

    # --------------------------------------------------------------- render
    def _render(self, elements: list[Element]) -> str:
        parts: list[str] = []
        prev_kind, prev_level = None, -1
        for el in elements:
            self.checkpoint()
            sep = "\n\n"
            if el.kind == "list":
                level = min(el.level, prev_level + 1) if prev_kind == "list" else 0
                prefix = "  " * level + "- "
                body = self._inline(el.runs).replace("\n", "\n" + " " * len(prefix))
                chunk = (prefix + body).rstrip()
                if prev_kind == "list":
                    sep = "\n"
                prev_level = level
            elif el.kind == "heading":
                text = _escape(collapse_spaces(el.text.replace("\n", " ")).strip()).replace("#", "\\#")
                if not text:
                    continue
                chunk = "#" * el.level + " " + text
            elif el.kind == "para":
                chunk = self._inline(el.runs)
                if not chunk.strip():
                    continue
            elif el.kind == "table":
                chunk = _render_table(el.rows or [])
            elif el.kind == "image":
                chunk = f"![](<{el.image}>)"
            else:
                chunk = el.marker
            if parts:
                parts.append(sep)
            parts.append(chunk)
            prev_kind = el.kind
        return "".join(parts).strip() + "\n"

    def _inline(self, runs: list[Run]) -> str:
        groups: list[list | None] = []
        for r in runs:
            if r.text == "\n":
                groups.append(None)
                continue
            style = (r.bold and self.use_bold, r.italic and self.use_italic,
                     r.mono and self.use_mono, r.sup)
            if groups and groups[-1] is not None and groups[-1][0] == style:
                groups[-1][1].append(r.text)
            else:
                groups.append([style, [r.text]])

        pieces: list[str] = []
        for g in groups:
            if g is None:
                if pieces:
                    pieces[-1] = pieces[-1].rstrip(" ")
                pieces.append("  \n")
                continue
            text = "".join(g[1])
            rendered = _wrap(text, g[0])
            if pieces and pieces[-1].endswith(("*", "`")) and rendered[:1] in ("*", "`"):
                rendered = _escape(text)           # avoid ambiguous adjacent delimiters
            pieces.append(rendered)

        out_lines = [_escape_line_start(l.lstrip(" ")) for l in "".join(pieces).split("\n")]
        return "\n".join(out_lines).strip()

    # ------------------------------------------------------------- fidelity
    def _fidelity(self, pages: list[Page], markdown: str) -> float:
        expected: Counter = Counter()
        for p in pages:
            self.checkpoint()
            for it in p.items:
                for ln in it.lines:
                    expected.update(alnum_counter(ln.text))
                for row in it.rows or []:
                    for cell in row:
                        expected.update(alnum_counter(cell))
        total = sum(expected.values())
        if not total:
            return 100.0
        plain = _MARKER.sub("", _IMAGE_MD.sub("", markdown))
        plain = plain.replace("<sup>", "").replace("</sup>", "").replace("&amp;", "&")
        got = alnum_counter(plain)
        matched = sum(min(v, got[k]) for k, v in expected.items())
        return round(100.0 * matched / total, 2)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _has_hidden_scan_text(page: pymupdf.Page) -> bool:
    # Scanner-produced text layers can look readable even when whole passages
    # were missed or recognized in the wrong script.
    try:
        objects = {kind for kind, _ in page.get_bboxlog()}
    except RuntimeError:
        return False
    return (
        {"fill-image", "ignore-text"} <= objects
        and not objects.intersection(("fill-text", "stroke-text"))
        and _image_coverage(page) >= 0.8
    )


def _image_coverage(page: pymupdf.Page) -> float:
    area = abs(page.rect)
    if not area:
        return 0.0
    covered = 0.0
    try:
        for info in page.get_image_info():
            r = pymupdf.Rect(info["bbox"]) & page.rect
            if not r.is_empty:
                covered += abs(r)
    except Exception:
        return 0.0
    return min(1.0, covered / area)


def _clean_cell(value) -> str:
    if value is None:
        return ""
    s = str(value).replace("\xad\n", "").replace("-\n", "-")
    s = clean(s).replace("\xad", "")
    return collapse_spaces(s).strip()


def _reading_sort(items: list[Item]) -> list[Item]:
    items = sorted(items, key=lambda it: (it.y0, it.x0))
    out: list[Item] = []
    i = 0
    while i < len(items):
        j = i + 1
        while j < len(items) and items[j].y0 - items[i].y0 < 3:
            j += 1
        out.extend(sorted(items[i:j], key=lambda it: it.x0))
        i = j
    return out


def _region_metrics(lines: list[Line], body: float) -> tuple[float, float, float]:
    if not lines:
        return 0.0, float("inf"), body * 0.3
    if len(lines) < 3:
        left = min(l.x0 for l in lines)
    else:
        xs = Counter(round(l.x0) for l in lines)
        top = max(xs.values())
        left = float(min(x for x, c in xs.items() if c >= 0.5 * top))
    right = max(l.x1 for l in lines)
    gaps = []
    for a, b in zip(lines, lines[1:]):
        g = b.y0 - a.y1
        if b.y0 > a.y0 + 1 and -2 < g < 3 * a.height:
            gaps.append(max(g, 0.0))
    gap = statistics.median(gaps) if gaps else body * 0.3
    return left, right, gap


def _strip_leading_chars(runs: list[Run], n: int) -> list[Run]:
    """Remove the bullet glyph (n chars) and following spaces from the runs."""
    while runs and n > 0:
        r = runs[0]
        r.text = r.text.lstrip(" ")
        take = min(n, len(r.text))
        r.text = r.text[take:]
        n -= take
        if not r.text:
            runs.pop(0)
    while runs:
        runs[0].text = runs[0].text.lstrip(" ")
        if runs[0].text:
            break
        runs.pop(0)
    return runs


def _continues(prev: Element, nxt: Element) -> bool:
    """Does the first paragraph of a page continue the last one of the previous?"""
    if prev.kind != "para" or nxt.kind != "para" or not prev.runs or not nxt.runs:
        return False
    if prev.runs[-1].text == "\n":
        return False
    pt, nt = prev.text.rstrip(), nxt.text.lstrip()
    if not pt or not nt or pt.endswith(TERMINAL):
        return False
    return nt[0].isalpha() and nt[0].islower()


def _escape(text: str) -> str:
    return _ESCAPE.sub(r"\\\1", _ENTITY.sub("&amp;", text))


def _escape_line_start(line: str) -> str:
    m = _ORDERED.match(line)
    if m:                                          # keep "3." literal, never renumber
        return line[: m.end(1)] + "\\" + line[m.end(1):]
    if line[:1] in ("#", "+", "-", "="):
        return "\\" + line
    return line


def _is_edge_punct(ch: str) -> bool:
    return unicodedata.category(ch)[0] in "PS"


def _wrap(text: str, style: tuple) -> str:
    bold, italic, mono, sup = style
    if not (bold or italic or mono or sup):
        return _escape(text)
    core = text.strip(" ")
    if not core:
        return text
    lead = text[: len(text) - len(text.lstrip(" "))]
    trail = text[len(text.rstrip(" ")):]
    if mono:
        longest = max((len(m) for m in re.findall(r"`+", core)), default=0)
        fence = "`" * (longest + 1)
        pad = " " if longest else ""
        return f"{lead}{fence}{pad}{core}{pad}{fence}{trail}"
    if sup:
        return f"{lead}<sup>{_escape(core)}</sup>{trail}"
    # Emphasis delimiters next to punctuation can fail to parse: move it outside.
    i, j = 0, len(core)
    while i < j and _is_edge_punct(core[i]):
        i += 1
    while j > i and _is_edge_punct(core[j - 1]):
        j -= 1
    pre, mid, post = core[:i], core[i:j], core[j:]
    if not mid.strip():
        return lead + _escape(core) + trail
    mark = "***" if bold and italic else "**" if bold else "*"
    return f"{lead}{_escape(pre)}{mark}{_escape(mid)}{mark}{_escape(post)}{trail}"


def _render_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    ncols = max(len(r) for r in rows)

    def fmt(row: list[str]) -> str:
        cells = [(_escape(c) if c else " ") for c in row] + [" "] * (ncols - len(row))
        return "| " + " | ".join(cells) + " |"

    lines = [fmt(rows[0]), "|" + "|".join([" --- "] * ncols) + "|"]
    lines.extend(fmt(r) for r in rows[1:])
    return "\n".join(lines)


def _ranges(nums: list[int]) -> str:
    nums = sorted(set(nums))
    out, start, prev = [], None, None
    for n in nums + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else f"{start}-{prev}")
            start = prev = n
    return ", ".join(out)
