"""확장 기능(플러그인)이 플레이어를 다루는 창구.

확장 기능은 이 파일에 있는 것만 쓴다. 플레이어 안쪽 코드는 버전마다 바뀔 수 있지만,
여기 있는 이름과 동작은 API_VERSION 이 같은 동안 그대로 둔다. 만드는 법은 docs/PLUGINS.md.

    from markplayer.plugin_api import Plugin

    class Plugin(Plugin):
        def activate(self, api):
            api.add_action("지금 위치 보여 주기", lambda: api.show_text(f"{api.position:.1f}초"), shortcut="Ctrl+I")

activate 에서 등록한 메뉴, 버튼, 패널, 이벤트는 확장 기능을 끌 때 플레이어가 알아서 치운다.
확장 기능 안에서 난 오류는 플레이어를 멈추지 않고 plugins.log 에 적힌다.
모든 호출은 화면을 그리는 스레드에서 해야 한다 (다른 스레드에서는 api.run_on_main 을 쓴다).
"""
from __future__ import annotations

import copy
import traceback
from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QToolButton, QWidget

API_VERSION = 1

EVENTS = {
    "file-loaded": "영상 파일을 불러왔다. callback(path: Path)",
    "url-loaded": "인터넷 주소의 영상을 불러왔다. callback(url: str)",
    "position": "재생 위치가 바뀌었다 (1초에 10번쯤). callback(seconds: float)",
    "duration": "영상 길이를 알게 됐다. callback(seconds: float)",
    "pause": "멈추거나 다시 재생했다. callback(paused: bool)",
    "end": "영상이 끝까지 재생됐다. callback()",
    "mark-made": "멈춘 화면에서 드래그해 표시를 만들었다. callback(rect)  rect 는 영상 기준 0~1 비율 (x1, y1, x2, y2)",
    "mark-cleared": "표시가 지워졌다. callback()",
    "fullscreen": "전체 화면에 들어가거나 나왔다. callback(on: bool)",
}


class Plugin:
    """확장 기능의 바탕. 폴더의 __init__.py 에 이 클래스를 물려받은 `Plugin` 을 둔다."""

    def activate(self, api: "PlayerApi") -> None:
        """확장 기능을 켤 때 한 번 불린다. 여기서 메뉴, 패널, 이벤트를 등록한다."""
        raise NotImplementedError

    def deactivate(self) -> None:
        """끄거나 플레이어를 닫을 때 불린다. 등록한 것은 자동으로 치워지므로 직접 연 것만 닫으면 된다."""


class PluginSettings:
    """확장 기능마다 따로 저장되는 설정. JSON 으로 저장되므로 숫자, 글, 목록, 사전만 넣는다."""

    def __init__(self, store: dict) -> None:
        self._store = store

    def get(self, key: str, default=None):
        return self._store.get(key, default)

    def __getitem__(self, key: str):
        return self._store[key]

    def __setitem__(self, key: str, value) -> None:
        self._store[key] = value

    def __contains__(self, key: str) -> bool:
        return key in self._store

    def set_defaults(self, defaults: dict) -> None:
        """아직 없는 값만 채운다. 사전 안의 빠진 항목도 채운다."""
        for key, value in defaults.items():
            if key not in self._store:
                self._store[key] = copy.deepcopy(value)
            elif isinstance(value, dict) and isinstance(self._store[key], dict):
                for inner, inner_value in value.items():
                    self._store[key].setdefault(inner, copy.deepcopy(inner_value))


class Panel:
    """창 옆에 붙는 패널 하나. api.add_panel 이 돌려준다."""

    def __init__(self, dock, window, width: int, guard) -> None:
        self._dock, self._window, self._width, self._guard = dock, window, int(width), guard
        self._sized = False

    @property
    def visible(self) -> bool:
        return self._dock.isVisible()

    @property
    def width(self) -> int:
        """지금 너비. 닫혀 있으면 처음에 정한 너비."""
        if self._dock.isVisible() and not self._dock.isFloating():
            self._width = self._dock.width()
        return self._width

    def set_visible(self, visible: bool) -> None:
        self._dock.setVisible(visible)
        if visible and not self._sized:
            self._sized = True
            self._window.resizeDocks([self._dock], [self._width], Qt.Horizontal)

    def show(self) -> None:
        self.set_visible(True)

    def hide(self) -> None:
        self.set_visible(False)

    def toggle(self) -> None:
        self.set_visible(not self.visible)

    def on_visibility(self, callback: Callable[[bool], None]) -> None:
        guarded = self._guard(callback)
        self._dock.visibilityChanged.connect(lambda visible: guarded(bool(visible)))


