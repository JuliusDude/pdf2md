"""Discovery of OCR models for source and packaged installations."""
import os
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import pymupdf

FORCE_DETECT = "force-detect"
AUTO_LANGUAGE = "auto"
SCAN_QUALITIES = ("quick", "deep")
_DETECT_LANGUAGES = ("eng", "hin", "kan")


def find_tessdata() -> str | None:
    configured = os.environ.get("TESSDATA_PREFIX")
    if configured:
        return configured
    roots = [Path(__file__).resolve().parent.parent]
    if getattr(sys, "frozen", False):
        roots.insert(0, Path(sys.executable).resolve().parent)
        if hasattr(sys, "_MEIPASS"):
            roots.insert(0, Path(sys._MEIPASS))
    folders = [root / "tessdata" for root in roots]
    if sys.platform == "win32":
        folders.extend((Path(r"C:\Program Files\Tesseract-OCR\tessdata"),
                        Path(r"C:\Program Files (x86)\Tesseract-OCR\tessdata")))
    return next((str(d) for d in folders if any(d.glob("*.traineddata"))), None)


def available_ocr_languages() -> list[str]:
    folder = find_tessdata()
    if not folder:
        return []
    return sorted(p.stem for p in Path(folder).glob("*.traineddata") if p.stem != "osd")


def missing_ocr_languages(folder: str, language: str) -> list[str]:
    return [code for code in language.split("+") if not (Path(folder) / f"{code}.traineddata").is_file()]


def detection_language(folder: str) -> str:
    return "+".join(code for code in _DETECT_LANGUAGES if (Path(folder) / f"{code}.traineddata").is_file())


@dataclass
class OCRPass:
    blocks: list[dict]
    characters: int = 0
    confidence_sum: float = 0

    def score(self, most_characters: int) -> float:
        if not self.characters:
            return 0
        average = self.confidence_sum / self.characters
        # A pass that dropped text should need a meaningful confidence gain.
        coverage = self.characters / most_characters
        return average * (0.5 + 0.5 * coverage)

    def uncorroborated_digit_scripts(self) -> set[str]:
        # A scan can turn damaged words into digits from an unrelated script.
        digit_scripts = set()
        letter_scripts = set()
        for block in self.blocks:
            for line in block["lines"]:
                for span in line["spans"]:
                    for char in span["text"]:
                        if char.isascii():
                            continue
                        if char.isdecimal():
                            script, _, _ = unicodedata.name(char, "").partition(" DIGIT ")
                            digit_scripts.add(script)
                        elif char.isalpha():
                            script, _, _ = unicodedata.name(char, "").partition(" LETTER ")
                            letter_scripts.add(script)
        return digit_scripts - letter_scripts

    def prefer(self, refined: "OCRPass") -> "OCRPass":
        most_characters = max(self.characters, refined.characters)
        if refined.score(most_characters) <= self.score(most_characters):
            return self
        if self.characters and refined.uncorroborated_digit_scripts() - self.uncorroborated_digit_scripts():
            return self
        return refined


def recognize_unicode_page(page: pymupdf.Page, language: str, dpi: int, tessdata: str,
                           *, adaptive_threshold: bool = False) -> OCRPass:
    # MuPDF's OCR text layer keeps only the first code point of each recognized
    # symbol. Read complete Tesseract words to retain Kannada conjuncts.
    from tesserocr import PSM, RIL, PyTessBaseAPI, iterate_level

    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    samples = pix.samples  # keep the pixel buffer alive until recognition finishes
    scale = 72 / dpi
    result = OCRPass([])
    blocks = result.blocks
    with PyTessBaseAPI(path=tessdata, lang=language, psm=PSM.AUTO) as api:
        if adaptive_threshold:
            api.SetVariable("thresholding_method", "2")  # Sauvola adaptive thresholding
        api.SetImageBytes(samples, pix.width, pix.height, pix.n, pix.stride)
        api.SetSourceResolution(dpi)
        api.Recognize()
        words = api.GetIterator()
        if words is None:
            return result
        for word in iterate_level(words, RIL.WORD):
            if word.Empty(RIL.WORD):
                continue
            text = word.GetUTF8Text(RIL.WORD)
            bbox = word.BoundingBox(RIL.WORD)
            if not text or not bbox:
                continue
            weight = len(text.strip())
            result.characters += weight
            result.confidence_sum += word.Confidence(RIL.WORD) * weight
            if not blocks or word.IsAtBeginningOf(RIL.BLOCK):
                blocks.append({"type": 0, "lines": []})
            lines = blocks[-1]["lines"]
            if not lines or word.IsAtBeginningOf(RIL.TEXTLINE):
                lines.append({"dir": (1, 0), "spans": []})
            spans = lines[-1]["spans"]
            line_box = word.BoundingBox(RIL.TEXTLINE) or bbox
            spans.append({
                "text": (" " if spans else "") + text,
                "bbox": tuple(coord * scale for coord in bbox),
                "size": (line_box[3] - line_box[1]) * scale,
                "flags": 0,
            })
    return result
