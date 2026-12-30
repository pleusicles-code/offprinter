#!/usr/bin/env python3
"""Review missing OFFPRINTER authors, titles or publications locally. No API or XLSX access.

    python -m pip install PySide6-Essentials
    python review.py
    python review.py --missing-publication
    python review.py --root /data/Offprinter --box 1-3
    python review.py --model gpt-5.4-mini --count

The session order stays fixed for Back. Rescan to regroup partial corrections
and remove finished records. Save creates a .json.review.bak before the first
edit and replaces only the selected model's JSON. Original photos stay intact.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

try:
    from PySide6.QtCore import QIODevice, QLockFile, QSaveFile, Qt, Signal
    from PySide6.QtGui import QImageReader, QPainter, QPixmap, QShortcut
    from PySide6.QtWidgets import (
        QApplication, QComboBox, QFrame, QGraphicsScene, QGraphicsView,
        QHBoxLayout, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit,
        QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
    )
except ImportError as exc:
    sys.exit(f"{exc}\nInstall Qt with: {sys.executable} -m pip install PySide6-Essentials")

DEFAULT_MODEL = "gemini-3.8-flash"
LEGACY_MODEL = "gpt-5.4-mini"
GROUPS = ("Both missing", "Author missing", "Title missing", "Complete", "Publication missing")
COMPLETE = 3
PUBLICATION_MISSING = 4
FIELDS = {
    "author": "Author",
    "title": "Title",
    "publication": "Publication",
    "author_normalized": "Normalized author  ·  optional",
}
FOLDERS = ("", "double", "triple")


def missing(value):
    return not (value or "").strip()


def group(data, missing_publication=False):
    if missing_publication:
        return PUBLICATION_MISSING if missing(data.get("publication")) else COMPLETE
    return (2 if not missing(data.get("author")) else 0) + (
        1 if not missing(data.get("title")) else 0)


@dataclass
class Record:
    box: Path
    path: Path
    category: int

    def read(self):
        raw = self.path.read_bytes()
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        for key in FIELDS:
            if data.get(key) is not None and not isinstance(data[key], str):
                raise ValueError(f"Invalid {key} field")
        return raw, data


def natural(path):
    return [int(s) if s.isdigit() else s.casefold()
            for s in re.split(r"(\d+)", path.name)]


def scan(root, selection, model, missing_publication=False):
    """Match OFFPRINTER model suffixes. Use unsuffixed mini only as a fallback."""
    boxes = sorted((p for p in root.iterdir()
                    if p.is_dir() and re.fullmatch(r"Box\d{3}", p.name, re.I)),
                   key=natural)
    if selection:
        if not re.fullmatch(r"\d{1,3}(-\d{1,3})?", selection):
            raise ValueError("Use --box 3 or --box 1-5")
        bounds = list(map(int, selection.split("-")))
        if bounds[0] > bounds[-1]:
            raise ValueError("Reversed box range")
        boxes = [p for p in boxes if bounds[0] <= int(p.name[-3:]) <= bounds[-1]]
    if not boxes:
        raise ValueError(f"No matching BoxNNN folders under {root}")
    suffix = f".{model}.json"
    records, problems = [], []
    total = 0
    for box in boxes:
        for folder in FOLDERS:
            directory = box / folder
            if not directory.is_dir():
                continue
            for path in sorted(directory.glob("*.json"), key=natural):
                named = path.name.endswith(suffix)
                if not named and model != LEGACY_MODEL:
                    continue
                try:
                    record = Record(box, path, 0)
                    _, data = record.read()
                    if not named:
                        # An unsuffixed file has the same stem as the first photo.
                        images = data.get("images")
                        if not isinstance(images, list) or not images or not isinstance(images[0], str):
                            continue
                        if (Path(images[0]).stem != path.stem
                                or path.with_name(path.stem + suffix).exists()
                                or (data.get("processing") or {}).get("model") not in (None, model)):
                            continue
                    if path.is_symlink():
                        raise ValueError("Refusing to edit a symbolic link")
                    total += 1
                    record.category = group(data, missing_publication)
                    if record.category != COMPLETE:
                        records.append(record)
                except (OSError, ValueError, AttributeError) as exc:
                    problems.append(f"{path}: {exc}")
    records.sort(key=lambda item: item.category)  # stable within each group
    return records, total, problems


def write_record(path, original, data):
    """Keep the original once and refuse to overwrite another editor's changes."""
    payload = (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
               + "\n").encode("utf-8")
    lock = QLockFile(str(path) + ".review.lock")
    if not lock.tryLock(0):
        raise OSError("Could not lock this record. Check other editors and permissions.")
    try:
        if path.is_symlink() or path.read_bytes() != original:
            raise OSError("The JSON has changed on disk. Copy your edits and rescan.")
        backup = path.with_suffix(".json.review.bak")
        if not backup.exists():
            atomic_write(backup, original)
        atomic_write(path, payload)
    finally:
        lock.unlock()
    return payload


