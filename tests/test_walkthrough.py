import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QToolButton

from pdf2md.gui import MainWindow
from pdf2md.ocr import AUTO_LANGUAGE, FORCE_DETECT


class WalkthroughTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
            cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        settings_dir = TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        self.settings_file = str(Path(settings_dir.name) / "settings.ini")
        self.window = MainWindow()
        self.window.settings = QSettings(self.settings_file, QSettings.IniFormat)
        self.window.show()
        self.app.processEvents()
        self.addCleanup(self.window.close)

    def test_first_run_can_finish_and_reopen_the_walkthrough(self):
        self.window.maybe_start_walkthrough()
        tour = self.window.walkthrough
        self.assertIsNotNone(tour)
        self.assertFalse(tour.back.isEnabled())
        tour.forward.click()
        self.assertEqual(tour.index, 1)
        tour.back.click()
        self.assertEqual(tour.index, 0)

        for step in tour.steps:
            self.app.processEvents()
            self.assertEqual(tour.title.text(), step.title)
            self.assertFalse(tour.spotlight.isEmpty())
            self.assertTrue(tour.rect().contains(tour.card.geometry()))
            tour.forward.click()

        self.assertIsNone(self.window.walkthrough)
        self.window.settings = QSettings(self.settings_file, QSettings.IniFormat)
        self.window.maybe_start_walkthrough()
        self.assertIsNone(self.window.walkthrough)
        help_menu = self.window.menuBar().actions()[-1].menu()
        getting_started = next(action for action in help_menu.actions() if "Getting started" in action.text())
        getting_started.trigger()
        self.assertIsNotNone(self.window.walkthrough)
        QTest.keyClick(self.window.walkthrough, Qt.Key_Escape)
        self.assertIsNone(self.window.walkthrough)
        getting_started.trigger()
        self.window.walkthrough.skip.click()
        self.assertIsNone(self.window.walkthrough)

    def test_info_icons_open_help_for_their_control(self):
        buttons = {
            button.accessibleName(): button for button in self.window.findChildren(QToolButton)
            if button.accessibleName().startswith("Help with ")
        }
        for topic in ("Output folder", "OCR mode", "Scan quality", "Document language", "Conversion results"):
            with self.subTest(topic=topic), patch.object(QMessageBox, "information") as info:
                button = buttons[f"Help with {topic}"]
                self.assertFalse(button.icon().isNull())
                button.click()
                self.assertEqual(info.call_args.args[1], topic)

    def test_ocr_mode_and_language_selection_are_independent(self):
        self.window._load_settings()
        self.assertEqual(self.window._options().ocr_language, AUTO_LANGUAGE)
        self.assertEqual(self.window.ocr_lang.currentText(), "Detect automatically")
        self.window.settings.setValue("opt/ocr", FORCE_DETECT)
        self.window.settings.setValue("opt/ocr_lang", "hin")
        self.window._load_settings()
        self.assertEqual(self.window._options().ocr, "force")
        self.assertEqual(self.window._options().ocr_language, AUTO_LANGUAGE)
        self.assertTrue(self.window.ocr_lang.isEnabled())

        self.window.ocr_lang.setCurrentIndex(self.window.ocr_lang.findData("kan"))
        self.window._save_settings()
        self.window.cb_ocr.setCurrentIndex(self.window.cb_ocr.findData("off"))
        self.assertFalse(self.window.ocr_lang.isEnabled())
        self.window._load_settings()
        self.assertEqual(self.window._options().ocr_language, "kan")
        self.assertEqual(self.window._options().ocr, "force")
