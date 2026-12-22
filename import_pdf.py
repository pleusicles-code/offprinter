#!/usr/bin/env python3
"""Import single.pdf, double.pdf and triple.pdf from a box using PyMuPDF."""
import argparse
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil

ROOT = Path(__file__).resolve().parent.parent
EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}

def save_page(doc, page, destination, pymupdf):
    # Only extract directly when the page consists of one untransformed,
    # full-page JPEG with no other visible content.
    images = page.get_image_info(xrefs=True)
    if (page.rotation == 0 and len(images) == 1
            and not page.get_text().strip() and not page.get_drawings()
            and not page.first_annot and not page.first_widget):
        info = images[0]
        xref = info.get("xref", 0)
        a, b, c, d, e, f = info["transform"]
        rect = page.rect
        bounds = pymupdf.Rect(info["bbox"])
        if (xref and a > 0 and d > 0 and abs(b) < 0.001 and abs(c) < 0.001
                and all(abs(x-y) < 0.01 for x,y in zip(bounds, rect))
                and abs(a/d / (info["width"]/info["height"]) - 1) < 0.001
                and page.get_bboxlog() == [("fill-image", tuple(info["bbox"]))]):
            extracted = doc.extract_image(xref)
            if (extracted and extracted["ext"] in ("jpeg", "jpg")
                    and not extracted.get("smask")
                    and extracted.get("colorspace") == 3):
                destination.write_bytes(extracted["image"])
                return "original JPEG"
    page.get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False).save(
        destination, jpg_quality=95)
    return "rendered JPEG"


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
    total = sum(job[4] for job in jobs)
    print(f"Validated {len(jobs)} PDF(s): {total} pages, {sum(job[4] // job[3] for job in jobs)} offprints", flush=True)
    print("Extracting original JPEGs where safe; otherwise rendering at 300 DPI (JPEG quality 95)...", flush=True)
    started = time.monotonic()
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
                        filename = f"{name}_{i:06d}.jpg"
                        intermediate = Path(tmp) / filename
                        method = save_page(doc, page, intermediate, pymupdf)
                        staged.append((intermediate, folder / filename))
                        elapsed = time.monotonic() - started
                        done = len(staged)
                        eta = elapsed / done * (total - done)
                        print(f"  {method}: {pdf.name} page {i}/{count} | total {done}/{total} ({done/total:.1%}) | {intermediate.stat().st_size/1048576:.1f} MiB | elapsed {elapsed:.1f}s | preparation ETA {eta:.1f}s", flush=True)
            print(f"Image preparation complete in {time.monotonic()-started:.1f}s. Copying {total} images...", flush=True)
            copy_started = time.monotonic()
            for index, (intermediate, dest) in enumerate(staged, 1):
                if not dest.parent.exists():
                    dest.parent.mkdir()
                    directories.append(dest.parent)
                with dest.open("xb") as out:
                    created.append(dest)
                    with intermediate.open("rb") as src:
                        shutil.copyfileobj(src, out)
                elapsed = time.monotonic() - copy_started
                eta = elapsed / index * (total - index)
                print(f"  Copied {index}/{total} ({index/total:.1%}): {dest.relative_to(box)} | elapsed {elapsed:.1f}s | copy ETA {eta:.1f}s", flush=True)
    except BaseException:
        print("Import interrupted or failed; rolling back created files...", flush=True)
        for path in reversed(created):
            path.unlink()
        for folder in reversed(directories):
            folder.rmdir()
        raise
    print(f"Imported {len(created)} photographs in {time.monotonic()-started:.1f}s. Original PDFs retained.", flush=True)

if __name__ == "__main__":
    main()
