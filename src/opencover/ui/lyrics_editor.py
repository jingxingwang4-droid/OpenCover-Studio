"""Side-by-side, line-aware lyric editing for TXT and LRC documents."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QPainter,
    QSyntaxHighlighter,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QTextEdit,
    QWidget,
)

from opencover.lyrics.processing import (
    decode_lyrics_file,
    lyric_text_identity,
    parse_lyrics,
)

from .design import button, hbox, label, refresh_style, vbox
from .icons import ACCENT


class Timestamps(QSyntaxHighlighter):
    tags = re.compile(r"\[[^]\n]+\]")

    def highlightBlock(self, text):
        for match in self.tags.finditer(text):
            self.setFormat(match.start(), len(match[0]), QColor("#8393B3"))


class Gutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        edit = self.editor
        p = QPainter(self)
        f = p.font()
        f.setPixelSize(11)
        p.setFont(f)
        block = edit.firstVisibleBlock()
        while block.isValid():
            y = round(edit.blockBoundingGeometry(block).translated(edit.contentOffset()).top())
            if y >= self.height():
                break
            index = block.blockNumber()
            i = edit.numbers.get(index)
            if i:
                p.setPen(QColor(ACCENT if index in edit.changed else "#8996AE"))
                p.drawText(
                    0,
                    y,
                    self.width() - 4,
                    edit.fontMetrics().height(),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    str(i),
                )
            block = block.next()
        p.end()


class LyricText(QPlainTextEdit):
    def __init__(self, placeholder):
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setMinimumHeight(116)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.setTabChangesFocus(True)
        self.highlighter = Timestamps(self.document())
        self.numbers = {}
        self.changed = set()
        self.gutter = Gutter(self)
        self.setViewportMargins(29, 0, 0, 0)
        self.updateRequest.connect(lambda *_: self.gutter.update())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.gutter.setGeometry(
            self.viewport().x() - 29, self.viewport().y(), 29, self.viewport().height()
        )

    def canInsertFromMimeData(self, source):
        if source.hasUrls():
            return (
                len(source.urls()) == 1
                and source.urls()[0].isLocalFile()
                and Path(source.urls()[0].toLocalFile()).suffix.lower() in {".txt", ".lrc"}
            )
        return source.hasText()

    def insertFromMimeData(self, source):
        if source.hasUrls():
            if self.canInsertFromMimeData(source):
                self.read_file(Path(source.urls()[0].toLocalFile()))
        elif source.hasText():
            self.insertPlainText(source.text())

    def choose(self):
        name, _ = QFileDialog.getOpenFileName(self, "导入歌词", "", "歌词 (*.lrc *.txt)")
        if name:
            self.read_file(Path(name))

    def read_file(self, path: Path):
        try:
            incoming = decode_lyrics_file(path)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "歌词导入失败", str(exc))
            return
        self.replace_text(incoming)

    def replace_text(self, text):
        """One undo step, even for an entire file or a copy from the other editor."""
        c = self.textCursor()
        c.select(QTextCursor.SelectionType.Document)
        c.insertText(text)
        c.movePosition(QTextCursor.MoveOperation.Start)
        self.setTextCursor(c)
        self.verticalScrollBar().setValue(0)

    def numbered(self):
        numbers = {}
        values = []
        for index, line in enumerate(self.toPlainText().splitlines()):
            cues = parse_lyrics(line)
            if cues:
                numbers[index] = len(values) + 1
                values.extend((index, cue.text) for cue in cues)
        self.numbers = numbers
        return values

    def mark(self, rows: dict[int, list[tuple[int, int]]], target: bool):
        self.changed = set(rows)
        selections = []
        for index, spans in rows.items():
            block = self.document().findBlockByNumber(index)
            if not block.isValid():
                continue
            item = QTextEdit.ExtraSelection()
            item.cursor = QTextCursor(block)
            item.format.setBackground(QColor("#E9EFFF" if target else "#F2F4F8"))
            item.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selections.append(item)
            for a, b in spans:
                if a == b:
                    continue
                # QTextCursor positions use UTF-16 code units, including rare CJK characters.
                c = QTextCursor(block)
                c.setPosition(block.position() + len(block.text()[:a].encode("utf-16-le")) // 2)
                c.setPosition(
                    block.position() + len(block.text()[:b].encode("utf-16-le")) // 2,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                item = QTextEdit.ExtraSelection()
                item.cursor = c
                item.format.setBackground(QColor("#CEDBFF" if target else "#E0E6F2"))
                item.format.setForeground(QColor("#143BB4" if target else "#455673"))
                item.format.setFontWeight(700)
                selections.append(item)
        self.setExtraSelections(selections)
        self.gutter.update()


def difference(left: LyricText, right: LyricText):
    original = left.numbered()
    target = right.numbered()
    old, new = {}, {}
    count = 0
    if len(original) == len(target):
        for (i, a), (j, b) in zip(original, target, strict=True):
            if lyric_text_identity(a) == lyric_text_identity(b):
                continue
            count += 1
            old[i] = []
            new[j] = []
            if max(len(a), len(b)) > 512:
                continue
            start_a = left.document().findBlockByNumber(i).text().rfind(a)
            start_b = right.document().findBlockByNumber(j).text().rfind(b)
            if min(start_a, start_b) < 0:
                continue
            for op, x, y, u, v in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
                if op != "equal":
                    old[i].append((start_a + x, start_a + y))
                    new[j].append((start_b + u, start_b + v))
    left.mark(old, False)
    right.mark(new, True)
    return len(original), len(target), count


class EditorPair(QWidget):
    def __init__(self, recognize):
        super().__init__()
        layout = vbox(8)
        self.setLayout(layout)
        self.original = LyricText("填写原歌词，或拖入 TXT / LRC 文件")
        self.new = LyricText("填写完整的新歌词，也可以复制原词再修改")
        self.original.setAccessibleName("原歌词")
        self.new.setAccessibleName("新歌词")
        self.summary = label("两边歌词逐行对应", "Muted")
        self.copy = button("复制原词", "copy", "Quiet", self.copy_original)
        self.copy.setToolTip("复制左侧全文到右侧，可按 Ctrl+Z 撤销")
        self.left_count = label("0 行", "MutedSmall")
        self.right_count = label("0 行", "MutedSmall")
        row = hbox(14)
        for title, edit, counter in (
            ("原歌词", self.original, self.left_count),
            ("新歌词", self.new, self.right_count),
        ):
            group = vbox(5)
            top = hbox(7)
            top.addWidget(label(title, "CardTitle"))
            top.addWidget(counter)
            top.addStretch()
            top.addWidget(button("导入", "folder", "Link", edit.choose))
            if edit is self.new:
                top.addWidget(self.copy)
            else:
                recognize.setObjectName("Quiet")
                top.addWidget(recognize)
            group.addLayout(top)
            group.addWidget(edit, 1)
            row.addLayout(group, 1)
        layout.addLayout(row, 1)
        bottom = hbox()
        bottom.addWidget(self.summary, 1)
        self.jump = button("下一处修改", "down", "Link", self.next_change)
        self.jump.setVisible(False)
        bottom.addWidget(self.jump)
        layout.addLayout(bottom)
        self.timer = QTimer(self)
        self.timer.setInterval(110)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.update_comparison)
        self.original.textChanged.connect(self.timer.start)
        self.new.textChanged.connect(self.timer.start)
        self._syncing = False
        for a, b in ((self.original, self.new), (self.new, self.original)):
            a.verticalScrollBar().valueChanged.connect(lambda value, other=b: self.sync(value, other))
        self.update_comparison()

    def sync(self, value, edit):
        if not self._syncing and self.original.blockCount() == self.new.blockCount():
            self._syncing = True
            edit.verticalScrollBar().setValue(value)
            self._syncing = False

    def copy_original(self):
        self.new.replace_text(self.original.toPlainText())
        self.new.setFocus()
        self.update_comparison()

    def update_comparison(self):
        a, b, n = difference(self.original, self.new)
        self.left_count.setText(f"{a} 行")
        self.right_count.setText(f"{b} 行")
        self.copy.setEnabled(a > 0)
        self.jump.setVisible(bool(n))
        if not a or not b:
            msg = "新旧歌词逐行对应，没改的句子也要保留。"
        elif a != b:
            msg = f"原词 {a} 行，新词 {b} 行。请检查相差的 {abs(a - b)} 行。"
        elif n:
            msg = f"共 {a} 行，已修改 {n} 行"
        else:
            msg = f"共 {a} 行，歌词内容一致"
        self.summary.setObjectName("Warning" if a * b and a != b else "Accent" if n else "Muted")
        self.summary.setText(msg)
        refresh_style(self.summary)

    def next_change(self):
        if self.timer.isActive():
            self.timer.stop()
            self.update_comparison()
        changes = sorted(self.new.changed)
        if not changes:
            return
        current = self.new.textCursor().blockNumber()
        index = next((n for n in changes if n > current), changes[0])
        # LRC metadata and blank lines are not lyrics. The same numbered
        # lyric may be on different physical rows in the two editors.
        number = self.new.numbers[index]
        for editor in (self.original, self.new):
            block = next((key for key, n in editor.numbers.items() if n == number), None)
            if block is None:
                continue
            cursor = QTextCursor(editor.document().findBlockByNumber(block))
            editor.setTextCursor(cursor)
            editor.centerCursor()
        self.new.setFocus()
