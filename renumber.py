#!/usr/bin/env python3
"""Renumber a box and its JSON box fields, preserving all other JSON bytes."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def number(value):
    try:
        n = int(value)
        if 1 <= n <= 999:
            return n
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("box number must be 1–999")

def replacement(raw, old, new, path):
    # Parse first, then locate the top-level value by walking JSON tokens.
    text = raw.decode("utf-8")
    decoder = json.JSONDecoder()
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: expected a JSON object")
    if "box" not in data:
        return raw
    if data["box"] != old:
        raise ValueError(f"{path}: unexpected box field {data['box']!r}")
    def skip(i):
        while i < len(text) and text[i] in " \t\r\n":
            i += 1
        return i
    i = skip(skip(0)+1)
    spans = []
    while text[i] != "}":
        key, end = decoder.raw_decode(text, i)
        colon = skip(end)
        start = skip(colon+1)
        value, end = decoder.raw_decode(text, start)
        if key == "box":
            spans.append((start,end,value))
        i = skip(end)
        if text[i] == "}":
            break
        i = skip(i+1)
    if len(spans) != 1 or spans[0][2] != old:
        raise ValueError(f"{path}: ambiguous box field")
    start,end,_ = spans[0]
    return (text[:start] + json.dumps(new) + text[end:]).encode("utf-8")

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=number)
    parser.add_argument("new", type=number)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    old, new = f"Box{args.old:03d}", f"Box{args.new:03d}"
    source, target = ROOT/old, ROOT/new
    # Check target first, including case variants and dangling symlinks.
    if any(p.name.casefold() == new.casefold() for p in ROOT.iterdir()):
        parser.error(f"Target already exists: {new}")
    if not source.is_dir() or source.is_symlink():
        parser.error(f"Source is not a regular directory: {source}")
    changes = []
    count = 0
    try:
        for path in sorted(source.rglob("*")):
            if path.suffix.lower() != ".json":
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"Not a regular JSON file: {path}")
            if path.stat().st_nlink != 1:
                raise ValueError(f"Hard-linked JSON file: {path}")
            raw = path.read_bytes()
            updated = replacement(raw, old, new, path)
            count += 1
            if raw != updated:
                changes.append((path.relative_to(source), raw, updated))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(f"{old} -> {new}: {count} JSON files checked, {len(changes)} to update")
    if args.dry_run:
        return 0
    # Reserve the destination atomically; Linux rename replaces an empty
    # directory, never a nonempty one. No other box can be overwritten.
    target.mkdir()
    try:
        source.rename(target)
    except BaseException:
        target.rmdir()
        raise
    attempted = []
    try:
        for relative, raw, updated in changes:
            path = target/relative
            attempted.append((path,raw))
            path.write_bytes(updated)
    except BaseException:
        for path,raw in reversed(attempted):
            path.write_bytes(raw)
        target.rename(source)
        raise
    print("Renumbering complete.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
