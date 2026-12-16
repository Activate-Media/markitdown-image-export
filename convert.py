"""Convert files from input/ to Markdown in output/ using markitdown and this plugin.

Each file becomes output/<name>.md. If it contains images, they are written to
output/<name>_images/ and linked from the Markdown. Runs locally: no LLM, no OCR.

Usage:
    python convert.py                  convert new or changed files in input/
    python convert.py --watch          keep watching input/
    python convert.py --force          convert everything again
    python convert.py report.pdf ...   convert the given files
    python convert.py --lang de        German alt texts, file names and page markers
"""

import argparse
import shutil
import sys
import time
from pathlib import Path

from markitdown import MarkItDown

from markitdown_image_export import ImageExport

BASE = Path(__file__).resolve().parent
INPUT_DIR = BASE / "input"
OUTPUT_DIR = BASE / "output"
POLL_SECONDS = 2
IMAGE_DIR_SUFFIX = {"en": "_images", "de": "_bilder"}


def output_stem(src: Path, siblings: list[Path]) -> str:
    """``report`` for report.pdf, but ``report.pdf`` if another file is also called report.*"""
    clash = any(p != src and p.stem == src.stem for p in siblings)
    return src.name if clash else src.stem


def convert(md: MarkItDown, src: Path, stem: str, language: str) -> bool:
    target = OUTPUT_DIR / f"{stem}.md"
    image_dir = OUTPUT_DIR / f"{stem}{IMAGE_DIR_SUFFIX[language]}"
    started = time.monotonic()
    try:
        export = ImageExport(language=language)
        result = md.convert(str(src), image_export=export, keep_data_uris=True)
        if image_dir.exists():
            shutil.rmtree(image_dir)
        markdown, image_count = export.finalize(result.markdown, image_dir)
        target.write_text(markdown, encoding="utf-8")
    except Exception as exc:  # report and continue with the remaining files
        print(f"✗ {src.name}: {exc}", file=sys.stderr, flush=True)
        return False
    images = f", {image_count} image(s)" if image_count else ""
    print(f"✓ {src.name} → output/{target.name}{images} ({time.monotonic() - started:.1f}s)", flush=True)
    return True


def input_files() -> list[Path]:
    return sorted(p for p in INPUT_DIR.iterdir() if p.is_file() and not p.name.startswith("."))


def pending(files: list[Path], force: bool) -> list[Path]:
    if force:
        return files
    return [
        p
        for p in files
        if not (target := OUTPUT_DIR / f"{output_stem(p, files)}.md").exists()
        or target.stat().st_mtime < p.stat().st_mtime
    ]


def is_stable(path: Path) -> bool:
    """True once the file size stops changing (copying has finished)."""
    size = path.stat().st_size
    time.sleep(1)
    return size > 0 and path.stat().st_size == size


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path, help="convert these files instead of input/")
    parser.add_argument("--watch", action="store_true", help="watch input/ and convert new files")
    parser.add_argument("--force", action="store_true", help="also convert files that are already converted")
    parser.add_argument("--lang", choices=sorted(IMAGE_DIR_SUFFIX), default="en", help="language of the image labels")
    args = parser.parse_args()

    INPUT_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)
    md = MarkItDown(enable_plugins=True)

    if args.files:
        results = [convert(md, f, output_stem(f, args.files), args.lang) for f in args.files]
        return 0 if all(results) else 1

    failed: dict[Path, float] = {}  # file -> mtime when it failed; retried once the file changes
    if args.watch:
        print(f"Watching {INPUT_DIR} … (Ctrl+C to stop)", flush=True)
    while True:
        files = input_files()
        todo = [p for p in pending(files, args.force) if failed.get(p) != p.stat().st_mtime]
        for src in todo:
            if args.watch and not is_stable(src):
                continue  # still being copied, retry on the next round
            if not convert(md, src, output_stem(src, files), args.lang):
                failed[src] = src.stat().st_mtime
        args.force = False  # --force only applies to the first round
        if not args.watch:
            if not todo:
                print("Nothing new in input/.")
            return 1 if failed else 0
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
