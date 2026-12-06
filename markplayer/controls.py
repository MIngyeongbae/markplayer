"""아래쪽 조작 막대: 재생 버튼, 탐색 막대, 시간, 볼륨, 자막, 확장 기능의 버튼, 메뉴, 전체 화면.

막대의 바탕은 영상 위아래의 검은 띠와 같은 검정이다. 재생 중에 마우스를 가만히 두면 안의 버튼과
글자만 서서히 사라져서(set_dimmed) 검은 띠만 남고, 영상의 크기는 바뀌지 않는다.
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSlider, QStyle, QStyleOptionSlider, QToolButton, QWidget,
)

from .capture import format_time

# Windows 에 들어 있는 아이콘 글꼴(Segoe MDL2 Assets)의 글자
ICON_PLAY, ICON_PAUSE = "", ""
ICON_PREV, ICON_NEXT = "", ""
ICON_VOLUME, ICON_MUTE = "", ""
ICON_SUBTITLE, ICON_FULL, ICON_WINDOW = "", "", ""
ICON_MENU = ""


class ClickSlider(QSlider):
    """누른 자리로 바로 가는 막대. 끌면 moved 가 계속 나오고, 놓으면 released 가 나온다."""

    moved = Signal(float)      # 0~1
    released = Signal(float)

    def __init__(self, parent=None):
        super().__init__(Qt.Horizontal, parent)
        self.setRange(0, 10000)
        self.setFocusPolicy(Qt.NoFocus)
        self._dragging = False

    def is_dragging(self) -> bool:
        return self._dragging

    def set_fraction(self, fraction: float) -> None:
        if not self._dragging:
            self.setValue(round(min(1.0, max(0.0, fraction)) * self.maximum()))

    def _fraction_at(self, x: float) -> float:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        handle = self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self).width()
        span = max(1, self.width() - handle)
        return min(1.0, max(0.0, (x - handle / 2) / span))

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            fraction = self._fraction_at(event.position().x())
            self.setValue(round(fraction * self.maximum()))
            self.moved.emit(fraction)

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            fraction = self._fraction_at(event.position().x())
            self.setValue(round(fraction * self.maximum()))
            self.moved.emit(fraction)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.released.emit(self._fraction_at(event.position().x()))


class ControlBar(QWidget):
    playClicked = Signal()
    prevClicked = Signal()
    nextClicked = Signal()
    seekMoved = Signal(float)
    seekReleased = Signal(float)
    volumeMoved = Signal(float)     # 0~130
    muteClicked = Signal()
    subtitleClicked = Signal()
    menuClicked = Signal()
    fullscreenClicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("controlBar")
        self.setAttribute(Qt.WA_StyledBackground, True)     # 바탕색(검정)을 스타일시트대로 칠한다
        self._duration = 0.0
        self._dimmed = False
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.body = QWidget(self)           # 버튼과 글자는 모두 이 안에 있다. 숨길 때는 이것만 투명해진다
        outer.addWidget(self.body)
        self._opacity = QGraphicsOpacityEffect(self.body)
        self._opacity.setOpacity(1.0)
        self.body.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        self._fade.setEasingCurve(QEasingCurve.InOutQuad)
        layout = QHBoxLayout(self.body)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(6)
        self._layout = layout

        self.prev_button = self._icon(ICON_PREV, "이전 파일 (PgUp)", self.prevClicked)
        self.play_button = self._icon(ICON_PLAY, "재생/일시정지 (Space)", self.playClicked, size=15)
        self.next_button = self._icon(ICON_NEXT, "다음 파일 (PgDn)", self.nextClicked)
        self.time_label = QLabel("00:00")
        self.seek = ClickSlider()
        self.seek.setEnabled(False)
        self.seek.moved.connect(self.seekMoved)
        self.seek.released.connect(self.seekReleased)
        self.duration_label = QLabel("00:00")
        self.mute_button = self._icon(ICON_VOLUME, "음소거 (M)", self.muteClicked)
        self.volume = ClickSlider()
        self.volume.setFixedWidth(90)
        self.volume.setToolTip("볼륨 (↑/↓, 마우스 휠)")
        self.volume.moved.connect(lambda f: self.volumeMoved.emit(f * 130))
        self.volume.released.connect(lambda f: self.volumeMoved.emit(f * 130))
        self.subtitle_button = self._icon(ICON_SUBTITLE, "자막", self.subtitleClicked)
        self.menu_button = self._icon(ICON_MENU, "메뉴 (화면을 우클릭해도 나옵니다)", self.menuClicked)
        self.full_button = self._icon(ICON_FULL, "전체 화면 (Enter)", self.fullscreenClicked)

        for widget in (self.prev_button, self.play_button, self.next_button, self.time_label):
            layout.addWidget(widget)
        layout.addWidget(self.seek, 1)
        for widget in (self.duration_label, self.mute_button, self.volume, self.subtitle_button,
                       self.menu_button, self.full_button):
            layout.addWidget(widget)

    # ---- 확장 기능의 버튼 ------------------------------------------------------

    def add_extension_button(self, button: QToolButton) -> None:
        """확장 기능이 넣는 버튼. 자막 버튼과 메뉴 버튼 사이에 들어간다."""
        self._layout.insertWidget(self._layout.indexOf(self.menu_button), button)

    def remove_extension_button(self, button: QToolButton) -> None:
        self._layout.removeWidget(button)
        button.hide()
        button.deleteLater()

    # ---- 숨기기 ---------------------------------------------------------------

    def is_dragging(self) -> bool:
        return self.seek.is_dragging() or self.volume.is_dragging()

    def set_dimmed(self, dimmed: bool, animate: bool = True) -> None:
        """안의 버튼과 글자를 서서히 숨기거나 보인다. 막대의 자리와 검은 바탕은 그대로 남는다."""
        if dimmed == self._dimmed:
            return
        self._dimmed = dimmed
        self._fade.stop()
        target = 0.0 if dimmed else 1.0
        if not animate:
            self._opacity.setOpacity(target)
            return
        self._fade.setDuration(450 if dimmed else 120)      # 사라질 때는 천천히, 나타날 때는 바로
        self._fade.setStartValue(self._opacity.opacity())
        self._fade.setEndValue(target)
        self._fade.start()

    def is_dimmed(self) -> bool:
        return self._dimmed

    def _icon(self, glyph: str, tip: str, signal, size: int = 12) -> QToolButton:
        button = QToolButton()
        button.setFont(QFont("Segoe MDL2 Assets", size))
        button.setText(glyph)
        button.setToolTip(tip)
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(signal)
        return button

    def set_paused(self, paused: bool) -> None:
        self.play_button.setText(ICON_PLAY if paused else ICON_PAUSE)

    def set_duration(self, seconds: float) -> None:
        self._duration = seconds
        self.seek.setEnabled(seconds > 0)
        self.duration_label.setText(format_time(seconds, seconds >= 3600))

    def set_position(self, seconds: float) -> None:
        self.time_label.setText(format_time(seconds, self._duration >= 3600))
        if self._duration > 0:
            self.seek.set_fraction(seconds / self._duration)

    def set_volume(self, volume: float) -> None:
        self.volume.set_fraction(volume / 130)

    def set_muted(self, muted: bool) -> None:
        self.mute_button.setText(ICON_MUTE if muted else ICON_VOLUME)

    def set_fullscreen(self, full: bool) -> None:
        self.full_button.setText(ICON_WINDOW if full else ICON_FULL)
