"""markitdown plugin that exports embedded images as files and links them from the Markdown.

Usage::

    from pathlib import Path
    from markitdown import MarkItDown
    from markitdown_image_export import ImageExport

    md = MarkItDown(enable_plugins=True)
    export = ImageExport()
    result = md.convert("report.pdf", image_export=export, keep_data_uris=True)
    markdown, count = export.finalize(result.markdown, Path("out/report_images"))
"""

from importlib.metadata import PackageNotFoundError, version

from markitdown import PRIORITY_SPECIFIC_FILE_FORMAT, MarkItDown

from ._converters import (
    DocxImageConverter,
    EpubImageConverter,
    ImageFileConverter,
    PdfImageConverter,
    PptxImageConverter,
    XlsxImageConverter,
)
from ._export import ImageExport

try:
    __version__ = version("markitdown-image-export")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0.0.0"

__all__ = ["ImageExport", "register_converters"]
__plugin_interface_version__ = 1


def register_converters(markitdown: MarkItDown, **kwargs) -> None:
    """Entry point called by markitdown when plugins are enabled."""
    # Lower values are tried first: this puts our converters ahead of the built-in ones
    priority = PRIORITY_SPECIFIC_FILE_FORMAT - 1
    for converter in (
        PdfImageConverter(),
        DocxImageConverter(),
        PptxImageConverter(),
        XlsxImageConverter(),
        EpubImageConverter(),
        ImageFileConverter(),
    ):
        markitdown.register_converter(converter, priority=priority)
