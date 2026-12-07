"""화면 색. 영상을 볼 때 눈에 걸리는 것이 없도록 바탕은 검정, 글자와 막대는 낮은 대비의 회색으로 둔다."""
from __future__ import annotations

import ctypes

BLACK = "#000000"
PANEL = "#0d0d0d"       # 메뉴, 패널, 입력 칸
LINE = "#262626"        # 테두리, 구분선
HOVER = "#1c1c1c"
SELECT = "#2b2b2b"
TEXT = "#c4c4c4"
DIM = "#7c7c7c"
FAINT = "#4f4f4f"

STYLE = f"""
QMainWindow, QDialog {{ background: {BLACK}; color: {TEXT}; }}
QMainWindow::separator {{ background: {BLACK}; width: 3px; height: 3px; }}
QMainWindow::separator:hover {{ background: {SELECT}; }}
QMenuBar {{ background: {BLACK}; color: {DIM}; border: none; }}
QMenuBar::item {{ background: transparent; padding: 4px 9px; }}
QMenuBar::item:selected {{ background: {HOVER}; color: {TEXT}; }}
QMenu {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 26px 5px 22px; }}
QMenu::item:selected {{ background: {SELECT}; }}
QMenu::item:disabled {{ color: {FAINT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; padding: 3px 6px; }}
QDockWidget {{ background: {BLACK}; color: {DIM}; titlebar-close-icon: none; }}
QDockWidget::title {{ background: {BLACK}; padding: 5px 8px; }}
QDockWidget > QWidget {{ background: {BLACK}; }}
#controlBar {{ background: {BLACK}; }}
QLabel {{ color: {TEXT}; }}
#controlBar QLabel {{ color: {DIM}; }}
QLabel#dim {{ color: {DIM}; font-size: 9pt; }}
QLabel#thumb {{ background: {PANEL}; color: {FAINT}; border: 1px solid {LINE}; border-radius: 4px; }}
#seekPreview {{ background: {PANEL}; border: 1px solid {LINE}; }}
#seekPreview QLabel {{ color: {TEXT}; }}
#seekPreview QLabel#previewPicture {{ background: {BLACK}; }}
QToolButton {{ color: {DIM}; padding: 4px 7px; border: none; border-radius: 4px; background: transparent; }}
QToolButton:hover {{ background: {HOVER}; color: {TEXT}; }}
QToolButton:checked {{ background: {SELECT}; color: #ffffff; }}
QToolButton[accent="true"] {{ color: #ffffff; }}
QToolButton::menu-indicator {{ image: none; }}
QPushButton {{ background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 4px; padding: 4px 9px; }}
QPushButton:hover {{ background: {HOVER}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {FAINT}; }}
QTextBrowser, QPlainTextEdit, QComboBox, QListWidget {{
    background: {PANEL}; color: {TEXT}; border: 1px solid {LINE}; border-radius: 4px; selection-background-color: #3a3a3a;
}}
QComboBox {{ padding: 3px 6px; }}
QComboBox QAbstractItemView {{ background: {PANEL}; color: {TEXT}; selection-background-color: {SELECT}; }}
QListWidget::item {{ padding: 5px 4px; }}
QListWidget::item:selected {{ background: {SELECT}; color: {TEXT}; }}
QSlider::groove:horizontal {{ height: 3px; background: {LINE}; border-radius: 1px; }}
QSlider::sub-page:horizontal {{ background: #8a8a8a; border-radius: 1px; }}
QSlider::handle:horizontal {{ width: 10px; margin: -4px 0; border-radius: 5px; background: #b8b8b8; }}
QSlider::handle:horizontal:hover {{ background: #ffffff; }}
QSlider::handle:horizontal:disabled {{ background: {BLACK}; }}
QScrollBar:vertical {{ background: {BLACK}; width: 9px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {SELECT}; border-radius: 4px; min-height: 24px; }}
QScrollBar::handle:vertical:hover {{ background: #3d3d3d; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: {BLACK}; }}
QScrollBar:horizontal {{ background: {BLACK}; height: 9px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {SELECT}; border-radius: 4px; min-width: 24px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: {BLACK}; }}
"""


def apply_theme(app) -> None:
    from PySide6.QtGui import QColor, QPalette

    app.setStyle("Fusion")
    palette = app.palette()
    for role, color in ((QPalette.Window, BLACK), (QPalette.Base, PANEL), (QPalette.AlternateBase, BLACK),
                        (QPalette.Button, PANEL), (QPalette.WindowText, TEXT), (QPalette.Text, TEXT),
                        (QPalette.ButtonText, TEXT), (QPalette.ToolTipBase, PANEL), (QPalette.ToolTipText, TEXT),
                        (QPalette.Highlight, "#3a3a3a"), (QPalette.HighlightedText, "#ffffff"),
                        (QPalette.Link, "#6aa9ff"), (QPalette.LinkVisited, "#a58cf5"), (QPalette.PlaceholderText, FAINT)):
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(FAINT))
    app.setPalette(palette)
    app.setStyleSheet(STYLE)


def dark_title_bar(widget) -> None:
    """Windows 가 그리는 제목 표시줄을 어둡게 한다 (기본은 흰색). 창을 보이기 전에 부른다."""
    try:
        dwm = ctypes.windll.dwmapi
        hwnd = ctypes.c_void_p(int(widget.winId()))
        on = ctypes.c_int(1)
        # 20: Windows 10 20H1 이후와 Windows 11, 19: 그 전의 Windows 10
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), ctypes.sizeof(on)) != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(on), ctypes.sizeof(on))
        black = ctypes.c_uint(0x00000000)
        for attribute in (35, 34):      # Windows 11: 제목 표시줄과 테두리 색을 검정으로. 10 에서는 무시된다
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(black), ctypes.sizeof(black))
    except (AttributeError, OSError):
        pass
