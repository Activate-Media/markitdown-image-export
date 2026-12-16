"""Collect, filter and save images; replace the placeholders in the Markdown."""

from __future__ import annotations

import base64
import binascii
import bisect
import hashlib
import io
import mimetypes
import re
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

MIN_IMAGE_PX = 40  # smaller images (icons, bullets) are skipped
DEFAULT_MAX_IMAGE_BYTES = 50 * 1024 * 1024

# ![alt](target), target optionally wrapped in <…>
IMAGE_MD = re.compile(r"!\[(?P<alt>[^\]]*)\]\((?P<target><[^>]*>|[^)\s]*)\)")
DATA_URI = re.compile(r"data:(?P<mime>image/[\w.+-]+);base64,(?P<data>[A-Za-z0-9+/=\s]+)")
SLIDE_MARKER = re.compile(r"<!-- Slide number: (\d+) -->")  # written by markitdown's PPTX converter
SAFE_EXT = re.compile(r"\.[a-z0-9]{1,8}")

LABELS = {
    "en": {
        "page_marker": "<!-- Page {n} -->",
        "page_marker_re": r"<!-- Page (\d+) -->",
        "file": {"page": "page", "slide": "slide", "image": "image"},
        "text": {"page": "page", "slide": "slide"},
        "alt": "Image {nr}{place}, not extracted",
        "place": " on {where} {number}",
    },
    "de": {
        "page_marker": "<!-- Seite {n} -->",
        "page_marker_re": r"<!-- Seite (\d+) -->",
        "file": {"page": "seite", "slide": "folie", "image": "bild"},
        "text": {"page": "Seite", "slide": "Folie"},
        "alt": "Bild {nr}{place}, nicht ausgelesen",
        "place": " auf {where} {number}",
    },
}


@dataclass
class _Image:
    data: bytes
    ext: str
    group: int  # document the image belongs to; repeats only count within one document
    prefiltered: bool = False  # size already checked by the converter (PDF measures in pt)
    sha: str = field(init=False)

    def __post_init__(self) -> None:
        self.sha = hashlib.sha256(self.data).hexdigest()


