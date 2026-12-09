import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pdf2md import Options, Report, Result
from pdf2md.cli import _collect, _work, _worker_count


class BatchOutputTest(unittest.TestCase):
    def test_wildcards_skip_unrelated_files(self):
        with TemporaryDirectory() as workspace:
            folder = Path(workspace)
            pdf = folder / "example.PDF"
            pdf.touch()
            (folder / "readme.md").touch()
            self.assertEqual(_collect([str(folder / "*")], recursive=False), [pdf])

    def test_windows_caps_explicit_and_default_worker_counts(self):
        with patch("pdf2md.cli.sys.platform", "win32"), patch("pdf2md.cli.os.cpu_count", return_value=128):
            self.assertEqual(_worker_count(80), 61)
            self.assertEqual(_worker_count(80, 100), 61)
            self.assertEqual(_worker_count(8), 8)
            self.assertEqual(_worker_count(80, 2), 2)

    def test_keeps_existing_markdown_if_image_export_fails(self):
        with TemporaryDirectory() as workspace:
            folder = Path(workspace)
            target = folder / "example.md"
            target.write_text("Existing Markdown", encoding="utf-8")
            (folder / "example_assets").touch()
            converted = Result("New Markdown\n", {"example_assets/figure.png": b"image"}, Report())
            with patch("pdf2md.cli.convert", return_value=converted):
                result = _work((folder / "example.pdf", folder, "example", Options(images=True)))

            self.assertFalse(result["ok"])
            self.assertEqual(target.read_text(encoding="utf-8"), "Existing Markdown")
