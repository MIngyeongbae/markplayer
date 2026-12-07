"""아래쪽 조작 막대: 재생 버튼, 탐색 막대, 시간, 볼륨, 배속, 자막, 확장 기능의 버튼, 메뉴, 전체 화면.

막대의 바탕은 영상 위아래의 검은 띠와 같은 검정이다. 재생 중에 마우스를 가만히 두면 안의 버튼과
글자만 서서히 사라져서(set_dimmed) 검은 띠만 남고, 영상의 크기는 바뀌지 않는다.
탐색 막대에 마우스를 올리면 그 자리의 시간과 화면이 막대 위에 작게 뜬다 (SeekPreview).
"""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPropertyAnimation, QSize, Qt, Signal
from PySide6.QtGui import QFont, QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QSlider, QStyle, QStyleOptionSlider, QToolButton,
    QVBoxLayout, QWidget,
)

from .capture import format_time

PREVIEW_MAX = QSize(256, 160)       # 미리보기 그림이 들어갈 칸. 영상의 화면 비율대로 이 안에 맞춘다
PREVIEW_GAP = 6                     # 조작 막대와 미리보기 사이


def speed_text(speed: float) -> str:
    """1.0 → "1", 1.25 → "1.25", 0.5 → "0.5"."""
    return f"{round(float(speed), 2):g}"

# Windows 에 들어 있는 아이콘 글꼴(Segoe MDL2 Assets)의 글자
ICON_PLAY, ICON_PAUSE = "", ""
ICON_PREV, ICON_NEXT = "", ""
ICON_VOLUME, ICON_MUTE = "", ""
ICON_SUBTITLE, ICON_FULL, ICON_WINDOW = "", "", ""
ICON_MENU = ""


class ClickSlider(QSlider):
    """누른 자리로 바로 가는 막대. 끌면 moved 가 계속 나오고, 놓으면 released 가 나온다.

    setMouseTracking(True) 를 해 두면 누르지 않고 올려만 두어도 hovered 가 나온다.
    """

    moved = Signal(float)      # 0~1
    released = Signal(float)
    hovered = Signal(float)    # 마우스가 가리키는 자리 0~1
    hoverEnded = Signal()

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

    def _handle_width(self) -> int:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return self.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, self).width()

    def _fraction_at(self, x: float) -> float:
        handle = self._handle_width()
        span = max(1, self.width() - handle)
        return min(1.0, max(0.0, (x - handle / 2) / span))

    def x_at(self, fraction: float) -> float:
        """fraction 자리가 이 막대의 어디인지 (_fraction_at 의 반대)."""
        handle = self._handle_width()
        return handle / 2 + min(1.0, max(0.0, fraction)) * max(1, self.width() - handle)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.isEnabled():
            self._dragging = True
            fraction = self._fraction_at(event.position().x())
            self.setValue(round(fraction * self.maximum()))
            self.moved.emit(fraction)
            self.hovered.emit(fraction)

    def mouseMoveEvent(self, event) -> None:
        fraction = self._fraction_at(event.position().x())
        if self._dragging:
            self.setValue(round(fraction * self.maximum()))
            self.moved.emit(fraction)
        self.hovered.emit(fraction)

    def mouseReleaseEvent(self, event) -> None:
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.released.emit(self._fraction_at(event.position().x()))
            if not self.rect().contains(event.position().toPoint()):
                self.hoverEnded.emit()      # 막대 밖까지 끌고 가서 놓았다

    def leaveEvent(self, event) -> None:
        if not self._dragging:
            self.hoverEnded.emit()
        super().leaveEvent(event)


