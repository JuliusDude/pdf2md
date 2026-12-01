"""Render the application icon to build/app.ico (used for the .exe and installer)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QGuiApplication  # noqa: E402

from pdf2md.gui import render_icon  # noqa: E402

if __name__ == "__main__":
    app = QGuiApplication(sys.argv)
    out = ROOT / "build" / "app.ico"
    out.parent.mkdir(parents=True, exist_ok=True)
    if not render_icon(256).save(str(out), "ICO"):
        sys.exit("Could not write app.ico")
    print(f"Icon written to {out}")
