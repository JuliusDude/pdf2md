"""pdf2md - fast, faithful PDF to Markdown conversion."""
from .converter import Options, PasswordError, Report, Result, convert

__all__ = ["Options", "PasswordError", "Report", "Result", "convert"]
__version__ = "1.0.0"
