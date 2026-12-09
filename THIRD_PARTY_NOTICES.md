# Third-party notices and source

PDF2MD is distributed under [AGPLv3](LICENSE). The [GitHub releases](https://github.com/JuliusDude/pdf2md/releases) provide the source for each published version, including its build and installer scripts. The Windows installer includes the following components.

| Component | License and corresponding source |
| --- | --- |
| PyMuPDF 2.2 | AGPLv3, using the open-source build. [PyMuPDF 2.2 source distribution](https://files.pythonhosted.org/packages/a9/c5/25a5e7d63224bece0196207ab3e8f300abcd079051a79447be370d387e02/pymupdf-2.2.tar.gz) |
| MuPDF 1.28.6 | AGPLv3. [MuPDF 1.28.6 source and bundled dependencies](https://mupdf.com/downloads/archive/mupdf-1.28.6-source.tar.gz) |
| PySide6 Essentials and Shiboken6 6.12.1 | Open-source Qt for Python. [License terms](https://doc.qt.io/qtforpython-6/licenses.html) and [PySide and Shiboken 6.12.1 source](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz) |
| Qt 6.12.1 | Open-source Qt libraries and plugins. [Licenses](https://doc.qt.io/qt-6/licensing.html) and [Qt 6.12.1 source](https://download.qt.io/official_releases/qt/6.12/6.12.1/single/qt-everywhere-src-6.12.1.tar.xz) |
| CPython 3.13.7 (64-bit) | [Python license](licenses/Python-3.13.7-LICENSE.txt) and [CPython 3.13.7 source](https://www.python.org/ftp/python/3.13.7/Python-3.13.7.tar.xz) |
| OpenSSL 3.0.16 | [Apache License 2.0](licenses/OpenSSL-3.0.16-LICENSE.txt) and [OpenSSL 3.0.16 source](https://github.com/openssl/openssl/releases/tag/openssl-3.0.16) |
| Tesseract language models from `tessdata_fast` | [Apache License 2.0](licenses/tessdata-fast-LICENSE.txt) and [model repository at the bundled revision](https://github.com/tesseract-ocr/tessdata_fast/tree/923915d4ced2a7235221788285785a29c4a42d4a) |
| tesserocr and its bundled Tesseract libraries (current builds) | [tesserocr 2.13.0 license and source](https://github.com/sirfz/tesserocr/tree/v2.13.0), [Tesseract 5.5.4 source](https://github.com/tesseract-ocr/tesseract/tree/5.5.4), and wheel notices in the installed app's `_internal` directory. |
| PyInstaller 6.22.3 | [GPL with the PyInstaller bootloader exception](https://pyinstaller.org/en/stable/license.html). [PyInstaller 6.22.3 source](https://pypi.org/project/pyinstaller/6.22.3/#files) |
| Inno Setup 6.7.3 | [Inno Setup license](https://jrsoftware.org/files/is/license.txt) and [Inno Setup 6.7.3 source](https://github.com/jrsoftware/issrc/tree/is-6_7_3) |

The Qt and Qt for Python components that offer LGPLv3 are distributed under that license. The [LGPLv3](licenses/LGPL-3.0-only.txt) and [GPLv3](licenses/GPL-3.0-only.txt) texts are included. Compatible modified Qt binaries can replace the shared libraries and plugins under `_internal\PySide6` in the installed app.

To rebuild v1.1.0 on Windows, use the source for that release with Python 3.13.7 (64-bit) and the dependency versions above, then run `build.ps1 -Installer`. The release used `pyinstaller-hooks-contrib` 2026.10 and bundled English and Hindi. Default builds from the current source also include Kannada.

To rebuild v1.2.0, use the source for that release, add tesserocr 2.13.0 to the same build environment, and run `build.ps1 -Installer`. The installer bundles all three OCR models below.

| OCR model | SHA-256 |
| --- | --- |
| English | `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2` |
| Hindi | `5358954b10b6931afaad847d4d368cc09b8fb1b05abcbd6e4f5bab4f601b7f22` |
| Kannada | `bd31e6b6ae93271e3bcf5383d306d8eefbb91542937cd6d735a5930c970e61d8` |