def atomic_write(path, payload):
    file = QSaveFile(str(path))
    if not file.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(file.errorString())
    if file.write(payload) != len(payload):
        file.cancelWriting()
        raise OSError(file.errorString())
    if not file.commit():
        raise OSError(file.errorString())


def button(label, slot, tip=""):
    widget = QPushButton(label)
    widget.clicked.connect(slot)
    widget.setToolTip(tip)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def label(text="", name=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(name)
    return widget


class Photo(QGraphicsView):
    expand = Signal()

    def __init__(self):
        super().__init__()
        self.setScene(QGraphicsScene(self))
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.zoom = 1.0
        self.setMinimumSize(80, 80)

    def load(self, box, name):
        self.scene().clear()
        self.resetTransform()
        self.zoom = 1.0
        try:
            path = (box / name).resolve()
            if not path.is_relative_to(box.resolve()):
                raise ValueError("Photo path outside box")
            reader = QImageReader(str(path))
            reader.setAutoTransform(True)
            image = reader.read()
            if image.isNull():
                raise ValueError(reader.errorString())
            self.scene().addPixmap(QPixmap.fromImage(image)).setTransformationMode(
                Qt.TransformationMode.SmoothTransformation)
        except (ValueError, OSError, RuntimeError) as exc:
            text = self.scene().addText(f"Photo unavailable\n{name}\n{exc}")
            text.setDefaultTextColor(Qt.GlobalColor.white)
            text.setTextWidth(280)
        self.scene().setSceneRect(self.scene().itemsBoundingRect())
        self.fit()

    def fit(self):
        self.zoom = 1.0
        self.fitInView(self.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.zoom == 1:
            self.fit()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        target = min(32.0, max(1.0, self.zoom * 1.25 ** max(-8, min(8, steps))))
        if target == 1:
            self.fit()
        else:
            self.scale(target / self.zoom, target / self.zoom)
            self.zoom = target
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.expand.emit()
        event.accept()

    def rotate_view(self):
        self.rotate(90)
        self.fit()


class Gallery(QWidget):
    def __init__(self):
        super().__init__()
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(10)
        self.panels = []
        self.solo = None

    def show_images(self, box, names):
        self.solo = None
        self.panels.clear()
        while self.row.count():
            old = self.row.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if not isinstance(names, list) or not names:
            self.row.addWidget(label("No photographs listed in this JSON."))
            return
        for index, name in enumerate(names):
            name = name if isinstance(name, str) else ""
            panel = QWidget()
            layout = QVBoxLayout(panel)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)
            tools = QHBoxLayout()
            view = Photo()
            view.load(box, name)
            view.expand.connect(lambda i=index: self.toggle(i))
            caption = label(f"{index+1}   {Path(name).name}", "caption")
            caption.setMinimumWidth(15)
            caption.setToolTip(name)
            caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            tools.addWidget(caption, 1)
            tools.addWidget(button("Fit", view.fit))
            tools.addWidget(button("↻", view.rotate_view, "Rotate view only"))
            expand = button("Solo", lambda checked=False, i=index: self.toggle(i))
            expand.setVisible(len(names) > 1)
            tools.addWidget(expand)
            layout.addLayout(tools)
            layout.addWidget(view, 1)
            self.row.addWidget(panel, 1)
            self.panels.append((panel, view, expand))

    def toggle(self, index):
        self.solo = None if self.solo == index else index
        for i, (panel, view, expand) in enumerate(self.panels):
            panel.setVisible(self.solo in (None, i))
            expand.setText("Solo" if self.solo is None else "All")
            view.fit()


def context(data):
    parts = []
    for key in ("year", "offprint_year", "reviewed_work", "contributors",
                "volume", "issue", "pages", "publication_place", "publisher", "doi",
                "review_reason", "handwriting_text"):
        value = data.get(key)
        if isinstance(value, dict):
            value = " · ".join(str(v) for v in value.values() if v)
        if value:
            parts.append(f"{key.replace('_', ' ').capitalize()}\n{value}")
    return "\n\n".join(parts) or "No additional metadata."


STYLE = """
QMainWindow, QWidget#base { background: #e9eef2; color: #172f40; }
QWidget#bar, QWidget#canvas { background: #182e3c; }
QComboBox QAbstractItemView { background: white; color: #173442; selection-background-color: #086c62; selection-color: white; }
QWidget#bar QLabel, QWidget#canvas QLabel { color: #d3e2e8; }
QWidget#bar QLabel#brand { font-weight: 750; color: #74deca; letter-spacing: 2px; }
QLabel#heading { font-size: 19px; font-weight: 650; color: #173442; }
QLabel#field { font-weight: 600; color: #243f4e; }
QLabel#missing { font-weight: 650; color: #954a09; }
QLabel#meta { color: #466171; }
QPushButton, QComboBox { background: #fff; color: #173442; border: 1px solid #b1c2cb;
    border-radius: 5px; padding: 7px 12px; }
QPushButton:hover { background: #d8ebef; }
QPushButton:disabled { background: #e1e7eb; color: #87949c; }
QPushButton#primary { background: #086c62; color: white; font-weight: 650; border-color: #086c62; }
QPushButton#primary:hover { background: #07564f; }
QWidget#canvas QPushButton { padding: 4px 8px; background: #304d5e; color: white; border: none; }
QWidget#canvas QPushButton:hover { background: #467084; }
QGraphicsView { background: #101f29; border: none; }
QLineEdit, QPlainTextEdit { background: white; color: #122e3d; border: 1px solid #afc1cb;
    padding: 6px; border-radius: 5px; selection-background-color: #147469; selection-color: white; }
QLineEdit:focus, QPlainTextEdit:focus { border: 1px solid #098479; }
QPlainTextEdit#context { background: #e9eef2; border: none; padding: 0; color: #344f5f; }
QSplitter::handle { background: #c4d2da; }
"""


class Reviewer(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.missing_publication = getattr(args, "missing_publication", False)
        self.records = []
        self.current = None
        self.original = None
        self.total = 0
        self.index = -1
        self.counts = Counter()
        self.setWindowTitle("OFFPRINTER  ·  Bibliographic review")
        self.resize(1440, 860)
        base = QWidget()
        base.setObjectName("base")
        self.setCentralWidget(base)
        layout = QVBoxLayout(base)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QWidget()
        bar.setObjectName("bar")
        header = QHBoxLayout(bar)
        header.setContentsMargins(16, 10, 16, 10)
        header.setSpacing(10)
        header.addWidget(label("OFFPRINTER", "brand"))
        self.progress = label()
        self.queue = QComboBox()
        self.queue.addItems(["Missing author or title", "Missing publication"])
        self.queue.setCurrentIndex(int(self.missing_publication))
        self.queue.setToolTip("Choose which records to review")
        self.queue.activated.connect(self.switch_queue)
        header.addWidget(self.queue)
        header.addWidget(self.progress)
        header.addStretch()
        self.jump = QComboBox()
        self.jump.setMinimumWidth(210)
        self.jump.activated.connect(self.jump_to)
        header.addWidget(self.jump)
        header.addWidget(button("Rescan", self.rescan, "Reload the queue from JSON"))
        layout.addWidget(bar)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        split = QSplitter()
        self.stack.addWidget(split)
        canvas = QWidget()
        canvas.setObjectName("canvas")
        left = QVBoxLayout(canvas)
        self.gallery = Gallery()
        left.addWidget(self.gallery, 1)
        hint = label("Wheel to zoom   ·   Drag to pan   ·   Double-click for one photo or all")
        hint.setWordWrap(True)
        left.addWidget(hint)
        split.addWidget(canvas)
        form = QWidget()
        form.setMinimumWidth(325)
        right = QVBoxLayout(form)
        right.setContentsMargins(16, 14, 16, 12)
        right.setSpacing(7)
        self.heading = label("", "heading")
        right.addWidget(self.heading)
        self.filename = label("", "meta")
        self.filename.setMinimumWidth(1)
        self.filename.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        right.addWidget(self.filename)
        self.fields, self.labels = {}, {}
        for key in FIELDS:
            caption = label()
            self.labels[key] = caption
            right.addWidget(caption)
            if key in ("title", "publication"):
                field = QPlainTextEdit()
                field.setTabChangesFocus(True)
                if key == "publication":
                    field.setFixedHeight(3 * field.fontMetrics().lineSpacing() + 24)
                else:
                    field.setMinimumHeight(78)
                    field.setMaximumHeight(155)
            else:
                field = QLineEdit()
            self.fields[key] = field
            right.addWidget(field)
        right.addSpacing(3)
        right.addWidget(label("Catalogue details", "field"))
        self.details = QPlainTextEdit()
        self.details.setObjectName("context")
        self.details.setReadOnly(True)
        self.details.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.details.setMinimumHeight(60)
        right.addWidget(self.details, 2)
        split.addWidget(form)
        split.setSizes([1000, 440])
        split.setChildrenCollapsible(False)
        self.message = label("", "heading")
        self.message.setWordWrap(True)
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.message)

        footer = QHBoxLayout()
        footer.setContentsMargins(14, 10, 14, 10)
        footer.setSpacing(10)
        self.back = button("← Back", lambda: self.go(self.index-1), "Alt+Left")
        self.status = label("", "meta")
        self.status.setMinimumWidth(1)
        self.skip = button("Skip", lambda: self.go(self.index+1), "Alt+Right")
        self.save_btn = button("Save", self.save, "Ctrl+S")
        self.next_btn = button("Save && next   ·   Ctrl+Enter", self.save_next, "Ctrl+Enter")
        self.next_btn.setObjectName("primary")
        footer.addWidget(self.back)
        footer.addWidget(self.status, 1)
        for widget in (self.skip, self.save_btn, self.next_btn):
            footer.addWidget(widget)
        layout.addLayout(footer)
        for key, action in (("Ctrl+Return", self.save_next), ("Ctrl+Enter", self.save_next),
                            ("Ctrl+S", self.save), ("Alt+Left", self.back.click),
                            ("Alt+Right", self.skip.click)):
            QShortcut(key, self, activated=action)
        self.setStyleSheet(STYLE)
        self.rescan()

    def switch_queue(self, index):
        requested = bool(index)
        if requested != self.missing_publication:
            self.rescan(missing_publication=requested)
            # Keep the original selection if the user cancelled or the scan failed.
            self.queue.setCurrentIndex(int(self.missing_publication))

    def rescan(self, *, missing_publication=None):
        if not self.confirm_leave():
            return
        if missing_publication is None:
            missing_publication = self.missing_publication
        try:
            records, total, problems = scan(self.args.root, self.args.box, self.args.model,
                                            missing_publication)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Scan failed", str(exc))
            if not self.records:
                self.show_message(str(exc))
            return
        self.missing_publication = missing_publication
        self.records, self.total = records, total
        self.counts = Counter(r.category for r in records)
        self.jump.clear()
        for i, record in enumerate(records):
            self.jump.addItem(f"{i+1}   {record.box.name}  ·  {GROUPS[record.category]}")
            self.jump.setItemData(i, str(record.path), Qt.ItemDataRole.ToolTipRole)
        if problems:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Scan warnings")
            dialog.setText(f"Could not read {len(problems)} JSON file(s). See details.")
            dialog.setDetailedText("\n".join(problems))
            dialog.exec()
        self.load(0)

    def show_message(self, text):
        self.stack.setCurrentIndex(1)
        self.message.setText(text)
        self.save_btn.setEnabled(False)
        self.next_btn.setEnabled(False)
        self.skip.setEnabled(self.index < len(self.records) - 1)
        self.back.setEnabled(self.index > 0)

    def update_counts(self):
        summary = f"{len(self.records) - self.counts[COMPLETE]} remaining"
        if not self.missing_publication:
            summary = (f"Both {self.counts[0]}   Author {self.counts[1]}   "
                       f"Title {self.counts[2]}   ·   {summary}")
        self.progress.setText(summary)
        self.progress.setToolTip("Remaining records by missing field")

    def load(self, index):
        self.index = index
        self.current = None
        self.jump.setCurrentIndex(index if index < len(self.records) else -1)
        self.update_counts()
        self.status.setText(f"{self.total} records  ·  {self.args.model}")
        if index == len(self.records):
            remaining = len(self.records) - self.counts[COMPLETE]
            if not self.total:
                text = f"No {self.args.model} records found under {self.args.root}."
            elif remaining:
                text = f"End of queue\n\nRescan to revisit {remaining} incomplete records."
            elif self.missing_publication:
                text = "No missing publications in the records read."
            else:
                text = "No missing authors or titles in the records read."
            self.show_message(text)
            return
        record = self.records[index]
        try:
            self.original, self.data = record.read()
        except (ValueError, OSError) as exc:
            self.show_message(f"Unable to read {record.path}\n{exc}")
            return
        self.current = record
        self.stack.setCurrentIndex(0)
        self.filename.setText(str(record.path.relative_to(record.box)))
        self.filename.setToolTip(str(record.path))
        self.gallery.show_images(record.box, self.data.get("images"))
        for key, field in self.fields.items():
            value = self.data.get(key) or ""
            if isinstance(field, QPlainTextEdit):
                field.setPlainText(value)
            else:
                field.setText(value)
        self.refresh()
        self.back.setEnabled(index > 0)
        self.skip.setEnabled(True)
        self.save_btn.setEnabled(True)
        self.next_btn.setEnabled(True)
        focus = "author" if missing(self.data.get("author")) else "title"
        self.fields["publication" if self.missing_publication else focus].setFocus()

    def refresh(self):
        record = self.current
        self.counts[record.category] -= 1
        record.category = group(self.data, self.missing_publication)
        self.counts[record.category] += 1
        self.update_counts()
        self.jump.setItemText(self.index, f"{self.index+1}   {record.box.name}  ·  {GROUPS[record.category]}")
        self.heading.setText(f"{record.box.name}   /   {self.index+1} of {len(self.records)}")
        for key, title in FIELDS.items():
            tracked = key == "publication" if self.missing_publication else key in ("author", "title")
            absent = tracked and missing(self.data.get(key))
            caption = self.labels[key]
            caption.setText(title + ("   ·   missing" if absent else ""))
            caption.setObjectName("missing" if absent else "field")
            caption.style().unpolish(caption)
            caption.style().polish(caption)
        self.details.setPlainText(context(self.data))
        self.baseline = self.values()

    def values(self):
        return {key: (field.toPlainText() if isinstance(field, QPlainTextEdit) else field.text()).strip()
                for key, field in self.fields.items()}

    def save(self):
        if not self.current:
            return False
        changes = {key: value or None for key, value in self.values().items()
                   if value != self.baseline[key]}
        if not changes:
            self.status.setText("No changes to save")
            return True
        if any(value is None and self.baseline[key] for key, value in changes.items()):
            if QMessageBox.question(self, "Clear existing information?",
                                    "Save with a previously filled field now blank?",
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return False
        updated = {**self.data, **changes}
        try:
            self.original = write_record(self.current.path, self.original, updated)
        except (OSError, ValueError) as exc:
            QMessageBox.critical(self, "Could not save", f"{self.current.path}\n{exc}")
            return False
        self.data = updated
        self.refresh()
        self.status.setText(f"Saved   ·   {self.current.path.name}")
        return True

    def save_next(self):
        if self.save():
            self.load(self.index+1)

    def confirm_leave(self):
        if not self.current or self.values() == self.baseline:
            return True
        choice = QMessageBox.question(self, "Unsaved changes", "Save changes to this JSON?",
                                      QMessageBox.StandardButton.Save |
                                      QMessageBox.StandardButton.Discard |
                                      QMessageBox.StandardButton.Cancel,
                                      QMessageBox.StandardButton.Save)
        if choice == QMessageBox.StandardButton.Save:
            return self.save()
        return choice == QMessageBox.StandardButton.Discard

    def go(self, index):
        if 0 <= index <= len(self.records) and self.confirm_leave():
            self.load(index)

    def jump_to(self, index):
        self.jump.setCurrentIndex(self.index if self.current else -1)
        self.go(index)

    def closeEvent(self, event):
        if self.confirm_leave():
            event.accept()
        else:
            event.ignore()


def main():
    parser = argparse.ArgumentParser(description="Review OFFPRINTER JSON with missing authors, titles or publications.")
    parser.add_argument("--missing-publication", action="store_true",
                        help="Select blank publications regardless of author and title")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent,
                        help="Directory containing Box001 etc. (default: parent of repository)")
    parser.add_argument("-b", "--box", help="One box or inclusive range, e.g. 1-3")
    parser.add_argument("-m", "--model", default=DEFAULT_MODEL, help=f"Model suffix (default: {DEFAULT_MODEL})")
    parser.add_argument("--count", action="store_true", help="Print queue counts and exit without opening Qt")
    args = parser.parse_args()
    args.root = args.root.expanduser().resolve()
    if args.count:
        try:
            records, total, problems = scan(args.root, args.box, args.model, args.missing_publication)
        except (OSError, ValueError) as exc:
            parser.error(str(exc))
        for error in problems:
            print(error, file=sys.stderr)
        counts = Counter(r.category for r in records)
        print(f"{total} records, {len(records)} incomplete")
        for i in ([PUBLICATION_MISSING] if args.missing_publication else range(3)):
            print(f"{GROUPS[i]}: {counts[i]}")
        return int(bool(problems) or total == 0)
    app = QApplication(sys.argv[:1])
    window = Reviewer(args)
    window.showMaximized()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
