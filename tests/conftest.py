"""Builds small test documents on the fly, so no binary fixtures live in the repository."""

import base64
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageDraw


def _image(width: int, height: int, color: str, label: str, fmt: str = "PNG") -> bytes:
    image = Image.new("RGB", (width, height), color)
    ImageDraw.Draw(image).text((10, 10), label, fill="black")
    buf = io.BytesIO()
    image.save(buf, fmt)
    return buf.getvalue()


@pytest.fixture(scope="session")
def files(tmp_path_factory) -> dict[str, Path]:
    d = tmp_path_factory.mktemp("docs")
    images = {
        "shot.png": _image(800, 500, "lightblue", "SCREENSHOT"),
        "photo.jpg": _image(600, 400, "orange", "PHOTO", "JPEG"),
        "logo.png": _image(200, 80, "gold", "LOGO"),
        "icon.png": _image(16, 16, "red", ""),
    }
    for name, data in images.items():
        (d / name).write_bytes(data)
    out = {name: d / name for name in images}

    from docx import Document
    from docx.shared import Cm

    doc = Document()
    doc.add_heading("Report", 1)
    doc.add_picture(str(d / "logo.png"), width=Cm(4))
    doc.add_paragraph("Before the screenshot.")
    doc.add_picture(str(d / "shot.png"), width=Cm(12))
    doc.add_paragraph("Tiny icon:")
    doc.add_picture(str(d / "icon.png"), width=Cm(0.5))
    doc.add_paragraph("A photo follows.")
    doc.add_picture(str(d / "photo.jpg"), width=Cm(8))
    doc.add_paragraph("The end.")
    doc.add_picture(str(d / "logo.png"), width=Cm(4))
    out["docx"] = d / "test.docx"
    doc.save(out["docx"])

    from pptx import Presentation
    from pptx.util import Inches

    pres = Presentation()
    for i, picture in enumerate(["shot.png", "photo.jpg", None], 1):
        slide = pres.slides.add_slide(pres.slide_layouts[5])
        slide.shapes.title.text = f"Slide {i}"
        slide.shapes.add_picture(str(d / "logo.png"), Inches(8), Inches(0.2), Inches(1.5))
        if picture:
            slide.shapes.add_picture(str(d / picture), Inches(1), Inches(2), Inches(5))
    out["pptx"] = d / "test.pptx"
    pres.save(out["pptx"])

    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as SheetImage

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sales"
    sheet.append(["Month", "Value"])
    sheet.append(["Jan", 10])
    sheet.add_image(SheetImage(str(d / "shot.png")), "D2")
    out["xlsx"] = d / "test.xlsx"
    workbook.save(out["xlsx"])

    encoded = base64.b64encode(images["shot.png"]).decode()
    out["html"] = d / "test.html"
    out["html"].write_text(
        "<html><body><h1>Page</h1><p>Text</p>"
        f'<img alt="chart" src="data:image/png;base64,{encoded}">'
        '<img alt="remote" src="https://example.com/x.png"></body></html>'
    )

    out["epub"] = d / "test.epub"
    with zipfile.ZipFile(out["epub"], "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" '
            'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
            '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        z.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Book</dc:title></metadata>'
            '<manifest><item id="c1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="i1" href="images/shot.png" media-type="image/png"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        z.writestr(
            "OEBPS/text/ch1.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Chapter 1</h1>'
            '<p>Text in the book.</p><img src="../images/shot.png" alt="figure"/></body></html>',
        )
        z.writestr("OEBPS/images/shot.png", images["shot.png"])

    # EPUB whose image path contains a space (referenced URL-encoded)
    out["epub_space"] = d / "space.epub"
    with zipfile.ZipFile(out["epub"]) as src, zipfile.ZipFile(out["epub_space"], "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "OEBPS/images/shot.png":
                dst.writestr("OEBPS/images/my shot.png", data)
                continue
            if item.filename == "OEBPS/text/ch1.xhtml":
                data = data.replace(b"../images/shot.png", b"../images/my%20shot.png")
            if item.filename == "OEBPS/content.opf":
                data = data.replace(b"images/shot.png", b"images/my%20shot.png")
            dst.writestr(item, data)

    out["zip"] = d / "test.zip"
    with zipfile.ZipFile(out["zip"], "w") as z:
        z.write(out["docx"], "report.docx")
        z.write(d / "photo.jpg", "photo.jpg")

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    out["pdf"] = d / "test.pdf"
    width, height = A4
    pdf = canvas.Canvas(str(out["pdf"]), pagesize=A4)
    for page, lines in enumerate([["First line on page one", "Text below the screenshot"], ["Second page text"]]):
        pdf.drawImage(str(d / "logo.png"), width - 200, height - 90, 150, 60)  # on every page
        pdf.drawString(72, height - 120, lines[0])
        if page == 0:
            pdf.drawImage(str(d / "shot.png"), 72, height - 450, 400, 250)
            pdf.drawString(72, height - 480, lines[1])
        pdf.showPage()
    pdf.save()

    out["scan"] = d / "scan.pdf"
    Image.open(io.BytesIO(images["shot.png"])).save(out["scan"], "PDF")
    return out
