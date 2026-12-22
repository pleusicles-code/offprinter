#!/usr/bin/env python3
"""Import single.pdf, double.pdf and triple.pdf from a box using PyMuPDF."""
import argparse
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

ROOT = Path(__file__).resolve().parent.parent
EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("box", type=int)
    args = parser.parse_args()
    if not 1 <= args.box <= 999:
        parser.error("Box number must be 1–999")
    box = ROOT / f"Box{args.box:03d}"
    if not box.is_dir():
        parser.error(f"Missing directory: {box}")
    try:
        import pymupdf
    except ImportError:
        parser.error("Install PyMuPDF: python -m pip install pymupdf")
    jobs = []
    for name, size in (("single", 1), ("double", 2), ("triple", 3)):
        pdf = box / f"{name}.pdf"
        if not pdf.exists():
            continue
        folder = box if size == 1 else box / name
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            parser.error(f"Invalid destination: {folder}")
        if folder.exists() and any(p.suffix.lower() in EXTENSIONS or p.name.lower().endswith((".json", ".json.bak")) for p in folder.iterdir()):
            parser.error(f"Existing photographs or JSON in {folder}; refusing to mix imports")
        with pymupdf.open(pdf) as doc:
            count = len(doc)
            if doc.needs_pass or not count or count % size:
                parser.error(f"{pdf}: inaccessible or invalid page count ({count}) for groups of {size}")
        jobs.append((pdf, folder, name, size, count))
    if not jobs:
        parser.error("No single.pdf, double.pdf or triple.pdf found")
    created = []
    directories = []
    try:
        with TemporaryDirectory(prefix="offprinter-pdf-") as tmp:
            staged = []
            for pdf, folder, name, size, count in jobs:
                print(f"{pdf.name}: {count} pages, {count // size} offprints", flush=True)
                with pymupdf.open(pdf) as doc:
                    if len(doc) != count:
                        raise ValueError(f"Page count changed: {pdf}")
                    for i, page in enumerate(doc, 1):
                        filename = f"{name}_{i:06d}.png"
                        intermediate = Path(tmp) / filename
                        # Render the visible page, respecting rotation and cropping.
                        # PNG avoids introducing further lossy compression.
                        page.get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False).save(intermediate)
                        staged.append((intermediate, folder / filename))
            for intermediate, dest in staged:
                if not dest.parent.exists():
                    dest.parent.mkdir()
                    directories.append(dest.parent)
                with dest.open("xb") as out:
                    created.append(dest)
                    with intermediate.open("rb") as src:
                        shutil.copyfileobj(src, out)
    except BaseException:
        for path in reversed(created):
            path.unlink()
        for folder in reversed(directories):
            folder.rmdir()
        raise
    print(f"Imported {len(created)} photographs. Original PDFs retained.")

if __name__ == "__main__":
    main()
