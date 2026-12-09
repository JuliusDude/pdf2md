import unittest

import pymupdf

from pdf2md import Options, convert


class ReadingOrderTest(unittest.TestCase):
    def test_columns_share_pdf_text_blocks(self):
        with pymupdf.open() as document:
            page = document.new_page()
            for index in range(6):
                y = 100 + index * 22
                page.insert_text((60, y), f"Left column line {index}")
                page.insert_text((340, y), f"Right column line {index}")
            pdf = document.tobytes()

        columns = convert(pdf, Options(ocr="off")).markdown
        rows = convert(pdf, Options(ocr="off", detect_columns=False)).markdown
        self.assertLess(columns.index("Left column line 5"), columns.index("Right column line 0"))
        self.assertLess(rows.index("Right column line 0"), rows.index("Left column line 5"))
