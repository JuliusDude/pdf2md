"""Desktop app entry point (also the PyInstaller entry script)."""
import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()   # required for the process pool inside a frozen .exe
    from pdf2md.gui import main
    sys.exit(main())
