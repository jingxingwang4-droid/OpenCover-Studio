"""Light workspace, ink sidebar and one blue accent shared by every page."""

APP_QSS = """
QWidget {
    color: #212A40;
    font: 14px "Noto Sans SC", "Noto Sans CJK SC", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif;
    selection-background-color: #D9E3FF;
    selection-color: #18388F;
}
QMainWindow, QWidget#Root, QWidget#ContentPage, QStackedWidget, QScrollArea {
    background: #F4F6FA;
    border: none;
}
QDialog, QMessageBox { background: #FAFBFE; }
QLabel {background: transparent; border: none; }
QLabel#Title {font-size: 24px; font-weight: 700; color: #1B253A; letter-spacing: 1px;}
QLabel#PageTitle {font-size: 24px; font-weight: 700;}
QLabel#HeroTitle {font-size: 29px; font-weight: 700; color: #152543; letter-spacing: 1px;}
QLabel#PageSubtitle, QLabel#Muted {font-size: 13px; color: #52617C;}
QLabel#MutedSmall {font-size: 12px; color: #586981;}
QLabel#Field {font-size: 13px; color: #435576; font-weight: 500;}
QLabel#CardTitle {color: #18253E; font-weight: 600; font-size: 16px; letter-spacing: 1px;}
QLabel#Subhead {color: #202E49; font-weight: 500; font-size: 14px;}
QLabel#Time {color: #445578; font-family: "Segoe UI", "Noto Sans SC", "Microsoft YaHei UI"; font-size: 13px;}
QLabel#Accent {color: #3255CD; font-weight: 600; font-size: 13px;}
QLabel#Counter {max-height:20px;color: #3052BE; font-size: 12px; font-weight: 600; background:#EAF0FF; border-radius:5px; padding:3px 7px;}
QLabel#Number {color: #3155CB; font: bold 13px "Segoe UI"; background:#EAF0FF; border-radius:6px; min-width:24px; max-width:24px; min-height:24px; max-height:24px;}
QLabel#Warning {color:#A24C1C; font-size:13px;}
QLabel#Danger {color:#BB3C52; font-size:13px;}
QLabel#Ready {color:#187565; font-size:13px; font-weight:500;}
QLabel#Tiny {font-size:11px; color:#8590A4;}
QFrame#Panel {background: transparent; border: 1px solid transparent; border-radius: 16px;}
QFrame#Soft {background: #EDF2FC; border:none; border-radius:10px;}
QFrame#Inset {background: #F4F7FD; border: 1px solid #E5EBF6; border-radius: 9px;}
QFrame#Rule {border:none; background: #E7EBF3; max-height:1px; min-height:1px;}
QFrame#Sidebar {background:#162139; border:none;}
QFrame#Device {background:#202F4C; border: 1px solid #304160; border-radius:10px;}
QFrame#Sidebar QLabel { color: #DFE6F5; }
QFrame#Sidebar QLabel#Group {color: #ABBAD6; font-size: 12px;}
QFrame#Sidebar QLabel#Brand {font: 600 17px "Segoe UI"; color:#FAFBFF;}
QFrame#Sidebar QLabel#Studio {font: 600 10px "Segoe UI"; letter-spacing: 3px; color: #B1C5F3;}
QFrame#Sidebar QLabel#Hardware {font-size: 12px; font-weight:600; color: #F4F7FF;}
QFrame#Sidebar QLabel#Version {font: 11px "Segoe UI", "Noto Sans SC", "Microsoft YaHei UI"; color:#A6B7D3;}
QFrame#Sidebar QLabel#Mark {background:#4567E3; border-radius:10px;}
QFrame#Sidebar QFrame#Rule {background: #283956;}
QFrame#DropArea {background: #F6F8FE; border:1px dashed #AABADD; border-radius:11px;}
QFrame#DropArea:hover, QFrame#DropArea[drag="true"] {background:#EEF3FF; border-color:#4568E6;}
QFrame#DropArea[loaded="true"] {background:#F6F8FE; border:1px solid #DFE6F6;}
QLabel#ArtIcon {background:#E3EBFF; border-radius:10px;}
QPushButton {
    min-height: 20px; padding: 7px 13px; background: #FFFFFF;
    border: 1px solid #D6DDEA; color:#344462; border-radius:8px; font-weight: 500; font-size:13px;
}
QPushButton:hover {background:#F1F5FF; color:#2A4ABB; border-color: #90A6ED;}
QPushButton:pressed {background:#E6EDFF;}
QPushButton:focus {border-color:#6080E8;}
QPushButton#Primary {background: #3559DC; border-color: #3456CF; color: white; font-weight:600;}
QPushButton#Primary:hover {background:#2D4CCC; border-color:#2D4CCC; color:#FFFFFF;}
QPushButton#Primary:pressed {background:#233EA8;}
QPushButton#Primary[hero="true"], QPushButton[hero="true"] {font-size:14px; padding:10px 19px;}
QPushButton#Quiet {color:#365ACB; background:#EDF2FF; border-color:transparent; font-weight:600;}
QPushButton#Quiet:hover {color:#2648BC; background:#DFE8FF;}
QPushButton#Ghost, QPushButton#Link {background:transparent; border-color:transparent; padding:4px 7px;}
QPushButton#Link { color:#3659C9; }
QPushButton#Ghost:hover, QPushButton#Link:hover { background:#EFF3FE; color:#284BC7; }
QPushButton#Danger {color:#B0354E;}
QPushButton#Danger:hover {background:#FFF3F5; border-color:#E6A9B1;}
QPushButton#Segment {background:#F2F5FA; border-color:transparent; padding:5px 14px; color:#52637C;}
QPushButton#Segment:hover { color:#385ADD; background:#E9EFFF; }
QPushButton#Segment:checked { color:#284FC4; background:#E3ECFF; border-color:#B4C6FF; font-weight:600;}
QPushButton:disabled, QPushButton#Ghost:disabled, QPushButton#Quiet:disabled, QPushButton#Link:disabled {
    color:#949FB3; border-color:#E6EAF2; background: #F6F8FB;
}
QPushButton#Primary:disabled {background:#9AACDE; border-color:#9AACDE; color:white;}
QComboBox, QLineEdit, QSpinBox, QPlainTextEdit, QTextEdit {
    background:#FFFFFF; border:1px solid #D8DFEC; border-radius:8px;
    padding:7px 10px; min-height:20px; font-size:14px;
}
QTextEdit, QPlainTextEdit {padding:6px 8px; font-size:15px;}
QComboBox {padding:7px 18px 7px 9px;}
QComboBox:focus, QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus {border-color:#5274EA; background:#FCFDFF;}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover {border-color:#9BAFDF;}
QComboBox::drop-down {border:0; width:17px;}
QComboBox QAbstractItemView {background:#FFFFFF; border:1px solid #DDE4F1; outline:0; padding:4px; selection-background-color:#E9EFFF;}
QComboBox QAbstractItemView::item {min-height:28px; padding:2px 7px;}
QComboBox:disabled, QLineEdit:disabled, QSpinBox:disabled {background:#F4F6FA; color:#68758F;}
QCheckBox {spacing:8px; font-size:13px;}
QCheckBox#VoiceFilter {background:rgba(255,255,255,235); border-radius:8px; padding:7px 10px;}
QScrollArea#VoiceList, QWidget#VoiceRows {background:transparent; border:none;}
QSpinBox::up-button, QSpinBox::down-button {border:none; width:20px;}
QTableWidget, QTableView {background:transparent; alternate-background-color:#FAFBFE; border:0px; border-radius:6px; outline:0; gridline-color:transparent; font-size:13px; }
QTableView::item {padding:0px 5px; border:0; border-bottom:1px solid #EBEFF6;}
QTableView::item:hover {background:#F5F8FF;}
QTableView::item:selected {background:#EAF0FF; color:#1F3D96; border-color:#DDE6FF;}
QHeaderView {background:#F6F8FC; border:none;}
QHeaderView::section {height:34px; padding:0 6px; border:0px; background:#F6F8FC; color:#64718A; font-size:12px; font-weight:600;}
QTableCornerButton::section {background:#F6F8FC; border:none;}
QSlider::groove:horizontal {height:4px; background:#D8DFEF; border-radius:2px;}
QSlider::sub-page:horizontal {background:#4265E6; border-radius:2px;}
QSlider::handle:horizontal {width:12px; margin:-4px 0; background:#385ADD; border-radius:6px;}
QScrollBar:vertical {width:9px; background:transparent; margin:2px;}
QScrollBar:horizontal {height:9px; background:transparent; margin:2px;}
QScrollBar::handle {background:#C8D2E4; border-radius:3px; min-height:28px; min-width:26px;}
QScrollBar::handle:hover {background:#9DABC2;}
QScrollBar::add-line, QScrollBar::sub-line {background:none; border:none; width:0; height:0;}
QScrollBar::add-page, QScrollBar::sub-page {background:none;}
QProgressBar {background:#E4EBF7; border:none; height:8px; border-radius:4px; color:#385ADD; text-align:center;}
QProgressBar::chunk {background:#4466E2; border-radius:4px;}
QToolTip {background:#1D2B43; color:white; border:0; padding:6px; font-size:13px;}
QMenu {background:white; border:1px solid #D7DFEF; padding:5px;}
QMenu::item {padding:6px 20px 6px 14px; border-radius:5px;}
QMenu::item:selected {color:#284EC5; background:#E9EFFF;}
"""
