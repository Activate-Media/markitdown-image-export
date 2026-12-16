# markitdown-image-export

[![Tests](https://github.com/Activate-Media/markitdown-image-export/actions/workflows/tests.yml/badge.svg)](https://github.com/Activate-Media/markitdown-image-export/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/markitdown-image-export)](https://pypi.org/project/markitdown-image-export/)

A [markitdown](https://github.com/microsoft/markitdown) plugin that exports images embedded in documents as files and links them from the Markdown.

markitdown extracts text well, but images (screenshots, photos, scanned pages) are either dropped or end up as unusable placeholders. This plugin keeps every relevant image as a file and puts a link at its position, for example:

```markdown
![Image 1 on page 3, not extracted](<report_images/page-03-image-1.png>)
```

An LLM or coding agent can then read the Markdown and open only the images it actually needs, instead of processing the whole original document. Everything runs locally: no LLM calls, no OCR, no network access.

## Supported formats

| Format | Images | Position in the Markdown | File names |
|---|---|---|---|
| PDF | embedded images, scanned pages | correct page; within the page before the first text line at or below the image; plus `<!-- Page N -->` markers | `page-03-image-1.png` |
| PPTX | pictures on slides | where the picture is | `slide-02-image-1.jpg` |
| DOCX | inline pictures | where the picture is | `image-001.png` |
| XLSX | pictures on worksheets | after the sheet's table | `image-001.png` |
| EPUB | images in chapters | where the image is | `image-001.png` |
| HTML (and other HTML-based input) | embedded `data:` images; remote URLs stay links | where the image is | `image-001.png` |
| JPG, PNG, GIF, WEBP, BMP, TIFF | the file itself | at the top | `image-001.jpg` |
| ZIP | all of the above, for the files inside | as above | numbered |

**Skipped images**

- images that occur more than once in the same document: logos, letterheads, slide decoration. All occurrences are dropped, so an illustration that is deliberately repeated is dropped as well.
- images smaller than 40 px (40 pt in PDFs), e.g. icons
- in PDFs, full-page background images on pages that have text

Images keep their format (the file extension is derived from the MIME type or file name); images from PDFs are stored as PNG. If the same image appears in different files of a ZIP archive, it is stored once and linked from each place.

**Not covered:** attachments of Outlook `.msg` files and images in Word headers and footers, because markitdown does not read them. SVG, EMF and WMF images are exported, but not every LLM can open them.

## Installation

```bash
pip install markitdown-image-export
```

From a checkout, with test dependencies:

```bash
pip install -e ".[dev]"
pytest
```

Python 3.10+ is required. markitdown is installed with the `pdf`, `docx`, `pptx` and `xlsx` extras; EPUB, HTML and ZIP need no extras.

## Usage

### In Python

```python
from pathlib import Path
from markitdown import MarkItDown
from markitdown_image_export import ImageExport

md = MarkItDown(enable_plugins=True)
export = ImageExport()                      # ImageExport(language="de") for German labels
result = md.convert("report.pptx", image_export=export, keep_data_uris=True)
markdown, image_count = export.finalize(result.markdown, Path("out/report_images"))
Path("out/report.md").write_text(markdown, encoding="utf-8")
```

- `image_export=` turns the plugin on for this call. Without it markitdown behaves exactly as without the plugin (covered by tests).
- `keep_data_uris=True` lets the plugin pick up images embedded as `data:` URIs (HTML).
- `finalize()` writes the images to the given directory and returns the final Markdown. Links are relative to the directory's parent; pass `link_prefix=` to change that.
- `ImageExport(max_image_bytes=…)` skips images above a size limit (default 50 MB). Images are kept in memory until `finalize()`.
- Images that cannot be decoded are skipped with a warning on the `markitdown_image_export` logger instead of failing the conversion.

The markitdown command line (`markitdown --use-plugins`) cannot pass the `image_export` option, so the plugin has no effect there. Use the Python API or the script below.

### Folder workflow: `convert.py`

```bash
python convert.py              # convert new or changed files from input/ to output/
python convert.py --watch      # keep watching input/
python convert.py --force      # convert everything again
python convert.py report.pdf   # convert specific files
python convert.py --lang de    # German alt texts, file names and page markers
```

Every file becomes `output/<name>.md`, its images go to `output/<name>_images/`. If two inputs share a name (`report.pdf`, `report.docx`), the extension is kept (`report.pdf.md`). The contents of `input/` and `output/` are ignored by git.

## Measuring PDF text quality: `evaluate.py`

```bash
python evaluate.py input/report.pdf output/report.md
python evaluate.py input/report.pdf output/report.md --ignore "Page \d+ of \d+"
```

Compares the Markdown with the PDF's text layer and prints word recall, word precision, character-level order similarity and the lists of missing and extra words. Page markers and image links are ignored. `--ignore` removes running headers or footers from both texts.

Note that markitdown reproduces almost exactly this text layer, so the scores are close to 100% by design. They show whether text is missing, not whether headings, lists or tables are well structured.

## How it works

- **DOCX, PPTX, XLSX:** markitdown calls `_image_to_html` for every embedded picture. The plugin overrides this hook, registers the image and returns a placeholder.
- **PDF:** after markitdown has produced the text, the plugin reads the images with pypdfium2 and finds the start of each page in the Markdown via the first words on the page (from pdfplumber). Images are placed before the first text line at or below their top edge.
- **EPUB, image files:** subclasses of the built-in converters resolve the image references.
- `finalize()` filters the collected images, writes the files and replaces the placeholders with links.

### Compatibility

`_image_to_html` and the converter classes are internal markitdown APIs. The dependency is therefore pinned to `markitdown>=0.1.10,<0.2`, and new markitdown releases should be checked with the test suite (`pytest`) before widening the range.

### Limitations

- PDF image positions assume unrotated pages.
- Archive limits (ZIP bombs, nesting) are enforced by markitdown's own ZIP handling, not by this plugin.

## License

MIT © Activate Media GmbH, see [LICENSE](LICENSE). Maintained by Alexander Schell.
