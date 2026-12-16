"""Subclasses of markitdown's converters that register images with ``ImageExport``.

Without the ``image_export`` option every converter behaves exactly like the original.
"""

from __future__ import annotations

import io
import logging
import posixpath
import re
import zipfile
from typing import Any, BinaryIO
from urllib.parse import unquote

from markitdown import DocumentConverterResult, StreamInfo
from markitdown.converters import (
    DocxConverter,
    EpubConverter,
    ImageConverter,
    PdfConverter,
    PptxConverter,
    XlsxConverter,
)

from ._export import IMAGE_MD, ImageExport

log = logging.getLogger(__name__)

MIN_PDF_IMAGE_PT = 40  # smaller images in PDFs are skipped
ANCHOR_WORDS = 4  # words that must match to locate a position in the Markdown
MAX_ANCHOR_TRIES = 10  # start positions tried per page before giving up
WORD = re.compile(r"[\w@]+")
EPUB_IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|svg|bmp)$", re.IGNORECASE)


def _export(kwargs: dict[str, Any]) -> ImageExport | None:
    export = kwargs.get("image_export")
    return export if isinstance(export, ImageExport) else None


# --- Office: markitdown's _image_to_html hook ---------------------------------------


class _OfficeHookMixin:
    def convert(self, file_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> DocumentConverterResult:
        export = _export(kwargs)
        if export is None:
            return super().convert(file_stream, stream_info, **kwargs)
        with export.document():
            return super().convert(file_stream, stream_info, **kwargs)

    def _image_to_html(self, image_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> str | None:
        export = _export(kwargs)
        if export is None:
            return None  # keep the original behaviour
        token = export.add(image_stream.read(), stream_info.extension, stream_info.mimetype)
        return f'<img src="{token}" alt="">'


class DocxImageConverter(_OfficeHookMixin, DocxConverter):
    pass


class PptxImageConverter(_OfficeHookMixin, PptxConverter):
    pass


class XlsxImageConverter(_OfficeHookMixin, XlsxConverter):
    pass


# --- Image files --------------------------------------------------------------------


class ImageFileConverter(ImageConverter):
    EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"}

    def accepts(self, file_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> bool:
        if _export(kwargs) is not None and (stream_info.extension or "").lower() in self.EXTENSIONS:
            return True
        return super().accepts(file_stream, stream_info, **kwargs)

    def convert(self, file_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> DocumentConverterResult:
        export = _export(kwargs)
        if export is None:
            return super().convert(file_stream, stream_info, **kwargs)
        data = file_stream.read()
        try:  # metadata only; the built-in converter does not know every format we accept
            metadata = super().convert(io.BytesIO(data), stream_info, **kwargs).markdown
        except Exception as exc:
            log.warning("No metadata for %s: %s", stream_info.filename, exc)
            metadata = ""
        with export.document():  # an image file is a document of its own (matters inside ZIPs)
            token = export.add(data, stream_info.extension, stream_info.mimetype)
        return DocumentConverterResult(markdown=f"![]({token})\n\n{metadata}".strip())


# --- EPUB: images are files inside the archive ---------------------------------------


class EpubImageConverter(EpubConverter):
    def convert(self, file_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> DocumentConverterResult:
        export = _export(kwargs)
        if export is None:
            return super().convert(file_stream, stream_info, **kwargs)
        data = file_stream.read()
        result = super().convert(io.BytesIO(data), stream_info, **kwargs)
        with zipfile.ZipFile(io.BytesIO(data)) as archive, export.document():
            members = {info.filename: info for info in archive.infolist() if EPUB_IMAGE.search(info.filename)}
            tokens: dict[str, str] = {}

            def replace(m: re.Match) -> str:
                member = _epub_member(m.group("target").strip("<>"), members)
                if member is None or members[member].file_size > export.max_image_bytes:
                    return m.group(0)
                if member not in tokens:
                    tokens[member] = export.add(archive.read(member), posixpath.splitext(member)[1])
                return f"![{m.group('alt')}]({tokens[member]})"

            markdown = IMAGE_MD.sub(replace, result.markdown)
        return DocumentConverterResult(markdown=markdown, title=result.title)


def _epub_member(src: str, members: dict[str, zipfile.ZipInfo]) -> str | None:
    """Archive member an <img src> refers to; chapter-relative paths are matched by their tail."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", src, re.IGNORECASE):  # http:, data:, placeholders …
        return None
    parts = [p for p in posixpath.normpath(unquote(src.split("#")[0])).split("/") if p not in ("", ".", "..")]
    tail = "/".join(parts)
    hits = [name for name in members if name == tail or name.endswith("/" + tail)]
    return hits[0] if len(hits) == 1 else None


# --- PDF: images via pypdfium2, position via the text --------------------------------


class PdfImageConverter(PdfConverter):
    def convert(self, file_stream: BinaryIO, stream_info: StreamInfo, **kwargs: Any) -> DocumentConverterResult:
        export = _export(kwargs)
        if export is None:
            return super().convert(file_stream, stream_info, **kwargs)
        data = file_stream.read()
        result = super().convert(io.BytesIO(data), stream_info, **kwargs)
        with export.document():
            markdown = _add_pdf_pages_and_images(data, result.markdown, export)
        return DocumentConverterResult(markdown=markdown, title=result.title)


def _words(text: str) -> list[tuple[str, int]]:
    return [(m.group().lower(), m.start()) for m in WORD.finditer(text)]


def _find(tokens: list[str], seq: list[str], start: int, end: int) -> int | None:
    """Index of the first occurrence of ``seq`` in ``tokens[start:end]``."""
    n = len(seq)
    stop = end - n + 1
    j = start
    while j < stop:
        try:
            j = tokens.index(seq[0], j, stop)
        except ValueError:
            return None
        if tokens[j : j + n] == seq:
            return j
        j += 1
    return None


def _line_start(md: str, offset: int) -> int:
    """Start of the line; if the line is part of a table, start of the table."""
    start = md.rfind("\n", 0, offset) + 1
    while start > 0 and md.startswith("|", start):
        prev = md.rfind("\n", 0, start - 1) + 1
        if not md.startswith("|", prev):
            break
        start = prev
    return start


def _add_pdf_pages_and_images(data: bytes, md: str, export: ImageExport) -> str:
    import pdfplumber
    import pypdfium2 as pdfium

    tokens_off = _words(md)
    tokens = [w for w, _ in tokens_off]

    # Find where each page starts in the Markdown via the first words of the page
    starts: list[int | None] = []
    page_words: list[list[dict]] = []
    pos = 0
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            ws = sorted(page.extract_words(), key=lambda w: (round(w["top"]), w["x0"]))
            page_words.append(ws)
            seq = [w for w, _ in _words(" ".join(w["text"] for w in ws))]
            hit = None
            for k in range(min(len(seq) - ANCHOR_WORDS + 1, MAX_ANCHOR_TRIES)):
                hit = _find(tokens, seq[k : k + ANCHOR_WORDS], pos, len(tokens))
                if hit is not None:
                    break
            starts.append(hit)
            if hit is not None:
                pos = hit

    n_pages = len(starts)
    char_start = [None if s is None else _line_start(md, tokens_off[s][1]) for s in starts]
    # pages whose start was not found (e.g. scans) go right before the next page that was found
    resolved = [next((c for c in char_start[i:] if c is not None), len(md)) for i in range(n_pages)]
    page_end = [resolved[i + 1] if i + 1 < n_pages else len(md) for i in range(n_pages)]

    inserts = [(resolved[i], 0, f"{export.page_marker(i + 1)}\n\n") for i in range(n_pages)]

    doc = pdfium.PdfDocument(data)
    try:
        for i in range(len(doc)):
            page = doc[i]
            try:
                tok_end = next((s for s in starts[i + 1 :] if s is not None), len(tokens))
                for img_top, png in _page_images(page, has_text=bool(page_words[i])):
                    token = export.add(png, ".png", prefiltered=True)
                    offset = _image_offset(md, tokens, tokens_off, page_words[i], img_top, starts[i] or 0, tok_end)
                    inserts.append((page_end[i] if offset is None else offset, 1, f"![]({token})\n\n"))
            finally:
                page.close()
    finally:
        doc.close()

    out, last = [], 0
    for offset, _, text in sorted(inserts, key=lambda x: (x[0], x[1])):
        out.append(md[last:offset])
        out.append(text)
        last = offset
    out.append(md[last:])
    return "".join(out)


def _page_images(page: Any, has_text: bool) -> list[tuple[float, bytes]]:
    """(distance from the top in pt, PNG bytes) for the relevant images on a page, top to bottom."""
    import pypdfium2.raw as pdfium_c

    width, height = page.get_size()
    found = []
    for obj in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=5):
        left, bottom, right, top = obj.get_bounds()
        if right - left < MIN_PDF_IMAGE_PT or top - bottom < MIN_PDF_IMAGE_PT:
            continue
        if has_text and (right - left) * (top - bottom) > 0.9 * width * height:
            continue  # background or letterhead behind real text
        try:
            buf = io.BytesIO()
            obj.get_bitmap(render=True).to_pil().save(buf, format="PNG")
        except Exception as exc:  # one unreadable image must not fail the whole document
            log.warning("Skipping unreadable PDF image: %s", exc)
            continue
        found.append((height - top, buf.getvalue()))
    return sorted(found, key=lambda x: x[0])


def _image_offset(
    md: str,
    tokens: list[str],
    tokens_off: list[tuple[str, int]],
    words: list[dict],
    img_top: float,
    tok_start: int,
    tok_end: int,
) -> int | None:
    """Position before the first text line at or below the top of the image, if it can be found."""
    below = [w for w in words if w["top"] >= img_top - 2]
    seq = [w for w, _ in _words(" ".join(w["text"] for w in below))][:ANCHOR_WORDS]
    if len(seq) < ANCHOR_WORDS:
        return None
    hit = _find(tokens, seq, tok_start, tok_end)
    return None if hit is None else _line_start(md, tokens_off[hit][1])
