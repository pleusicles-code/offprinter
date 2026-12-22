#!/usr/bin/env python3
"""Convert PNG photographs in a box to JPEG and update JSON image references."""
import argparse
import json
import os
import tempfile
from pathlib import Path
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("box", type=int)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.box <= 999:
        parser.error("Box number must be 1–999")
    box = ROOT / f"Box{args.box:03d}"
    if not box.is_dir() or box.is_symlink():
        parser.error(f"Invalid box: {box}")
    photos = []
    for folder in (box, box/"double", box/"triple"):
        if not folder.exists():
            continue
        if folder.is_symlink() or not folder.is_dir():
            parser.error(f"Invalid folder: {folder}")
        for p in sorted(folder.iterdir()):
            if p.suffix.lower() == ".png":
                if not p.is_file() or p.is_symlink():
                    parser.error(f"Invalid PNG: {p}")
                photos.append(p)
    mapping = {p.relative_to(box).as_posix(): p.with_suffix(".jpg").relative_to(box).as_posix() for p in photos}
    targets = set()
    for p in photos:
        dest = p.with_suffix(".jpg")
        key = str(dest).casefold()
        if key in targets or any(q.name.casefold() == dest.name.casefold() for q in p.parent.iterdir()):
            parser.error(f"JPEG destination collision: {dest}")
        targets.add(key)
    updates = []
    for p in sorted(box.rglob("*")):
        if not p.name.lower().endswith((".json", ".json.bak")):
            continue
        if p.is_symlink() or not p.is_file() or p.stat().st_nlink != 1:
            parser.error(f"Not an independent JSON file: {p}")
        raw = p.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict):
            parser.error(f"Expected JSON object: {p}")
        images = data.get("images")
        if images is None:
            continue
        if not isinstance(images, list) or not all(isinstance(x, str) for x in images):
            parser.error(f"Invalid images field: {p}")
        new = [mapping.get(x, x) for x in images]
        if new != images:
            # Locate the top-level images array without reserializing other fields.
            text = raw.decode("utf-8")
            decoder = json.JSONDecoder()
            def skip(i):
                while i < len(text) and text[i] in " \t\r\n":
                    i += 1
                return i
            i = skip(skip(0)+1)
            spans = []
            while text[i] != "}":
                key, end = decoder.raw_decode(text, i)
                start = skip(skip(end)+1)
                value, end = decoder.raw_decode(text, start)
                if key == "images":
                    spans.append((start,end,value))
                i = skip(end)
                if text[i] == "}":
                    break
                i = skip(i+1)
            if len(spans) != 1:
                parser.error(f"Ambiguous images field: {p}")
            start,end,_ = spans[0]
            # Replace only individual changed JSON string tokens.
            i = skip(start+1)
            edits = []
            for old, replacement in zip(images,new):
                value, stop = decoder.raw_decode(text,i)
                if value != old:
                    parser.error(f"Unexpected image reference: {p}")
                if old != replacement:
                    edits.append((i,stop,json.dumps(replacement,ensure_ascii=False)))
                i = skip(stop)
                if text[i] == ",":
                    i = skip(i+1)
            for a,b,v in reversed(edits):
                text = text[:a]+v+text[b:]
            updates.append((p,raw,text.encode("utf-8")))
    print(f"{box.name}: {len(photos)} PNGs, {len(updates)} JSON files to update",flush=True)
    if args.dry_run or not photos:
        for old,new in mapping.items():
            print(f"  {old} -> {new}")
        return
    # Stage all JPEGs before touching originals or JSON.
    with tempfile.TemporaryDirectory(prefix=".png-migration-",dir=box) as tmp:
        tmp = Path(tmp)
        staged = []
        for i,p in enumerate(photos,1):
            dest = tmp/f"{i}.jpg"
            with Image.open(p) as original:
                im = ImageOps.exif_transpose(original)
                if "A" in im.getbands() or "transparency" in im.info:
                    rgba = im.convert("RGBA")
                    rgb = Image.new("RGB",rgba.size,"white")
                    rgb.paste(rgba,mask=rgba.getchannel("A"))
                else:
                    rgb = im.convert("RGB")
                options = {"quality":95,"subsampling":0}
                if im.info.get("icc_profile"):
                    options["icc_profile"] = im.info["icc_profile"]
                exif = im.getexif()
                if exif:
                    options["exif"] = exif.tobytes()
                if im.info.get("dpi"):
                    options["dpi"] = im.info["dpi"]
                rgb.save(dest,**options)
            staged.append((p,dest,p.with_suffix(".jpg")))
            print(f"  Converted {i}/{len(photos)}: {p.relative_to(box)} ({p.stat().st_size/1048576:.2f} -> {dest.stat().st_size/1048576:.2f} MiB)",flush=True)
        created, changed, moved = [], [], []
        try:
            for p,stage,dest in staged:
                os.link(stage,dest)
                created.append(dest)
            for p,raw,new in updates:
                changed.append((p,raw))
                p.write_bytes(new)
                print(f"  Updated {p.relative_to(box)}",flush=True)
            for i,(p,stage,dest) in enumerate(staged,1):
                backup = tmp/f"{i}.png"
                p.rename(backup)
                moved.append((p,backup))
        except BaseException:
            for p,backup in reversed(moved):
                backup.rename(p)
            for p,raw in reversed(changed):
                p.write_bytes(raw)
            for p in reversed(created):
                p.unlink()
            raise
    print(f"Complete: {len(photos)} PNGs replaced, {len(updates)} JSON files updated.",flush=True)

if __name__ == "__main__":
    main()