class PlayerApi:
    """확장 기능 하나에 하나씩 주어지는 창구."""

    api_version = API_VERSION

    def __init__(self, window, plugin_id: str, name: str, settings: PluginSettings, data_dir: Path,
                 report: Callable[[str], None], run_on_main: Callable[[Callable], None]) -> None:
        self.id = plugin_id
        self.name = name
        self.settings = settings
        self.window = window                 # 대화상자의 부모로 쓸 메인 창 (QMainWindow)
        self.run_on_main = run_on_main       # 다른 스레드에서 화면 스레드로 일을 넘긴다: api.run_on_main(함수)
        self._data_dir = data_dir
        self._report = report
        self._cleanup: list[Callable[[], None]] = []
        self._disposed = False

    # ---- 정보 ----------------------------------------------------------------

    @property
    def app_version(self) -> str:
        from . import __version__
        return __version__

    @property
    def data_dir(self) -> Path:
        """이 확장 기능만 쓰는 폴더 (처음 쓸 때 만들어진다)."""
        self._data_dir.mkdir(parents=True, exist_ok=True)
        return self._data_dir

    @property
    def app_data_dir(self) -> Path:
        """플레이어의 데이터 폴더 (%LOCALAPPDATA%\\MarkPlayer). 캡처가 이 아래에 저장된다."""
        from .settings import data_dir
        return data_dir()

    def log(self, message: str) -> None:
        """plugins.log 에 한 줄 적는다."""
        self._report(f"[{self.id}] {message}", count=False)

    # ---- 재생 ----------------------------------------------------------------

    @property
    def path(self) -> Path | None:
        """지금 열려 있는 파일. 인터넷 주소를 보고 있으면 None (그때는 url)."""
        return self.window.current

    @property
    def url(self) -> str | None:
        """지금 열려 있는 인터넷 주소 (사용자가 연 주소 그대로). 파일을 보고 있으면 None."""
        return self.window.url

    @property
    def via(self) -> str | None:
        """지금 인터넷 주소를 연 방법. 파일을 보고 있거나 아직 열리지 않았으면 None.

        "direct" 주소가 영상 파일이었다 / "page", "browser" 플레이어가 페이지에서 찾았다 (stream 에 그 영상이 있다) /
        "yt-dlp" yt-dlp 가 알아냈다 (url 을 yt-dlp 에 그대로 넘기면 받을 수 있다).
        """
        return self.window.via if self.window.url is not None else None

    @property
    def title(self) -> str:
        """지금 보는 것의 제목: 파일이면 파일 이름, 인터넷 영상이면 그 영상의 제목. 연 것이 없으면 빈 글."""
        return self.window.title

    @property
    def stream(self) -> dict | None:
        """플레이어가 페이지에서 직접 찾아낸 영상: {"url": 영상 주소, "headers": {요청에 실을 헤더}, "title": 제목, ...}.

        via 가 "page" 나 "browser" 일 때만 있다. 그 밖에는 None 이고, 그때는 url 을 그대로 쓰면 된다.
        """
        return copy.deepcopy(self.window.stream)

    @property
    def position(self) -> float:
        return float(self.window.video.get("time-pos", 0.0))

    @property
    def duration(self) -> float:
        return float(self.window.duration)

    @property
    def paused(self) -> bool:
        return bool(self.window.video.get("pause", False))

    @property
    def has_video(self) -> bool:
        return self.window.video.has_video()

    def open(self, paths) -> None:
        """파일이나 인터넷 주소(http, https)를 연다. 자막 파일이면 지금 영상에 붙인다."""
        self.window.open_paths([str(p) for p in ([paths] if isinstance(paths, (str, Path)) else paths)])

    def play(self) -> None:
        if self.window.video.loaded:
            self.window.video.player.pause = False

    def pause(self) -> None:
        if self.window.video.loaded:
            self.window.video.player.pause = True

    def toggle_pause(self) -> None:
        self.window.video.toggle_pause()

    def seek(self, seconds: float, relative: bool = True, exact: bool = True) -> None:
        """relative 면 지금 자리에서 seconds 만큼, 아니면 처음부터 seconds 인 자리로 간다."""
        if relative:
            self.window.video.seek_relative(seconds)
        else:
            self.window.video.seek_absolute(seconds, exact=exact)

    def get_property(self, name: str, default=None):
        """재생 엔진(mpv)의 속성을 읽는다. 예: "speed", "video-params", "sub-text"."""
        return self.window.video.get(name, default)

    def set_property(self, name: str, value) -> bool:
        try:
            self.window.video.player[name] = value
        except Exception as error:
            self.log(f"속성 {name}={value!r} 를 바꾸지 못했습니다: {error}")
            return False
        return True

    def command(self, *args):
        """재생 엔진(mpv)에 명령을 보낸다. 실패하면 None."""
        return self.window.video.command(*args)

    def show_text(self, text: str, ms: int = 1500) -> None:
        """화면 위에 글을 잠깐 띄운다."""
        self.window.video.show_text(str(text), ms)

    def tracks(self, kind: str) -> list[dict]:
        """kind: "video" | "audio" | "sub"."""
        return self.window.video.tracks(kind)

    def subtitle_text(self) -> str:
        return str(self.window.video.get("sub-text", "") or "").strip()

    def current_frame(self):
        """지금 화면을 원본 크기 그림(PIL.Image)으로 가져온다. 영상이 없으면 None."""
        return self.window.video.current_frame()

    def capture(self, use_mark: bool = True):
        """지금 화면(과 표시한 부분)을 파일로 저장하고 Capture 를 돌려준다. 영상이 없으면 None.

        Capture: frame(전체 화면 파일), crop(표시한 부분 파일 또는 None), title, position, duration, subtitle.
        """
        video = self.window.video
        if use_mark and video.mark is not None and video.mark_frame is not None:
            return self.window.make_capture(video.mark_frame, video.mark)
        frame = video.current_frame()
        return self.window.make_capture(frame, None) if frame is not None else None

    # ---- 표시 ----------------------------------------------------------------

    @property
    def mark(self):
        """지금 표시한 사각형 (영상 기준 0~1 비율) 또는 None."""
        return self.window.video.mark

    def clear_mark(self) -> None:
        self.window.video.clear_mark()

    # ---- 이벤트 --------------------------------------------------------------

    def on(self, event: str, callback: Callable) -> None:
        """일이 생기면 callback 을 부른다. 이벤트 이름과 인자는 EVENTS 에 있다."""
        if event not in EVENTS:
            raise ValueError(f"모르는 이벤트: {event} (쓸 수 있는 것: {', '.join(EVENTS)})")
        token = self.window.events.subscribe(event, self._guard(callback))
        self.window.refresh_mark_mode()

        def undo() -> None:
            self.window.events.unsubscribe(token)
            self.window.refresh_mark_mode()

        self._cleanup.append(undo)

    def later(self, ms: int, callback: Callable[[], None]) -> None:
        """ms 밀리초 뒤에 한 번 부른다."""
        self._timer(ms, callback, single=True)

    def every(self, ms: int, callback: Callable[[], None]) -> Callable[[], None]:
        """ms 밀리초마다 부른다. 돌려주는 함수를 부르면 멈춘다."""
        return self._timer(ms, callback, single=False).stop

    def _timer(self, ms: int, callback, single: bool) -> QTimer:
        timer = QTimer(self.window)
        timer.setSingleShot(single)
        timer.setInterval(max(0, int(ms)))
        guarded = self._guard(callback)
        timer.timeout.connect(lambda: guarded())
        timer.start()
        self._cleanup.append(lambda: (timer.stop(), timer.deleteLater()))
        return timer

    # ---- 화면 ----------------------------------------------------------------

    def add_action(self, text: str, callback: Callable[[], None], shortcut: str | None = None, menu: str = "확장",
                   checkable: bool = False) -> QAction:
        """메뉴에 항목을 넣는다. menu 는 항목이 들어갈 메뉴 이름 (없으면 새로 생긴다).

        shortcut 이 이미 다른 데서 쓰이고 있으면 단축키 없이 메뉴에만 들어간다.
        """
        action = QAction(str(text), self.window)
        action.setCheckable(checkable)
        guarded = self._guard(callback)
        action.triggered.connect(lambda *_: guarded())
        if shortcut:
            if self.window.shortcut_in_use(shortcut):
                self.log(f"단축키 {shortcut} 는 이미 쓰이고 있어 '{text}' 에는 붙이지 않았습니다.")
            else:
                action.setShortcut(QKeySequence(shortcut))
        self.window.add_extension_action(menu, action)
        self._cleanup.append(lambda: self.window.remove_extension_action(menu, action))
        return action

    def add_panel(self, title: str, widget: QWidget, area: str = "right", width: int = 360) -> Panel:
        """창 옆에 패널을 붙인다 (처음에는 닫혀 있다). area: "right" | "left"."""
        dock = self.window.add_extension_panel(f"{self.id}-{len(self._cleanup)}", str(title), widget, area)
        self._cleanup.append(lambda: self.window.remove_extension_panel(dock))
        return Panel(dock, self.window, width, self._guard)

    def add_control_button(self, text: str, tooltip: str, callback: Callable[[], None],
                           checkable: bool = False) -> QToolButton:
        """아래 조작 막대에 버튼을 넣는다."""
        button = QToolButton()
        button.setText(str(text))
        button.setToolTip(str(tooltip))
        button.setCheckable(checkable)
        button.setFocusPolicy(Qt.NoFocus)
        guarded = self._guard(callback)
        button.clicked.connect(lambda *_: guarded())
        self.window.controls.add_extension_button(button)
        self._cleanup.append(lambda: self.window.controls.remove_extension_button(button))
        return button

    # ---- 안쪽 ----------------------------------------------------------------

    def _guard(self, callback: Callable) -> Callable:
        """확장 기능의 함수를 감싼다: 오류가 나도 플레이어는 계속 돌고, 꺼진 뒤에는 불리지 않는다."""

        def call(*args):
            if self._disposed:
                return None
            try:
                return callback(*args)
            except Exception:
                self._report(f"[{self.id}] {traceback.format_exc()}")
                return None

        return call

    def _dispose(self) -> None:
        self._disposed = True
        for undo in reversed(self._cleanup):
            try:
                undo()
            except Exception:
                self._report(f"[{self.id}] 정리 중 오류\n{traceback.format_exc()}", count=False)
        self._cleanup.clear()
