#!/usr/bin/env python3
"""Import single.pdf, double.pdf and triple.pdf from a box using PyMuPDF."""
import argparse
import time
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
    total = sum(job[4] for job in jobs)
    print(f"Validated {len(jobs)} PDF(s): {total} pages, {sum(job[4] // job[3] for job in jobs)} offprints", flush=True)
    print("Rendering at 300 DPI to temporary PNG files...", flush=True)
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
                        filename = f"{name}_{i:06d}.png"
                        intermediate = Path(tmp) / filename
                        # Render the visible page, respecting rotation and cropping.
                        # PNG avoids introducing further lossy compression.
                        page.get_pixmap(dpi=300, colorspace=pymupdf.csRGB, alpha=False).save(intermediate)
                        staged.append((intermediate, folder / filename))
                        elapsed = time.monotonic() - started
                        done = len(staged)
                        eta = elapsed / done * (total - done)
                        print(f"  Rendered {pdf.name} page {i}/{count} | total {done}/{total} ({done/total:.1%}) | {intermediate.stat().st_size/1048576:.1f} MiB | elapsed {elapsed:.1f}s | render ETA {eta:.1f}s", flush=True)
            print(f"Rendering complete in {time.monotonic()-started:.1f}s. Copying {total} images...", flush=True)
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
