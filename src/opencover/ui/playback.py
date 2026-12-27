"""Local playback with asynchronous waveform previews and time-preserving A/B switching."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from weakref import WeakSet

from PySide6.QtCore import QObject, QPointF, QRunnable, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QSlider, QWidget
from shiboken6 import isValid

from .design import badge, icon_button, label
from .icons import ACCENT, icon


def clock_text(ms: int) -> str:
    return f"{ms // 60000:02d}:{(ms // 1000) % 60:02d}"


@lru_cache(maxsize=28)
def read_peaks(path: str, stamp: int, count: int = 800) -> tuple[float, ...]:
    """Read in bounded blocks. Keep just the normalized envelope in memory."""
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as stream:
        if not len(stream):
            return ()
        size = max(1, (len(stream) + count - 1) // count)
        result = []
        for x in stream.blocks(
            blocksize=size * min(40, max(1, 131072 // size)), dtype="float32", always_2d=True
        ):
            absolute = np.max(np.abs(x), axis=1)
            result.extend(np.maximum.reduceat(absolute, np.arange(0, len(x), size)))
    peaks = np.nan_to_num(np.array(result))
    scale = float(np.percentile(peaks, 97))
    if scale < 1e-6:
        return ()
    return tuple(np.sqrt(np.minimum(peaks / scale, 1.0)).tolist())


class WaveResult(QObject):
    completed = Signal(int, object)


class WaveJob(QRunnable):
    def __init__(self, ticket, path, result):
        super().__init__()
        self.ticket = ticket
        self.path = path
        self.result = result

    def run(self):
        try:
            values = read_peaks(str(self.path), self.path.stat().st_mtime_ns)
        except (OSError, RuntimeError, ValueError):
            values = ()
        if isValid(self.result):
            self.result.completed.emit(self.ticket, values)


class WaveSlider(QSlider):
    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.peaks = ()
        self.ticket = 0
        self.ready = WaveResult()
        self.ready.completed.connect(self._update)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName("播放进度")
        self.setRange(0, 0)
        self.setMinimumWidth(55)
        self.setFixedHeight(34)
        self.setMouseTracking(True)

    def load(self, path):
        self.ticket += 1
        self.peaks = ()
        self.update()
        if path:
            QThreadPool.globalInstance().start(WaveJob(self.ticket, path, self.ready))

    def _update(self, ticket, peaks):
        if ticket == self.ticket:
            self.peaks = peaks
            self.update()

    def _seek(self, event):
        pos = round(event.position().x() * self.maximum() / max(self.width(), 1))
        pos = max(0, min(self.maximum(), pos))
        self.setValue(pos)
        self.sliderMoved.emit(pos)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.maximum():
            self.setSliderDown(True)
            self._seek(event)
            event.accept()

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._seek(event)
        elif self.maximum():
            self.setToolTip(
                clock_text(round(self.maximum() * event.position().x() / max(self.width(), 1)))
            )

    def mouseReleaseEvent(self, event):
        if self.isSliderDown():
            self._seek(event)
            self.setSliderDown(False)

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        progress = self.value() / max(self.maximum(), 1)
        used = QPen(QColor(ACCENT), 2.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        rest = QPen(QColor("#ABC0ED"), 2.25, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        if self.peaks:
            bars = max(1, w // 4)
            for i in range(bars):
                start = i * len(self.peaks) // bars
                end = max(start + 1, (i + 1) * len(self.peaks) // bars)
                amp = max(self.peaks[start:end], default=0)
                x = (i + 0.5) * w / bars
                y = max(1, amp * (h / 2 - 3))
                p.setPen(used if x < w * progress else rest)
                p.drawLine(QPointF(x, h / 2 - y), QPointF(x, h / 2 + y))
        else:
            p.setPen(QPen(QColor("#D6DFF3"), 3))
            p.drawLine(0, h // 2, w, h // 2)
            p.setPen(used)
            p.drawLine(0, h // 2, round(progress * w), h // 2)
        if self.maximum():
            p.setPen(QPen(QColor(ACCENT), 1.5))
            x = max(2, min(w - 2, round(w * progress)))
            if self.peaks:
                p.drawLine(x, 1, x, h - 1)
            else:
                p.setBrush(QColor(ACCENT))
                p.drawEllipse(QPointF(x, h / 2), 4.0, 4.0)
        p.end()


class AudioPlayer(QFrame):
    """Only one player is audible. Changing tracks can retain position and play state."""

    _instances = WeakSet()
    failed = Signal(str)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.player = QMediaPlayer(self)
        self.output = QAudioOutput(self)
        self.output.setVolume(0.65)
        self.player.setAudioOutput(self.output)
        self.path = None
        self._stamp = None
        self._resume = None
        self.play = icon_button("play", "播放", self.toggle, role="Quiet", side=36)
        self.play.setEnabled(False)
        self.position = WaveSlider()
        self.time = label("00:00 / 00:00", "Time")
        self.time.setMinimumWidth(86)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setObjectName("VolumeSlider")
        self.volume.setAccessibleName("播放音量")
        self.volume.setToolTip("播放音量")
        self.volume.setFixedWidth(74)
        self.volume.setRange(0, 100)
        self.volume.setValue(65)
        self.row = QHBoxLayout(self)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(11)
        self.row.addWidget(self.play)
        self.row.addWidget(self.position, 1)
        self.row.addWidget(self.time)
        self.row.addWidget(badge("volume", 17))
        self.row.addWidget(self.volume)
        self.player.durationChanged.connect(self._duration)
        self.player.positionChanged.connect(self._position)
        self.player.playbackStateChanged.connect(self._state)
        self.player.mediaStatusChanged.connect(self._loaded)
        self.player.errorOccurred.connect(self._error)
        self.position.sliderMoved.connect(self.player.setPosition)
        self.position.actionTriggered.connect(self._key_seek)
        self.volume.valueChanged.connect(lambda v: self.output.setVolume(v / 100))
        self._instances.add(self)

    def _error(self, reason, message):
        self.play.setEnabled(False)
        self._resume = None
        self.play.setToolTip(message or "音频打开失败")
        if self.path:
            self.failed.emit(message or "无法播放所选音频")

    def _duration(self, ms):
        self.position.setRange(0, max(0, ms))
        self._position(self.player.position())

    def _key_seek(self, _):
        self.player.setPosition(self.position.sliderPosition())

    def set_source(self, path: Path | None, *, preserve=False, autoplay=False):
        try:
            target = path.resolve() if path and path.is_file() else None
            info = target.stat() if target else None
        except OSError:
            target = info = None
        stamp = (info.st_size, info.st_mtime_ns, info.st_ino) if info else None
        if target == self.path and stamp == self._stamp and self.play.isEnabled():
            if autoplay:
                self.start()
            return
        pos = self.player.position() if preserve else 0
        go = autoplay or (preserve and self.playing())
        if preserve and self._resume:
            pos, go = self._resume
        self._resume = None
        self.player.stop()
        if target and target == self.path:
            self.player.setSource(QUrl())
        self.path = target
        self._stamp = stamp
        self.position.load(target)
        self._duration(0)
        self.play.setEnabled(target is not None)
        self.play.setToolTip("播放")
        if target and (pos or go):
            self._resume = pos, go
        self.player.setSource(QUrl.fromLocalFile(str(target)) if target else QUrl())

    def _loaded(self, status):
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.player.setPosition(0)
        if status not in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            return
        if self._resume is not None:
            pos, go = self._resume
            self._resume = None
            self.player.setPosition(min(pos, max(0, self.player.duration() - 1)))
            if go:
                self.start()

    def playing(self):
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def start(self):
        if not self.path:
            return
        for other in tuple(self._instances):
            if other is not self and isValid(other):
                other.pause()
        if self._resume:
            self._resume = self._resume[0], True
        self.player.play()

    def pause(self):
        if self._resume:
            self._resume = self._resume[0], False
        if self.playing():
            self.player.pause()

    def toggle(self):
        if self.playing():
            self.pause()
        else:
            self.start()

    def _state(self, _):
        name = "暂停" if self.playing() else "播放"
        self.play.setIcon(icon("pause" if self.playing() else "play", ACCENT, 17))
        self.play.setToolTip(name)
        self.play.setAccessibleName(name)

    def _position(self, ms):
        if not self.position.isSliderDown():
            self.position.setValue(ms)
        self.time.setText(f"{clock_text(ms)} / {clock_text(self.player.duration())}")
