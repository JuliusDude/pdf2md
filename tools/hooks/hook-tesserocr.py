"""Include the native OCR libraries shipped in tesserocr wheels."""
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory, copy_metadata

datas, binaries = collect_delvewheel_libs_directory("tesserocr", datas=copy_metadata("tesserocr"))
