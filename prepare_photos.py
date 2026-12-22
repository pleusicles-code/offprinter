#!/usr/bin/env python3
"""Audit and normalize offprint photo names; dry-run unless --apply."""
import argparse
import csv
import re
import sys
from datetime import datetime
from pathlib import Path
from PIL import Image

EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"}

def natural(p):
    return [(0, int(x)) if x.isdigit() else (1, x.lower())
            for x in re.split(r"(\d+)", p.name)]

def capture(p):
    try:
        with Image.open(p) as im:
            exif = im.getexif()
            nested = exif.get_ifd(34665)
            for tag, sub, source in [(36867, 37521, "DateTimeOriginal"),
                                      (36868, 37522, "DateTimeDigitized")]:
                raw = nested.get(tag) or exif.get(tag)
                if raw:
                    try:
                        dt = datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S")
                        fraction = str(nested.get(sub) or exif.get(sub) or "").strip("\x00 ")
                        if fraction.isdigit():
                            dt = dt.replace(microsecond=int((fraction+"000000")[:6]))
                        return dt, source
                    except ValueError:
                        pass
    except (OSError, ValueError, TypeError, SyntaxError):
        return None, "unreadable metadata"
    m = re.search(r"(?<!\d)(20\d{6})[_ -]?(\d{6})(?!\d)", p.stem)
    if m:
        try:
            return datetime.strptime("".join(m.groups()), "%Y%m%d%H%M%S"), "filename"
        except ValueError:
            pass
    return None, "unknown"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--box", help="Box number or inclusive range, e.g. 20-30")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--report", type=Path, default=Path("photo_preparation.csv"))
    parser.add_argument("--pair-gap", type=float, default=30, help="Warn above this many seconds")
    args = parser.parse_args()
    root = args.root.resolve()
    boxes = sorted(p for p in root.iterdir() if p.is_dir() and re.fullmatch(r"Box\d{3}", p.name, re.I))
    if args.box:
        try:
            nums = [int(x) for x in args.box.split("-")]
            if len(nums) not in (1,2) or nums[0] > nums[-1]:
                raise ValueError()
        except ValueError:
            parser.error("Invalid --box")
        boxes = [p for p in boxes if nums[0] <= int(p.name[-3:]) <= nums[-1]]
    if not boxes:
        parser.error("No matching boxes")
    if args.report.exists():
        parser.error("Report already exists; choose a new --report path")
    rows, plans = [], []
    for box in boxes:
        processed = any(box.rglob("*.json"))
        for folder in (box, box/"double", box/"triple"):
            if not folder.is_dir():
                continue
            photos = sorted((p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in EXTENSIONS), key=natural)
            entries = [(p, *capture(p)) for p in photos]
            entries.sort(key=lambda e: (e[1] is None, e[1] or datetime.max, natural(e[0])))
            blocked = []
            if processed:
                blocked.append("existing JSON in box")
            if any(dt is None for p,dt,s in entries):
                blocked.append("missing capture time in folder")
            group_size = {"double": 2, "triple": 3}.get(folder.name, 1)
            if len(entries) % group_size:
                blocked.append(f"photo count not divisible by {group_size}")
            warnings = {}
            if group_size > 1:
                for i in range(len(entries)-1):
                    if (i+1) % group_size == 0:
                        continue
                    a,b = entries[i:i+2]
                    if a[1] and b[1]:
                        gap = (b[1]-a[1]).total_seconds()
                        if gap == 0 or gap > args.pair_gap:
                            for e in (a,b):
                                warnings[e[0]] = f"ambiguous pair gap: {gap:g}s"
                            blocked.append("ambiguous multi-photo group")
                for a,b in zip(entries,entries[1:]):
                    if a[1] is not None and a[1] == b[1]:
                        blocked.append("tied multi-photo timestamps")
            targets = []
            for i,(p,dt,source) in enumerate(entries,1):
                target = p.with_name(dt.strftime("%Y%m%d_%H%M%S")+f"_{i:04d}"+p.suffix.lower()) if dt else p
                targets.append(target)
                if target != p and target.exists():
                    blocked.append("target already exists")
            if len(set(targets)) != len(targets):
                blocked.append("target collision")
            for (p,dt,source),target in zip(entries,targets):
                status = "; ".join(dict.fromkeys(blocked + ([warnings[p]] if p in warnings else []))) or "OK"
                rows.append([str(p.relative_to(root)), dt.isoformat(sep=" ") if dt else "", source,
                             str(target.relative_to(root)), status])
                if not blocked and p != target:
                    plans.append((p,target))
    with args.report.open("x", encoding="utf-8", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(["original","capture_time","source","proposed","status"])
        writer.writerows(rows)
    print(f"{len(rows)} photos; {len(plans)} eligible renames; report: {args.report}")
    if args.apply:
        # Hard-link then unlink: never overwrite an existing destination.
        for old,new in plans:
            new.hardlink_to(old)
            old.unlink()
        print("Renaming complete.")
    else:
        print("Dry run: no photographs modified.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
