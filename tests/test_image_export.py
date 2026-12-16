import re

import pytest
from markitdown import MarkItDown

from markitdown_image_export import ImageExport

LINK = re.compile(r"!\[([^\]]*)\]\(<([^>]*)>\)")


@pytest.fixture(scope="module")
def md():
    return MarkItDown(enable_plugins=True)


def run(md, path, tmp_path, language="en"):
    export = ImageExport(language=language)
    result = md.convert(str(path), image_export=export, keep_data_uris=True)
    markdown, count = export.finalize(result.markdown, tmp_path / "images")
    return markdown, count, LINK.findall(markdown)


@pytest.mark.parametrize("kind", ["docx", "pptx", "xlsx", "epub", "pdf"])
def test_output_unchanged_without_option(files, kind):
    plain = MarkItDown().convert(str(files[kind])).markdown
    with_plugin = MarkItDown(enable_plugins=True).convert(str(files[kind])).markdown
    assert with_plugin == plain


def test_docx_skips_repeated_logo_and_tiny_icon(md, files, tmp_path):
    markdown, count, links = run(md, files["docx"], tmp_path)
    assert count == 2
    assert [target for _, target in links] == ["images/image-001.png", "images/image-002.jpg"]
    assert markdown.index("Before the screenshot") < markdown.index("image-001.png") < markdown.index("A photo")
    assert sorted(p.name for p in (tmp_path / "images").iterdir()) == ["image-001.png", "image-002.jpg"]


def test_pptx_names_images_by_slide(md, files, tmp_path):
    _, count, links = run(md, files["pptx"], tmp_path)
    assert count == 2  # the logo on every slide is skipped
    assert links == [
        ("Image 1 on slide 1, not extracted", "images/slide-01-image-1.png"),
        ("Image 1 on slide 2, not extracted", "images/slide-02-image-1.jpg"),
    ]


def test_xlsx(md, files, tmp_path):
    _, count, links = run(md, files["xlsx"], tmp_path)
    assert count == 1 and links[0][1] == "images/image-001.png"


def test_html_data_uri_exported_remote_link_kept(md, files, tmp_path):
    markdown, count, _ = run(md, files["html"], tmp_path)
    assert count == 1
    assert "](https://example.com/x.png)" in markdown
    assert "base64" not in markdown


def test_epub(md, files, tmp_path):
    _, count, _ = run(md, files["epub"], tmp_path)
    assert count == 1


def test_image_file(md, files, tmp_path):
    _, count, links = run(md, files["photo.jpg"], tmp_path)
    assert count == 1 and links[0][1] == "images/image-001.jpg"


def test_zip_keeps_same_image_from_different_files(md, files, tmp_path):
    _, count, links = run(md, files["zip"], tmp_path)
    # screenshot + photo from the DOCX, and the photo again as its own file (saved once, linked twice)
    assert count == 2
    assert len(links) == 3
    assert links[1][1] == links[2][1]


def test_pdf_pages_and_position(md, files, tmp_path):
    markdown, count, links = run(md, files["pdf"], tmp_path)
    assert count == 1  # the logo on both pages is skipped
    assert links == [("Image 1 on page 1, not extracted", "images/page-01-image-1.png")]
    order = ["<!-- Page 1 -->", "First line on page one", "page-01-image-1.png", "Text below", "<!-- Page 2 -->"]
    positions = [markdown.index(s) for s in order]
    assert positions == sorted(positions)


def test_pdf_scan_without_text(md, files, tmp_path):
    markdown, count, _ = run(md, files["scan"], tmp_path)
    assert count == 1
    assert markdown.lstrip().startswith("<!-- Page 1 -->")  # markitdown emits a form feed for empty pages


def test_german_labels(md, files, tmp_path):
    markdown, _, links = run(md, files["pdf"], tmp_path, language="de")
    assert "<!-- Seite 1 -->" in markdown
    assert links == [("Bild 1 auf Seite 1, nicht ausgelesen", "images/seite-01-bild-1.png")]


def test_unknown_language():
    with pytest.raises(ValueError):
        ImageExport(language="xx")


def test_xlsx_image_follows_its_sheet_table(md, files, tmp_path):
    markdown, _, _ = run(md, files["xlsx"], tmp_path)
    assert markdown.index("| Jan | 10 |") < markdown.index("image-001.png")


def test_epub_url_encoded_path(md, files, tmp_path):
    _, count, _ = run(md, files["epub_space"], tmp_path)
    assert count == 1


def test_wrong_option_type_is_ignored(files):
    plain = MarkItDown().convert(str(files["docx"])).markdown
    assert MarkItDown(enable_plugins=True).convert(str(files["docx"]), image_export="yes").markdown == plain


def test_document_text_cannot_pose_as_placeholder(tmp_path):
    export = ImageExport()
    token = export.add(b"\x89PNG fake", ".png")
    fake = token.rsplit("-", 1)[0] + "-999"
    markdown, count = export.finalize(f"![]({fake}) ![](mie-img-0) ![]({token})", tmp_path / "images")
    assert f"![]({fake})" in markdown and "![](mie-img-0)" in markdown  # left untouched
    assert count == 1


@pytest.mark.parametrize("ext", ["/../../evil", "../x", ".PNG;rm", "." + "a" * 20])
def test_unsafe_extension_cannot_escape_image_dir(tmp_path, ext):
    export = ImageExport()
    token = export.add(b"not an image", ext)
    export.finalize(f"![]({token})", tmp_path / "images")
    written = [p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()]
    assert written == ["images/image-001.bin"]


def test_link_prefix(md, files, tmp_path):
    export = ImageExport()
    result = md.convert(str(files["photo.jpg"]), image_export=export)
    markdown, _ = export.finalize(result.markdown, tmp_path / "images", link_prefix="assets/img")
    assert "(<assets/img/image-001.jpg>)" in markdown
    with pytest.raises(ValueError):
        ImageExport().finalize("", tmp_path, link_prefix="a>b")


def test_max_image_bytes(md, files, tmp_path):
    export = ImageExport(max_image_bytes=100)
    result = md.convert(str(files["photo.jpg"]), image_export=export)
    _, count = export.finalize(result.markdown, tmp_path / "images")
    assert count == 0
