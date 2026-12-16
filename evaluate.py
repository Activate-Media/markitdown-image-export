"""Measure how completely a Markdown file reproduces the text layer of a PDF.

Reports word recall (is something missing?), word precision (was something added?)
and a character-level order similarity. Page markers, image links and Markdown
syntax are ignored. Only meaningful for PDFs that have a text layer.

Usage:
    python evaluate.py input/report.pdf output/report.md
    python evaluate.py input/report.pdf output/report.md --ignore "Page \\d+ of \\d+"
"""

import argparse
import difflib
import re
from collections import Counter
from pathlib import Path

import pypdfium2 as pdfium

WORD = re.compile(r"[\w@.:/+-]+")
NORMALISE = str.maketrans({"\u2013": "-", "\u201e": '"', "\u201c": '"', "\u201d": '"', "\u00ad": None})  # dash, quotes, soft hyphen


def pdf_text(path: Path) -> str:
    doc = pdfium.PdfDocument(path)
    try:
        return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


def markdown_text(path: Path) -> str:
    text = path.read_text(encoding="utf-8").replace("&amp;", "&")
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)  # image links
    text = re.sub(r"(?m)^\s*[-•]\s+", " ", text)  # list bullets
    return re.sub(r"<!--.*?-->|[#|*]|-{3,}", " ", text)  # comments, headings, tables, emphasis


def words(text: str) -> list[str]:
    return WORD.findall(text.translate(NORMALISE).lower())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("markdown", type=Path)
    parser.add_argument(
        "--ignore",
        action="append",
        default=[],
        metavar="REGEX",
        help="remove matches from both texts before comparing (e.g. running headers/footers); repeatable",
    )
    args = parser.parse_args()

    reference, output = pdf_text(args.pdf), markdown_text(args.markdown)
    for pattern in args.ignore:
        reference = re.sub(pattern, " ", reference)
        output = re.sub(pattern, " ", output)

    ref_words, out_words = words(reference), words(output)
    ref_count, out_count = Counter(ref_words), Counter(out_words)
    common = sum((ref_count & out_count).values())
    order = difflib.SequenceMatcher(None, " ".join(ref_words), " ".join(out_words), autojunk=False).ratio()

    print(f"Words in PDF: {len(ref_words)}, in Markdown: {len(out_words)}")
    print(f"Recall: {common / max(len(ref_words), 1):.1%}  Precision: {common / max(len(out_words), 1):.1%}")
    print(f"Order similarity (characters): {order:.1%}")
    print("Missing in Markdown:", sorted((ref_count - out_count).elements()))
    print("Extra in Markdown:", sorted((out_count - ref_count).elements()))


if __name__ == "__main__":
    main()
