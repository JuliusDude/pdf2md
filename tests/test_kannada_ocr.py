import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

from pdf2md import Options, convert
from pdf2md.ocr import AUTO_LANGUAGE, FORCE_DETECT, OCRPass, detection_language, find_tessdata, missing_ocr_languages


class KannadaOCRTest(unittest.TestCase):
    def test_scanned_kannada_preserves_conjunct(self):
        tessdata = find_tessdata()
        if not tessdata or missing_ocr_languages(tessdata, "kan"):
            self.skipTest("The Kannada Tesseract model is required for this test.")

        with pymupdf.open() as source, pymupdf.open() as scan:
            page = source.new_page(width=550, height=250)
            page.insert_htmlbox((20, 20, 530, 180), "<p>ಕನ್ನಡ ಭಾಷೆ</p>", css="p { font-size: 28pt }")
            scanned_page = scan.new_page(width=page.rect.width, height=page.rect.height)
            scanned_page.insert_image(scanned_page.rect, pixmap=page.get_pixmap(dpi=150))
            result = convert(scan.tobytes(), Options(ocr_language="kan"))

        self.assertEqual(result.report.ocr_pages, [1], result.report.warnings)
        self.assertIn("ಕನ್ನಡ", result.markdown)

    def test_default_language_detection_reads_mixed_scan_over_hidden_text(self):
        tessdata = find_tessdata()
        if not tessdata or missing_ocr_languages(tessdata, "eng+hin+kan"):
            self.skipTest("English, Hindi, and Kannada Tesseract models are required.")

        with pymupdf.open() as source, pymupdf.open() as scan:
            for index in range(2):
                page = source.new_page(width=550, height=280)
                page.insert_htmlbox(
                    (20, 20, 530, 260), "<p>English document</p><p>नमस्ते दुनिया</p><p>ಕನ್ನಡ ಭಾಷೆ</p>",
                    css="p { font-size: 28pt; margin: 10pt 0 }",
                )
                scanned_page = scan.new_page(width=550, height=280)
                scanned_page.insert_image(scanned_page.rect, pixmap=page.get_pixmap(dpi=150))
                scanned_page.insert_text(
                    (30, 150), f"Readable but incomplete hidden text on page {index + 1}", render_mode=3,
                )
            pdf = scan.tobytes()

        embedded = convert(pdf, Options(ocr="off"))
        self.assertEqual(embedded.report.ocr_pages, [])
        self.assertIn("hidden text", embedded.markdown)
        for mode, language, quality in (("auto", AUTO_LANGUAGE, "quick"),
                                        ("force", AUTO_LANGUAGE, "deep"),
                                        (FORCE_DETECT, "unused-model", "quick")):
            with self.subTest(mode=mode, quality=quality):
                detected = convert(pdf, Options(ocr=mode, ocr_language=language, ocr_quality=quality))
                self.assertEqual(detected.report.ocr_pages, [1, 2], detected.report.warnings)
                for text in ("English document", "नमस्ते दुनिया", "ಕನ್ನಡ"):
                    self.assertIn(text, detected.markdown)
                self.assertNotIn("hidden text", detected.markdown)

    def test_auto_keeps_visible_text_over_a_full_page_image(self):
        with pymupdf.open() as document:
            page = document.new_page(width=350, height=250)
            image = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 350, 250), 0)
            image.clear_with(240)
            page.insert_image(page.rect, pixmap=image)
            page.insert_text((45, 120), "Readable text over a full-page background.")
            converted = convert(document.tobytes())
        self.assertEqual(converted.report.ocr_pages, [])
        self.assertIn("Readable text", converted.markdown)

    def test_force_detect_uses_only_installed_supported_models(self):
        with TemporaryDirectory() as temp:
            for code in ("kan", "eng", "osd", "spa"):
                (Path(temp) / f"{code}.traineddata").touch()
            self.assertEqual(detection_language(temp), "eng+kan")

    def test_deep_scan_score_penalizes_missing_text(self):
        complete = OCRPass([], characters=100, confidence_sum=8500)
        clipped = OCRPass([], characters=50, confidence_sum=4650)
        improved = OCRPass([], characters=100, confidence_sum=9300)
        self.assertLess(clipped.score(100), complete.score(100))
        self.assertGreater(improved.score(100), complete.score(100))
        short_complete = OCRPass([], characters=7, confidence_sum=527.3)
        short_clipped = OCRPass([], characters=5, confidence_sum=415.5)
        self.assertIs(short_complete.prefer(short_clipped), short_complete)

    def test_deep_scan_keeps_text_when_refinement_adds_an_unrelated_digit_script(self):
        original = OCRPass([{"lines": [{"spans": [{"text": "ಕನ್ನಡ 18"}]}]}], 8, 600)
        refined = OCRPass([{"lines": [{"spans": [{"text": "ಕನ್ನಡ ०००"}]}]}], 8, 720)
        self.assertIs(original.prefer(refined), original)