class SeekPreview(QFrame):
    """탐색 막대 위에 뜨는 작은 창: 가리킨 자리의 화면과 시간. 영상이 없으면(음악) 시간만 보인다.

    영상을 그리는 창(mpv) 위에는 보통 위젯을 겹쳐 그릴 수 없어서 따로 뜨는 창으로 만든다.
    포커스를 가져가지 않고 마우스도 받지 않는다.
    """

    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.ToolTip | Qt.FramelessWindowHint | Qt.NoDropShadowWindowHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setObjectName("seekPreview")
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 2)
        layout.setSpacing(1)
        self.picture = QLabel(self)
        self.picture.setObjectName("previewPicture")
        self.picture.hide()
        self.time = QLabel(self)
        self.time.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.picture, 0, Qt.AlignHCenter)
        layout.addWidget(self.time)
        self._source: tuple[int, int] | None = None
        self._image: QImage | None = None

    def has_picture(self) -> bool:
        return self._source is not None

    def has_image(self) -> bool:
        return self._image is not None

    def set_source(self, size: tuple[int, int] | None) -> None:
        """영상이 화면에 나가는 크기. 그 비율대로 그림 칸을 잡는다. None 이면 그림 칸을 없앤다."""
        if size is not None and (size[0] <= 0 or size[1] <= 0):
            size = None
        if size == self._source:
            return
        self._source = size
        self._image = None
        self.picture.clear()
        if size is None:
            self.picture.hide()
        else:
            scale = min(PREVIEW_MAX.width() / size[0], PREVIEW_MAX.height() / size[1])
            self.picture.setFixedSize(max(16, round(size[0] * scale)), max(16, round(size[1] * scale)))
            self.picture.show()
        self.adjustSize()

    def pixel_box(self) -> int:
        """그림 칸의 긴 쪽이 화면 픽셀로 몇 개인지 (이 크기로 화면을 뽑아 달라고 한다)."""
        ratio = self.parentWidget().devicePixelRatioF()
        longest = max(self.picture.width(), self.picture.height()) * ratio
        return int(-(-longest // 2) * 2)

    def set_image(self, image: QImage | None) -> None:
        self._image = image
        if image is None or self._source is None:
            self.picture.clear()
            return
        ratio = self.parentWidget().devicePixelRatioF()
        pixmap = QPixmap.fromImage(image.scaled(self.picture.size() * ratio, Qt.IgnoreAspectRatio,
                                                Qt.SmoothTransformation))
        pixmap.setDevicePixelRatio(ratio)
        self.picture.setPixmap(pixmap)

    def show_at(self, center_x: int, bottom_y: int, left: int, right: int) -> None:
        """가운데가 center_x, 아래가 bottom_y 에 오게 띄운다 (화면 좌표). left~right 밖으로는 나가지 않는다."""
        self.adjustSize()
        x = max(left, min(center_x - self.width() // 2, right - self.width()))
        self.move(x, bottom_y - self.height())
        if not self.isVisible():
            self.show()


class ControlBar(QWidget):
    playClicked = Signal()
    prevClicked = Signal()
    nextClicked = Signal()
    seekMoved = Signal(float)
    seekReleased = Signal(float)
    seekHovered = Signal(float)     # 탐색 막대에서 마우스가 가리키는 자리 0~1
    volumeMoved = Signal(float)     # 0~130
    muteClicked = Signal()
    speedClicked = Signal()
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
        self.seek.setMouseTracking(True)    # 누르지 않고 올려만 두어도 미리보기를 띄운다
        self.seek.moved.connect(self.seekMoved)
        self.seek.released.connect(self.seekReleased)
        self.seek.hovered.connect(self.seekHovered)
        self.seek.hoverEnded.connect(self.hide_preview)
        self.preview = SeekPreview(self)
        self.duration_label = QLabel("00:00")
        self.mute_button = self._icon(ICON_VOLUME, "음소거 (M)", self.muteClicked)
        self.volume = ClickSlider()
        self.volume.setFixedWidth(90)
        self.volume.setToolTip("볼륨 (↑/↓, 마우스 휠)")
        self.volume.moved.connect(lambda f: self.volumeMoved.emit(f * 130))
        self.volume.released.connect(lambda f: self.volumeMoved.emit(f * 130))
        self.speed_button = QToolButton()   # 지금 배속이 적혀 있고, 누르면 배속을 고르는 메뉴가 나온다
        self.speed_button.setToolTip("재생 속도 (X 느리게, C 빠르게, Z 원래 속도)")
        self.speed_button.setAutoRaise(True)
        self.speed_button.setFocusPolicy(Qt.NoFocus)
        self.speed_button.setText("0.25x")  # 가장 긴 글자에 너비를 맞춰 둔다: 배속이 바뀌어도 옆의 것들이 밀리지 않는다
        self.speed_button.setFixedWidth(self.speed_button.sizeHint().width())
        self.speed_button.clicked.connect(self.speedClicked)
        self.set_speed(1.0)
        self.subtitle_button = self._icon(ICON_SUBTITLE, "자막", self.subtitleClicked)
        self.menu_button = self._icon(ICON_MENU, "메뉴 (화면을 우클릭해도 나옵니다)", self.menuClicked)
        self.full_button = self._icon(ICON_FULL, "전체 화면 (Enter)", self.fullscreenClicked)

        for widget in (self.prev_button, self.play_button, self.next_button, self.time_label):
            layout.addWidget(widget)
        layout.addWidget(self.seek, 1)
        for widget in (self.duration_label, self.mute_button, self.volume, self.speed_button, self.subtitle_button,
                       self.menu_button, self.full_button):
            layout.addWidget(widget)

    # ---- 탐색 막대 위의 미리보기 ------------------------------------------------

    def show_preview(self, fraction: float, picture: tuple[int, int] | None) -> None:
        """탐색 막대의 fraction 자리 위에 그 자리의 시간(과 화면)을 띄운다.

        picture: 영상이 화면에 나가는 크기. None 이면 시간만 보인다. 화면은 set_preview_image 로 넣는다.
        """
        if self._duration <= 0 or not self.isVisible():
            return
        self.set_dimmed(False)
        self.preview.set_source(picture)
        self.preview.time.setText(format_time(fraction * self._duration, self._duration >= 3600))
        at = self.seek.mapToGlobal(QPoint(round(self.seek.x_at(fraction)), 0))
        left = self.mapToGlobal(QPoint(0, 0))
        self.preview.show_at(at.x(), left.y() - PREVIEW_GAP, left.x() + PREVIEW_GAP,
                             left.x() + self.width() - PREVIEW_GAP)

    def hide_preview(self) -> None:
        self.preview.hide()

    def set_preview_image(self, image: QImage | None) -> None:
        self.preview.set_image(image)

    def preview_box(self) -> int:
        return self.preview.pixel_box()

    def hideEvent(self, event) -> None:
        self.hide_preview()     # 전체 화면에서 막대가 치워질 때
        super().hideEvent(event)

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
        if dimmed:
            self.hide_preview()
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

    def set_speed(self, speed: float) -> None:
        self.speed_button.setText(f"{speed_text(speed)}x")
        changed = abs(speed - 1.0) >= 0.005     # 원래 속도가 아니면 글자를 밝게 해서 눈에 띄게 한다
        if self.speed_button.property("accent") != changed:
            self.speed_button.setProperty("accent", changed)
            self.speed_button.style().unpolish(self.speed_button)
            self.speed_button.style().polish(self.speed_button)

    def set_fullscreen(self, full: bool) -> None:
        self.full_button.setText(ICON_WINDOW if full else ICON_FULL)