class ImageExport:
    """Collects the images of one conversion. Pass it as ``image_export=`` to ``MarkItDown.convert``.

    The converters register every image with :meth:`add` and put the returned
    placeholder into the Markdown. :meth:`finalize` then drops repeated and tiny
    images, writes the remaining ones and replaces the placeholders with links.

    :param language: ``"en"`` or ``"de"``; used for alt texts, file names and PDF page markers.
    :param max_image_bytes: images larger than this are skipped (protects against huge embedded files).
    """

    def __init__(self, language: str = "en", max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES) -> None:
        if language not in LABELS:
            raise ValueError(f"language must be one of {sorted(LABELS)}")
        self._labels = LABELS[language]
        self._max_image_bytes = max_image_bytes
        # A random prefix, so text inside a document cannot pose as a placeholder
        self._token_prefix = f"mie-{uuid.uuid4().hex[:12]}-"
        self._images: list[_Image] = []
        self._groups = 0
        self._stack: list[int] = [0]

    @property
    def max_image_bytes(self) -> int:
        return self._max_image_bytes

    @contextmanager
    def document(self):
        """Scope for the images of one (sub-)document, e.g. one file inside a ZIP."""
        self._groups += 1
        self._stack.append(self._groups)
        try:
            yield
        finally:
            self._stack.pop()

    def add(self, data: bytes, ext: str | None = None, mimetype: str | None = None, prefiltered: bool = False) -> str:
        """Register an image and return the placeholder target to use in ``![](…)``."""
        self._images.append(_Image(data, _normalise_ext(ext, mimetype, data), self._stack[-1], prefiltered))
        return f"{self._token_prefix}{len(self._images) - 1}"

    def page_marker(self, n: int) -> str:
        return self._labels["page_marker"].format(n=n)

    def finalize(self, markdown: str, image_dir: Path, link_prefix: str | None = None) -> tuple[str, int]:
        """Write the images to ``image_dir`` and replace the placeholders with links.

        Links use ``link_prefix`` (default: ``image_dir.name``, i.e. the Markdown file is
        expected next to ``image_dir``). Returns the Markdown and the number of files written.
        """
        link_prefix = image_dir.name if link_prefix is None else link_prefix
        if re.search(r"[<>\n]", link_prefix):
            raise ValueError("link_prefix must not contain '<', '>' or line breaks")

        markdown = IMAGE_MD.sub(self._data_uri_to_placeholder, markdown)
        refs = [(m, self._image_for(m)) for m in IMAGE_MD.finditer(markdown)]
        refs = [(m, img) for m, img in refs if img is not None]
        uses = Counter((img.group, img.sha) for _, img in refs)
        locate = _Locator(markdown, re.compile(self._labels["page_marker_re"]))

        counters: dict[str, int] = defaultdict(int)
        saved: dict[str, str] = {}  # sha -> file name; identical images from different documents share a file
        out, last = [], 0
        for m, img in refs:
            out.append(markdown[last : m.start()])
            last = m.end()
            if uses[(img.group, img.sha)] > 1 or not self._worth_keeping(img):
                continue  # repeated (logo, letterhead) or too small/large
            where, number = locate(m.start())
            name, nr = self._file_name(where, number, img.ext, counters)
            if img.sha not in saved:
                _write(image_dir, name, img.data)
                saved[img.sha] = name
            out.append(f"![{self._alt(nr, where, number)}](<{link_prefix}/{saved[img.sha]}>)")
        out.append(markdown[last:])
        return re.sub(r"\n{3,}", "\n\n", "".join(out)), len(saved)

    def _data_uri_to_placeholder(self, m: re.Match) -> str:
        """Embedded data: URIs (HTML, e-mail bodies …) become placeholders as well."""
        uri = DATA_URI.fullmatch(m.group("target").strip("<>"))
        if not uri:
            return m.group(0)
        try:
            data = base64.b64decode(re.sub(r"\s", "", uri.group("data")), validate=True)
        except binascii.Error:
            return m.group(0)
        return f"![{m.group('alt')}]({self.add(data, mimetype=uri.group('mime'))})"

    def _image_for(self, m: re.Match) -> _Image | None:
        target = m.group("target").strip("<>")
        if not target.startswith(self._token_prefix):
            return None
        index = target[len(self._token_prefix) :]
        if not index.isdigit() or int(index) >= len(self._images):
            return None
        return self._images[int(index)]

    def _worth_keeping(self, img: _Image) -> bool:
        if len(img.data) > self._max_image_bytes:
            return False
        if img.prefiltered:
            return True
        size = _pixel_size(img.data)
        return size is None or min(size) >= MIN_IMAGE_PX  # unknown size (SVG, EMF …): keep

    def _file_name(self, where: str | None, number: int, ext: str, counters: dict[str, int]) -> tuple[str, int]:
        words = self._labels["file"]
        key = f"{words[where]}-{number:02d}" if where else words["image"]
        counters[key] += 1
        nr = counters[key]
        name = f"{key}-{words['image']}-{nr}{ext}" if where else f"{key}-{nr:03d}{ext}"
        return name, nr

    def _alt(self, nr: int, where: str | None, number: int) -> str:
        place = self._labels["place"].format(where=self._labels["text"][where], number=number) if where else ""
        return self._labels["alt"].format(nr=nr, place=place)


class _Locator:
    """Finds the closest page or slide marker before a position in the Markdown."""

    def __init__(self, markdown: str, page_re: re.Pattern) -> None:
        markers = [(m.start(), "page", int(m.group(1))) for m in page_re.finditer(markdown)]
        markers += [(m.start(), "slide", int(m.group(1))) for m in SLIDE_MARKER.finditer(markdown)]
        markers.sort()
        self._positions = [pos for pos, _, _ in markers]
        self._markers = markers

    def __call__(self, pos: int) -> tuple[str | None, int]:
        i = bisect.bisect_left(self._positions, pos) - 1
        if i < 0:
            return None, 0
        _, kind, number = self._markers[i]
        return kind, number


def _write(image_dir: Path, name: str, data: bytes) -> None:
    image_dir.mkdir(parents=True, exist_ok=True)
    path = image_dir / name
    if path.resolve().parent != image_dir.resolve():  # names are built from safe parts; never write elsewhere
        raise ValueError(f"refusing to write outside {image_dir}: {name}")
    path.write_bytes(data)


def _pixel_size(data: bytes) -> tuple[int, int] | None:
    try:
        with Image.open(io.BytesIO(data)) as image:
            return image.size
    except Exception:  # not a raster format Pillow can read
        return None


def _normalise_ext(ext: str | None, mimetype: str | None, data: bytes) -> str:
    if not ext and mimetype:
        ext = mimetypes.guess_extension(mimetype.split(";")[0].strip())
    if not ext:
        try:
            with Image.open(io.BytesIO(data)) as image:
                ext = image.format
        except Exception:
            ext = None
    ext = "." + (ext or "bin").lower().lstrip(".")
    ext = {".jpe": ".jpg", ".jpeg": ".jpg", ".tif": ".tiff"}.get(ext, ext)
    return ext if SAFE_EXT.fullmatch(ext) else ".bin"
