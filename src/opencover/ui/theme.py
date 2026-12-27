"""Use the same fonts and appearance in the desktop app and GUI validation."""

import os
from pathlib import Path

from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

from .styles import APP_QSS


def apply_theme(app: QApplication) -> None:
    # Only the offscreen plugin needs help discovering installed Windows fonts.
    if os.name == "nt" and app.platformName() == "offscreen":
        fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        for name in (
            "NotoSansSC-VF.ttf",
            "msyh.ttc",
            "msyhbd.ttc",
            "segoeui.ttf",
            "seguisb.ttf",
            "segoeuib.ttf",
        ):
            path = fonts / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
    app.setStyle("Fusion")
    font = app.font()
    font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    app.setFont(font)
    app.setStyleSheet(APP_QSS)
