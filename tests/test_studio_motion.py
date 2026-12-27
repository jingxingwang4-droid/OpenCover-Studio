"""Window navigation stays usable while snapshots, artwork and controls animate."""

from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QStackedWidget

from opencover.ui.design import Avatar, Page, button, panel
from opencover.ui.motion import PageTransition
from opencover.ui.sidebar import PAGES, SCENES, Sidebar


def test_portrait_changes_but_brand_is_fixed(qtbot, monkeypatch, tmp_path: Path):
    monkeypatch.setenv("OPENCOVER_ANIMATIONS", "1")
    assert set(SCENES) == {name for name, _ in PAGES}
    for i, name in enumerate(["品牌图标", "背景1", "背景2", "背景3", "祥子音色图标"]):
        image = QImage(90, 120, QImage.Format.Format_RGB32)
        image.fill(QColor.fromHsv(40 * i, 216, 188))
        assert image.save(str(tmp_path / f"{name}.jpg"))
    sidebar = Sidebar(False, tmp_path)
    qtbot.addWidget(sidebar)
    sidebar.resize(196, 788)
    sidebar.show()
    mark = sidebar.findChild(Avatar)
    assert mark and mark.image.toImage().pixelColor(36, 49).red() > 170
    brand = mark.image.cacheKey()
    scenes = set()
    for key, _ in PAGES:
        sidebar.show_scene(key, tmp_path)
        scenes.add(sidebar.portrait.cacheKey())
        assert mark.image.cacheKey() == brand
        sidebar._slide.setCurrentTime(105)
        assert not sidebar.grab().isNull()
    assert len(scenes) == 4
    sidebar._slide.setCurrentTime(sidebar._slide.duration())
    assert sidebar._selection_rect() == QRectF(sidebar.buttons["设置"].geometry())


def test_stack_switch_and_interrupt(qtbot, monkeypatch):
    monkeypatch.setenv("OPENCOVER_ANIMATIONS", "1")
    stack = QStackedWidget()
    qtbot.addWidget(stack)
    stack.resize(900, 650)
    pages = [Page("工作台"), Page("音色管理")]
    for page in pages:
        for _ in range(4):
            card, layout = panel()
            action = button("试听", "play", "Primary")
            layout.addWidget(action)
            page.column.addWidget(card)
        stack.addWidget(page)
    transition = PageTransition(stack)
    stack.show()
    transition.switch(pages[1])
    assert len(transition.cards) == 4
    assert stack.currentWidget() is pages[1]
    assert transition.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    transition.timeline.setCurrentTime(122)
    assert not stack.grab().isNull()
    transition.switch(pages[0])
    assert stack.currentWidget() is pages[0]
    stack.resize(940, 670)
    assert not transition.isVisible() and transition.before is None
    monkeypatch.setenv("OPENCOVER_ANIMATIONS", "0")
    transition.switch(pages[1])
    assert stack.currentWidget() is pages[1] and not transition.isVisible()
    with qtbot.waitSignal(action.clicked, timeout=300):
        qtbot.mouseClick(action, Qt.MouseButton.LeftButton)
