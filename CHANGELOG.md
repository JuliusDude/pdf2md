# PDF2MD update notes

## v1.2.0

### Desktop help

- Added a first-run walkthrough for adding PDFs, choosing an output folder, configuring OCR, controlling a batch, and reviewing results. Replay it from **Help → Getting started…**.
- Added info icons for the output folder, OCR mode, scan quality, document language, and results.

### OCR and languages

- Added **Kannada (ಕನ್ನಡ)** and **English + Kannada** to **Document language**. The Kannada OCR path preserves combined characters such as **ನ್ನ**.
- **Document language** defaults to **Detect automatically** for English, Hindi, and Kannada. Choose a language to guide recognition. **OCR mode** controls when pages are reread, and **Auto** now rereads full-page scans with a hidden text layer.
- Added **Quick Scan** and **Deep Scan**. Quick Scan runs one pass. Deep Scan compares it with a higher-resolution pass that uses adaptive thresholding for uneven contrast. It favors results that preserve more text and keeps the original pass when a refinement introduces a new numeral script with no matching letters.
- The CLI detects document languages by default and accepts `--ocr-lang` to override. Use `--ocr force` to reread every page and `--ocr-quality deep` for a second pass. Windows builds include the English, Hindi, and Kannada models by default.

### Reliability fixes

- Text from two columns stays in column order when the PDF stores lines from both columns in the same text block.
- An image-export failure leaves existing Markdown intact. Markdown and image files are replaced only after each new file is fully written.
- Large CLI batches respect Windows’ process-pool worker limit. Wildcard inputs skip files with other extensions.
- The desktop report shows a clear error if an output file was removed or can no longer be read. Output links open absolute file paths.
- The Windows build script can find Inno Setup’s compiler on `PATH` and rejects incompatible packaging options before building.

### Conversion limits

- **Auto** uses readable embedded text on pages where it finds visible text. Switch **OCR mode** to **Force** if you see text in the PDF that is missing from the result.
- Deep Scan takes longer and can still misread characters, names, and numbers. The fidelity percentage measures how much extracted text made it into Markdown. Review OCR output against the PDF when exact wording matters.
- Table detection requires vector ruling lines. Borderless tables and tables embedded only as images may be converted as ordinary text.
