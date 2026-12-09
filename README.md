# PDF to Markdown (PDF2MD)

A Windows desktop app that converts any number of PDF files into clean, UTF-8 Markdown. It ships as a normal `.exe` or installer, so the people you share it with don't need Python.

See the [update notes](CHANGELOG.md) for changes in the current source.

## Install on Windows

1. Open the [latest GitHub release](https://github.com/JuliusDude/pdf2md/releases/latest) and download the Windows setup executable under **Assets**.
2. Open the downloaded file and follow the setup prompts.
3. Open **PDF to Markdown** from the Start menu.

The installer is unsigned. Windows SmartScreen may warn about or block the download or installer, depending on your settings. Even a newly signed installer can trigger SmartScreen until it builds reputation. [Microsoft SmartScreen guidance](https://learn.microsoft.com/windows/apps/package-and-deploy/smartscreen-reputation)

**Stack**

| Layer | Choice | Why |
|---|---|---|
| Engine | PyMuPDF and Tesseract | PDF text extraction, table detection, and OCR. Kannada OCR reads Tesseract's full Unicode output through tesserocr. |
| UI | Qt 6 via PySide6 | Real native Windows widgets, drag-and-drop and a built-in Markdown preview. |
| Parallelism | Process pool | One PDF per CPU core, and the window never freezes. |
| Packaging | PyInstaller, plus an optional Inno Setup installer | One `.exe`, or a standard `Setup.exe` with Start-menu and desktop shortcuts and an uninstaller. |

## Using the app

1. Drag PDF files or whole folders onto the window, or use **Add files…** / **Add folder…**.
2. Choose where the output goes: next to each PDF, or into a folder you pick.
3. Leave **Document language** on **Detect automatically** to recognize English, Hindi, and Kannada, including documents that mix them. You can also choose a language or combination to guide OCR. Click **Convert**.
4. Click a file to see the rendered **Preview**, the raw **Markdown** and a **Report** (fidelity %, OCR pages, warnings). Double-click a row to open the `.md` in your default editor.

**OCR mode** controls when the app rereads page images. **Auto** rereads scans and unreadable pages, including full-page scans with an invisible text layer. **Force** rereads every page with the same language setting. **Off** uses the PDF’s embedded text.

**Quick Scan** runs one OCR pass. **Deep Scan** compares the standard pass with a higher-resolution pass that uses adaptive thresholding for uneven contrast. It favors confident results that retain more text. Deep Scan takes longer, and its results can still need proofreading.

Use **Pause** to stop at the next checkpoint and **Resume** to continue in the same batch. **Cancel** stops unfinished conversions, including when paused. An active OCR call can take until the end of its page to stop. Output already saved or being written is kept.

Your settings and window layout are remembered between sessions. You can also drop PDFs straight onto the `.exe` icon. The installer can add the app to the Explorer **Send To** menu.

The first-run walkthrough highlights the main controls. Open **Help → Getting started…** to replay it, or select an info icon for help with a setting.

## Building the .exe (on a Windows PC with Python 3.10+)

```powershell
cd pdf2md
.\build.ps1                     # -> dist\PDF2MD\PDF2MD.exe      (folder build, starts fastest)
.\build.ps1 -OneFile            # -> dist\PDF2MD.exe             (single portable file)
.\build.ps1 -Installer          # -> dist\PDF2MD-Setup-1.2.0.exe (needs Inno Setup 6.3+)
.\build.ps1 -OcrLangs eng       # English OCR only (default: English, Hindi, and Kannada)
.\build.ps1 -OcrLangs none      # no OCR data, smallest build
```

The script creates its own `.venv`, installs the dependencies, downloads the OCR language data, generates the icon and runs PyInstaller.

If PowerShell blocks the script, run this first: `Set-ExecutionPolicy -Scope Process Bypass`.

**What to share:**

- **Installer (recommended)** Send `dist\PDF2MD-Setup-1.2.0.exe`.
- **Portable single file:** send `dist\PDF2MD.exe`. It starts a few seconds slower because it unpacks itself each launch.
- **Folder build:** zip and send the whole `dist\PDF2MD\` folder.

## License and source

PDF2MD is licensed under the [GNU Affero General Public License, version 3](LICENSE). Each [release](https://github.com/JuliusDude/pdf2md/releases) provides the matching application source. See [Third-party notices and source](THIRD_PARTY_NOTICES.md) for the bundled components and their source downloads.

## Running from source (development)

```powershell
pip install -r requirements.txt
python app.py                   # desktop app
python -m pdf2md a.pdf -o out   # command-line version of the same engine
python -m pdf2md hindi.pdf --ocr-lang hin
python -m pdf2md kannada.pdf --ocr-lang kan
python -m pdf2md mixed.pdf
python -m pdf2md mixed.pdf --ocr force --ocr-quality deep
```

When running from source, put `eng.traineddata`, `hin.traineddata`, and `kan.traineddata` from [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast/tree/923915d4ced2a7235221788285785a29c4a42d4a) in the project's `tessdata` folder or point `TESSDATA_PREFIX` to your OCR models. Use `--ocr-lang eng+hin` or `--ocr-lang eng+kan` for mixed documents on the command line.

## How text issues are avoided

| Problem | Handling |
|---|---|
| Ligatures (`ﬁ`, `ﬂ`, `ﬃ`) | Expanded to plain letters. |
| Non-breaking, thin or ideographic spaces; zero-width characters | Turned into normal spaces or removed. ZWJ/ZWNJ are kept because Indic and Arabic scripts need them. |
| Mis-decoded bytes (`\x92` and similar) and control characters | Re-decoded as Windows-1252, or dropped. |
| Wingdings/Symbol private-use bullets | Mapped to real bullets, then turned into Markdown lists. |
| Words split by line-end hyphens | Re-joined using the document's own vocabulary, so `infor-mation` → `information` while `non-prosecution` stays hyphenated. |
| Hard-wrapped lines | Rebuilt into paragraphs from indentation, vertical gaps and a "would the next word have fitted?" test. |
| Paragraphs split by page breaks | Stitched back together. |
| Fake-bold (text drawn twice); missing spaces between text runs | De-duplicated; spaces restored. |
| Two-column layouts | Detected and read column by column. |
| Running headers, footers and page numbers | Removed. The first occurrence of a repeated header is kept. |
| Markdown special characters in the text (`* _ # [ ] < > \| $ ~` and a leading `1.`) | Escaped, so the rendered page shows the PDF's text exactly. Numbered paragraphs keep their own numbers. |
| Scanned pages, or fonts with no Unicode map (`�`) | OCR'd automatically. Windows builds bundle the OCR engine and language data. |
| Output encoding | Always UTF-8 with `\n` line endings. |
| **Self-check** | Every letter and digit kept from the source is checked against the output and shown as *fidelity %*. You get a warning below 99.5%. |

## Limitations

- Some PDFs use legacy non-Unicode Hindi fonts, such as Kruti Dev. Their extracted text can look like Latin characters. Choose **Hindi (हिन्दी)** and **OCR: Force** to read those pages.
- If a PDF uses a legacy Kannada font and its extracted text looks garbled, choose **Kannada (ಕನ್ನಡ)** and **OCR: Force**.
- Only ruled tables (with drawn lines) become Markdown tables. Borderless tables come out as text lines.

## Project layout

```
app.py              entry point (used by PyInstaller)
pdf2md/gui.py       desktop UI (PySide6)
pdf2md/converter.py conversion engine
pdf2md/text.py      Unicode clean-up
pdf2md/cli.py       command-line front end + shared worker
tools/make_icon.py  renders build/app.ico
build.ps1           one-command build
installer.iss       Inno Setup installer definition
```
