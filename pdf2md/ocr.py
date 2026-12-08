"""Discovery of OCR models for source and packaged installations."""
import os
import sys
from pathlib import Path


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
