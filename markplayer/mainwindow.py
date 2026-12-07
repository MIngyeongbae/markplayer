"""메인 창: 영상, 조작 막대, 메뉴와 단축키를 묶고, 확장 기능이 붙을 자리를 내준다.

화면에는 영상 말고 눈에 걸리는 것이 없게 한다. 메뉴 막대는 숨겨 두고(우클릭이나 ☰ 버튼으로 연다),
재생 중에 마우스를 가만히 두면 조작 막대의 내용과 커서도 사라진다.
AI 같은 부가 기능은 이 창이 직접 알지 못한다. 확장 기능(plugins.py)이 plugin_api 를 통해 붙는다.
"""
from __future__ import annotations

import ctypes
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QCursor, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QDockWidget, QFileDialog, QMainWindow, QMenu, QMessageBox, QVBoxLayout, QWidget,
)

from . import __version__, subtitles
from .capture import Capture, format_time, save_capture
from .controls import ControlBar, speed_text
from .events import EventHub
from .plugins import PluginManager
from .settings import APP_NAME, Settings, sub_dir
from .theme import dark_title_bar
from .thumbs import Thumbnailer
from .video import VideoWidget

SUB_FILTER = "자막 (" + " ".join(f"*{ext}" for ext in sorted(subtitles.SUB_EXTS)) + ");;모든 파일 (*)"
MEDIA_FILTER = "영상과 음악 (" + " ".join(f"*{ext}" for ext in sorted(subtitles.MEDIA_EXTS)) + ");;모든 파일 (*)"
IDLE_SECONDS = 2.5      # 재생 중 마우스를 이만큼 가만히 두면 조작 막대와 커서를 숨긴다
SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)     # 배속 메뉴에 나오는 값. X / C 키로는 0.25~4배까지 0.1씩 바꾼다


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.events = EventHub()                # 확장 기능에 알리는 일들 (plugin_api.EVENTS)
        self.current: Path | None = None
        self.playlist: list[Path] = []
        self._pending_subs: list[Path] = []     # 영상과 함께 끌어다 놓은 자막 (영상이 열린 뒤 붙인다)
        self.duration = 0.0
        self._paused = True
        self._ended = False
        self._click_time = 0.0
        self._mouse_time = time.monotonic()
        self._cursor_pos = QCursor.pos()
        self._was_maximized = False
        self._extension_menus: dict[str, QMenu] = {}

        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.resize(1120, 700)

        self.video = VideoWidget(settings, sub_dir("watch_later"), self)
        self.controls = ControlBar(self)
        self.thumbs = Thumbnailer(self)         # 탐색 막대 미리보기에 쓸 화면을 만든다 (처음 쓸 때 엔진이 뜬다)
        central = QWidget(self)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.controls)
        self.setCentralWidget(central)

        self._build_actions()
        self._build_menus()
        self._connect()

        self.controls.set_volume(float(settings["volume"]))
        self.controls.set_muted(bool(settings["mute"]))
        self._sync_pause()
        self.menuBar().setVisible(bool(settings["show_menu_bar"]))
        geometry = settings["window"]
        if isinstance(geometry, list) and len(geometry) == 4:
            self.setGeometry(*geometry)
        dark_title_bar(self)

        self.plugins = PluginManager(self, settings)
        self.plugins.load()

        self._idle_timer = QTimer(self, interval=200, timeout=self._poll_idle)
        self._idle_timer.start()

    # ---- 동작과 메뉴 ----------------------------------------------------------

    def _action(self, text: str, slot, *shortcuts: str, repeat: bool = False, checkable: bool = False) -> QAction:
        action = QAction(text, self)
        if shortcuts:
            action.setShortcuts([QKeySequence(s) for s in shortcuts])
        action.setAutoRepeat(repeat)
        action.setCheckable(checkable)
        action.triggered.connect(lambda *_: slot())
        self.addAction(action)      # 메뉴 막대가 숨겨져 있어도 단축키가 먹도록 창에도 붙인다
        return action

    def _option(self, text: str, key: str, apply=None) -> QAction:
        """설정 하나를 켜고 끄는 메뉴 항목."""
        action = QAction(text, self)
        action.setCheckable(True)
        action.setChecked(bool(self.settings[key]))

        def changed(checked: bool) -> None:
            self.settings[key] = bool(checked)
            if apply is not None:
                apply()

        action.triggered.connect(changed)
        return action

    def _build_actions(self) -> None:
        v = self.video
        a = self._action
        self.act_open = a("열기…", self.open_dialog, "Ctrl+O")
        self.act_open_sub = a("자막 파일 열기…", self.open_subtitle_dialog, "Alt+O")
        self.act_quit = a("끝내기", self.close, "Ctrl+Q")

        self.act_play = a("재생 / 일시정지", v.toggle_pause, "Space")
        self.act_back = a("5초 뒤로", lambda: self.seek(-5), "Left", repeat=True)
        self.act_forward = a("5초 앞으로", lambda: self.seek(5), "Right", repeat=True)
        self.act_back_long = a("1분 뒤로", lambda: self.seek(-60), "Ctrl+Left", repeat=True)
        self.act_forward_long = a("1분 앞으로", lambda: self.seek(60), "Ctrl+Right", repeat=True)
        self.act_frame_back = a("한 프레임 뒤로", lambda: v.frame_step(False), "D", repeat=True)
        self.act_frame_next = a("한 프레임 앞으로", lambda: v.frame_step(True), "F", repeat=True)
        self.act_prev = a("이전 파일", lambda: self.step_playlist(-1), "PgUp")
        self.act_next = a("다음 파일", lambda: self.step_playlist(1), "PgDown")
        self.act_slower = a("느리게", lambda: self.change_speed(-0.1), "X", repeat=True)
        self.act_faster = a("빠르게", lambda: self.change_speed(0.1), "C", repeat=True)
        self.act_speed_reset = a("원래 속도", lambda: self.change_speed(None), "Z")

        self.act_volume_up = a("볼륨 크게", lambda: self.change_volume(5), "Up", repeat=True)
        self.act_volume_down = a("볼륨 작게", lambda: self.change_volume(-5), "Down", repeat=True)
        self.act_mute = a("음소거", self.toggle_mute, "M")

        self.act_sub_visible = a("자막 보이기", self.toggle_sub_visible, "Alt+H", checkable=True)
        self.act_sub_earlier = a("싱크 0.5초 빠르게", lambda: self.change_sub_delay(-0.5), ",", repeat=True)
        self.act_sub_later = a("싱크 0.5초 느리게", lambda: self.change_sub_delay(0.5), ".", repeat=True)
        self.act_sub_sync_reset = a("싱크 원래대로", lambda: self.change_sub_delay(None), "/")
        self.act_sub_bigger = a("글자 크게", lambda: self.change_sub_scale(0.1), "Ctrl+Up", repeat=True)
        self.act_sub_smaller = a("글자 작게", lambda: self.change_sub_scale(-0.1), "Ctrl+Down", repeat=True)
        self.act_sub_up = a("위로 올리기", lambda: self.change_sub_pos(-2), "Alt+Up", repeat=True)
        self.act_sub_down = a("아래로 내리기", lambda: self.change_sub_pos(2), "Alt+Down", repeat=True)

        self.act_fullscreen = a("전체 화면", self.toggle_fullscreen, "Return", "Enter", "Alt+Return", "F11")
        self.act_escape = a("표시 지우기 / 전체 화면 나가기", self.escape, "Esc")
        self.act_menu_bar = a("위쪽 메뉴 막대 보이기", self.toggle_menu_bar, "Ctrl+M", checkable=True)
        self.act_menu_bar.setChecked(bool(self.settings["show_menu_bar"]))
        self.act_plugins = a("확장 기능 관리…", self.show_plugins)
        self.act_about = a("정보", self.about)

        apply = v.apply_playback_settings
        self.opt_hwdec = self._option("그래픽카드로 디코딩 (끄면 CPU 로 풀고 그래픽카드 메모리를 덜 씁니다)", "hwdec", apply)
        self.opt_sync = self._option("모니터 주사율에 맞춰 부드럽게 (배터리로 쓸 때는 자동으로 쉼)", "display_sync", apply)
        self.opt_deinterlace = self._option("방송·DVD 영상의 빗살 무늬 없애기 (디인터레이스)", "deinterlace", apply)
        self.opt_light = self._option("화면 처리 가볍게 (사양이 낮은 PC, 4K 에서 그래픽카드를 덜 씀)", "light_render", apply)
        self.opt_auto_hide = self._option("재생 중 조작 막대와 커서 숨기기", "auto_hide_controls")
        self.opt_single = self._option("파일을 열 때 이 창에서 열기 (새 창을 띄우지 않음)", "single_instance")

    def _build_menus(self) -> None:
        bar = self.menuBar()
        self.menu_file = bar.addMenu("파일")
        self.menu_file.addAction(self.act_open)
        self.menu_file.addAction(self.act_open_sub)
        self.menu_recent = self.menu_file.addMenu("최근 파일")
        self.menu_recent.aboutToShow.connect(self._fill_recent)
        self.menu_file.addSeparator()
        self.menu_file.addAction(self.opt_single)
        self.menu_file.addSeparator()
        self.menu_file.addAction(self.act_quit)

        self.menu_play = bar.addMenu("재생")
        self.menu_play.addActions([self.act_play, self.act_back, self.act_forward, self.act_back_long,
                                   self.act_forward_long, self.act_frame_back, self.act_frame_next])
        self.menu_play.addSeparator()
        self.menu_play.addActions([self.act_prev, self.act_next])
        self.menu_play.addSeparator()
        self.menu_speed = self.menu_play.addMenu("재생 속도")
        self.menu_speed.aboutToShow.connect(self._fill_speed_menu)
        self.menu_play.addSeparator()
        self.menu_render = self.menu_play.addMenu("화면 처리")
        self.menu_render.addActions([self.opt_sync, self.opt_deinterlace, self.opt_hwdec, self.opt_light])

        self.menu_sub = bar.addMenu("자막")
        self.menu_sub.aboutToShow.connect(self._fill_sub_menu)
        self.menu_audio = bar.addMenu("소리")
        self.menu_audio.aboutToShow.connect(self._fill_audio_menu)

        # 확장 기능이 만드는 메뉴는 여기(소리와 보기 사이)에 들어온다: add_extension_action
        self.menu_view = bar.addMenu("보기")
        self.menu_view.addActions([self.act_fullscreen, self.act_escape])
        self.menu_view.addSeparator()
        self.menu_view.addActions([self.opt_auto_hide, self.act_menu_bar])
        self.menu_view.addSeparator()
        self.menu_view.addAction(self.act_plugins)
        self.menu_help = bar.addMenu("도움말")
        self.menu_help.addAction(self.act_about)

    def _top_menus(self) -> list[QMenu]:
        return [self.menu_file, self.menu_play, self.menu_sub, self.menu_audio, *self._extension_menus.values(),
                self.menu_view, self.menu_help]

    def _connect(self) -> None:
        v, c = self.video, self.controls
        v.positionChanged.connect(self._on_position)
        v.durationChanged.connect(self._on_duration)
        v.pauseChanged.connect(self._on_pause)
        v.eofChanged.connect(self._on_eof)
        v.volumeChanged.connect(self._on_volume)
        v.muteChanged.connect(self._on_mute)
        v.speedChanged.connect(c.set_speed)
        v.fileLoaded.connect(self._on_file_loaded)
        v.clicked.connect(self._on_video_clicked)
        v.doubleClicked.connect(self._on_video_double_clicked)
        v.wheelStep.connect(self._on_wheel)
        v.mouseActivity.connect(self._on_mouse_activity)
        v.markMade.connect(self._on_mark_made)
        v.markCleared.connect(self._on_mark_cleared)
        v.setContextMenuPolicy(Qt.CustomContextMenu)
        v.customContextMenuRequested.connect(self._show_context_menu)

        c.playClicked.connect(v.toggle_pause)
        c.prevClicked.connect(lambda: self.step_playlist(-1))
        c.nextClicked.connect(lambda: self.step_playlist(1))
        c.seekMoved.connect(lambda f: v.seek_absolute(f * self.duration, exact=False))
        c.seekReleased.connect(lambda f: v.seek_absolute(f * self.duration, exact=True))
        c.seekHovered.connect(self._on_seek_hover)
        self.thumbs.ready.connect(self._on_thumbnail)
        c.volumeMoved.connect(self.set_volume)
        c.muteClicked.connect(self.toggle_mute)
        c.speedClicked.connect(self._popup_speed_menu)
        c.subtitleClicked.connect(self._popup_sub_menu)
        c.menuClicked.connect(self._popup_main_menu)
        c.fullscreenClicked.connect(self.toggle_fullscreen)

    # ---- 확장 기능이 붙는 자리 (plugin_api 가 부른다) ---------------------------

    def shortcut_in_use(self, shortcut: str) -> bool:
        wanted = QKeySequence(shortcut)
        return any(sequence == wanted for action in self.actions() for sequence in action.shortcuts())

    def add_extension_action(self, menu_title: str, action: QAction) -> None:
        menu = self._extension_menus.get(menu_title)
        if menu is None:
            menu = QMenu(menu_title, self)
            self._extension_menus[menu_title] = menu
            self.menuBar().insertMenu(self.menu_view.menuAction(), menu)
        menu.addAction(action)
        self.addAction(action)

    def remove_extension_action(self, menu_title: str, action: QAction) -> None:
        menu = self._extension_menus.get(menu_title)
        if menu is not None:
            menu.removeAction(action)
            if menu.isEmpty():
                self.menuBar().removeAction(menu.menuAction())
                del self._extension_menus[menu_title]
                menu.deleteLater()
        self.removeAction(action)
        action.deleteLater()

    def add_extension_panel(self, name: str, title: str, widget: QWidget, area: str) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setObjectName(f"panel-{name}")
        dock.setWidget(widget)
        dock.setAllowedAreas(Qt.LeftDockWidgetArea | Qt.RightDockWidgetArea)
        dock.setFeatures(QDockWidget.DockWidgetClosable | QDockWidget.DockWidgetMovable)
        self.addDockWidget(Qt.LeftDockWidgetArea if area == "left" else Qt.RightDockWidgetArea, dock)
        dock.hide()
        return dock

    def remove_extension_panel(self, dock: QDockWidget) -> None:
        self.removeDockWidget(dock)
        dock.deleteLater()

    def refresh_mark_mode(self) -> None:
        """표시를 받아 쓰는 확장 기능이 있을 때만 드래그로 표시를 만들 수 있게 한다."""
        self.video.set_mark_enabled(self.events.count("mark-made") > 0)

    def make_capture(self, frame, rect) -> Capture:
        return save_capture(
            sub_dir("captures"), frame, rect,
            title=self.current.name if self.current else "",
            position=float(self.video.get("time-pos", 0.0)),
            duration=self.duration,
            subtitle=str(self.video.get("sub-text", "") or "").strip(),
        )

    def show_plugins(self) -> None:
        from .plugindialog import PluginDialog
        PluginDialog(self.plugins, self).exec()

    # ---- 파일 열기 ------------------------------------------------------------

    def open_dialog(self) -> None:
        start = self.settings["last_dir"] or str(Path.home())
        names, _ = QFileDialog.getOpenFileNames(self, "열기", start, MEDIA_FILTER)
        if names:
            self.open_paths(names)

    def open_subtitle_dialog(self) -> None:
        start = str(self.current.parent) if self.current else (self.settings["last_dir"] or str(Path.home()))
        names, _ = QFileDialog.getOpenFileNames(self, "자막 파일 열기", start, SUB_FILTER)
        if names:
            self.open_paths(names)

    def open_paths(self, names) -> None:
        """파일 여러 개를 받는다. 자막은 지금 영상에 붙이고, 영상은 첫 번째부터 재생한다."""
        paths = [Path(n) for n in names if n and Path(n).is_file()]
        subs = [p for p in paths if p.suffix.lower() in subtitles.SUB_EXTS]
        media = [p for p in paths if p.suffix.lower() not in subtitles.SUB_EXTS]
        if media:
            self.playlist = media if len(media) > 1 else subtitles.siblings(media[0])
            self._pending_subs = subs
            self.play(media[0])
        elif subs and self.video.loaded:
            for index, sub in enumerate(subs):
                self.add_subtitle_file(sub, select=index == 0)
            self.video.show_text(f"자막: {subs[0].name}")

    def receive_files(self, names: list[str]) -> None:
        """다른 데서 연 파일을 넘겨받는다 (탐색기에서 더블클릭했을 때). 지금 보던 것 대신 이 창에서 연다."""
        if names:
            self.open_paths(names)
        self.bring_to_front()

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        self.show()
        self.raise_()
        self.activateWindow()
        try:
            ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(int(self.winId())))
        except (AttributeError, OSError):
            pass

    def play(self, path: Path) -> None:
        self.current = path
        self.duration = 0.0
        self._ended = False
        self.thumbs.cancel()
        self.controls.hide_preview()
        self.controls.set_preview_image(None)
        self.video.load(path)
        self.setWindowTitle(f"{path.name} - {APP_NAME}")
        self.settings.add_recent(str(path))
        self.settings["last_dir"] = str(path.parent)

    def step_playlist(self, step: int) -> None:
        if self.current is None or not self.playlist:
            return
        try:
            index = self.playlist.index(self.current) + step
        except ValueError:
            return
        if 0 <= index < len(self.playlist):
            self.play(self.playlist[index])
        else:
            self.video.show_text("마지막 파일입니다" if step > 0 else "첫 번째 파일입니다")

    def add_subtitle_file(self, path: Path, select: bool = True) -> None:
        stem = self.current.stem if self.current else ""
        sources = subtitles.prepare(path, sub_dir("subcache"), stem, self.settings["sub_codepage"])
        chosen = subtitles.pick_default(sources, self.settings["sub_lang"])
        for index, source in enumerate(sources):
            self.video.add_subtitle(source.path, source.title, source.lang, select=select and index == chosen)

    def _on_file_loaded(self) -> None:
        if self.current is None:
            return
        files = subtitles.find_sidecars(self.current) + self._pending_subs
        self._pending_subs = []
        sources = []
        for sub in dict.fromkeys(files):
            sources += subtitles.prepare(sub, sub_dir("subcache"), self.current.stem, self.settings["sub_codepage"])
        chosen = subtitles.pick_default(sources, self.settings["sub_lang"])
        for index, source in enumerate(sources):
            self.video.add_subtitle(source.path, source.title, source.lang, select=index == chosen)
        self._sync_pause()
        self.events.emit("file-loaded", self.current)

    def _fill_recent(self) -> None:
        self.menu_recent.clear()
        for name in self.settings["recent"]:
            action = self.menu_recent.addAction(Path(name).name)
            action.setToolTip(name)
            action.setEnabled(Path(name).is_file())
            action.triggered.connect(lambda *_, n=name: self.open_paths([n]))
        if not self.settings["recent"]:
            self.menu_recent.addAction("(없음)").setEnabled(False)

    # ---- 재생 조작 ------------------------------------------------------------

    def seek(self, seconds: float) -> None:
        if not self.video.loaded:
            return
        self.video.seek_relative(seconds)
        position = min(self.duration, max(0.0, float(self.video.get("time-pos", 0.0)) + seconds))
        self.video.show_text(f"{format_time(position, self.duration >= 3600)} / "
                             f"{format_time(self.duration, self.duration >= 3600)}", 800)

    def set_speed(self, speed: float) -> None:
        speed = min(4.0, max(0.25, round(float(speed), 2)))
        self.video.player.speed = speed
        self.video.show_text(f"속도 {speed_text(speed)}배")

    def change_speed(self, delta: float | None) -> None:
        """delta 만큼 빠르게(느리게). None 이면 원래 속도로."""
        self.set_speed(1.0 if delta is None else float(self.video.get("speed", 1.0)) + delta)

    def _fill_speed_menu(self) -> None:
        menu = self.menu_speed
        menu.clear()
        group = QActionGroup(menu)
        current = float(self.video.get("speed", 1.0))
        choices = [(speed, "보통" if speed == 1.0 else f"{speed_text(speed)}배") for speed in SPEEDS]
        if not any(abs(speed - current) < 0.005 for speed in SPEEDS):       # X / C 키로 맞춘 값
            choices.append((current, f"직접 맞춘 속도 ({speed_text(current)}배)"))
        for speed, label in choices:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(abs(speed - current) < 0.005)
            action.triggered.connect(lambda *_, s=speed: self.set_speed(s))
            group.addAction(action)
        menu.addSeparator()
        menu.addActions([self.act_slower, self.act_faster, self.act_speed_reset])

    def _popup_speed_menu(self) -> None:
        self._fill_speed_menu()
        self._popup_above(self.menu_speed, self.controls.speed_button)

    def _on_seek_hover(self, fraction: float) -> None:
        """탐색 막대에 마우스를 올렸다: 그 자리의 시간을 띄우고, 영상이면 그 자리의 화면도 부탁한다."""
        if self.current is None or self.duration <= 0:
            return
        size = self.video.display_size()
        self.controls.show_preview(fraction, size)
        if size is not None:
            self.thumbs.request(self.current, fraction * self.duration, self.controls.preview_box())

    def _on_thumbnail(self, path: str, _seconds: float, image) -> None:
        if self.current is not None and path == str(self.current):      # 그사이 다른 파일을 열었으면 버린다
            self.controls.set_preview_image(image)

    def set_volume(self, volume: float) -> None:
        self.video.player.volume = min(130.0, max(0.0, volume))

    def change_volume(self, delta: float) -> None:
        volume = min(130.0, max(0.0, float(self.video.get("volume", 100.0)) + delta))
        self.video.player.volume = volume
        self.video.show_text(f"볼륨 {round(volume)}", 800)

    def toggle_mute(self) -> None:
        muted = not bool(self.video.get("mute", False))
        self.video.player.mute = muted
        self.video.show_text("음소거" if muted else "소리 켬", 800)

    def _on_position(self, seconds: float) -> None:
        self.controls.set_position(seconds)
        self.events.emit("position", seconds)

    def _on_duration(self, seconds: float) -> None:
        self.duration = seconds
        self.controls.set_duration(seconds)
        if seconds > 0:
            self.events.emit("duration", seconds)

    def _on_pause(self, paused: bool) -> None:
        self._paused = paused
        self._mouse_time = time.monotonic()      # 방금 조작했으니 막대를 바로 숨기지 않는다
        self.controls.set_paused(paused)
        self.events.emit("pause", paused)

    def _sync_pause(self) -> None:
        """재생 상태를 엔진에서 직접 읽어 맞춘다. 엔진이 처음에 알려 준 값은 연결하기 전에 지나갔을 수 있다."""
        self._paused = bool(self.video.get("pause", False))
        self.controls.set_paused(self._paused or not self.video.loaded)    # 아무것도 열지 않았으면 '재생' 모양

    def _on_eof(self, reached: bool) -> None:
        self._ended = reached
        if reached:
            self.events.emit("end")

    def _on_volume(self, volume: float) -> None:
        self.settings["volume"] = round(volume)
        self.controls.set_volume(volume)

    def _on_mute(self, muted: bool) -> None:
        self.settings["mute"] = muted
        self.controls.set_muted(muted)

    def _on_wheel(self, step: int) -> None:
        self.change_volume(5 * step)

    def _on_mark_made(self) -> None:
        if self.video.mark is not None:
            self.events.emit("mark-made", self.video.mark)

    def _on_mark_cleared(self) -> None:
        self.events.emit("mark-cleared")

    # ---- 자막과 소리 ----------------------------------------------------------

    def _set_property(self, name: str, value) -> None:
        try:
            self.video.player[name] = value
        except Exception as exc:
            self.video.log.append(f"[property] {name}={value}: {exc}")

    @staticmethod
    def _track_label(track: dict, kind: str) -> str:
        parts = [str(track["title"])] if track.get("title") else []
        if track.get("lang"):
            parts.append(f"[{track['lang']}]")
        if not parts:
            parts.append(f"{kind} {track.get('id')}")
        if track.get("codec") and not track.get("external"):
            parts.append(f"({track['codec']})")
        return " ".join(parts).replace("&", "&&")

    def _add_track_choices(self, menu: QMenu, prop: str, kind: str, label: str, off_label: str) -> None:
        group = QActionGroup(menu)
        current = self.video.get(prop, False)
        off = menu.addAction(off_label)
        off.setCheckable(True)
        off.setChecked(not current)
        off.triggered.connect(lambda *_: self._set_property(prop, "no"))
        group.addAction(off)
        for track in self.video.tracks(kind):
            action = menu.addAction(self._track_label(track, label))
            action.setCheckable(True)
            action.setChecked(track.get("id") == current)
            action.triggered.connect(lambda *_, i=track.get("id"): self._set_property(prop, i))
            group.addAction(action)

    def _fill_sub_menu(self) -> None:
        menu = self.menu_sub
        menu.clear()
        menu.addAction(self.act_open_sub)
        self.act_sub_visible.setChecked(bool(self.video.get("sub-visibility", True)))
        menu.addAction(self.act_sub_visible)
        menu.addSeparator()
        self._add_track_choices(menu, "sid", "sub", "자막", "자막 끄기")
        second = menu.addMenu("두 번째 자막 (위쪽에 함께 표시)")
        self._add_track_choices(second, "secondary-sid", "sub", "자막", "끄기")
        menu.addSeparator()
        menu.addActions([self.act_sub_earlier, self.act_sub_later, self.act_sub_sync_reset])
        menu.addSeparator()
        menu.addActions([self.act_sub_bigger, self.act_sub_smaller, self.act_sub_up, self.act_sub_down])

    def _fill_audio_menu(self) -> None:
        menu = self.menu_audio
        menu.clear()
        self._add_track_choices(menu, "aid", "audio", "소리", "소리 끄기")
        menu.addSeparator()
        menu.addActions([self.act_volume_up, self.act_volume_down, self.act_mute])

    def _popup_above(self, menu: QMenu, button: QWidget) -> None:
        """조작 막대의 버튼 바로 위에 메뉴를 띄운다."""
        size = menu.sizeHint()
        corner = button.mapToGlobal(QPoint(button.width(), 0))
        menu.exec(QPoint(max(0, corner.x() - size.width()), corner.y() - size.height()))

    def _popup_sub_menu(self) -> None:
        self._fill_sub_menu()
        self._popup_above(self.menu_sub, self.controls.subtitle_button)

    def toggle_sub_visible(self) -> None:
        visible = not bool(self.video.get("sub-visibility", True))
        self._set_property("sub-visibility", visible)
        self.video.show_text("자막 보임" if visible else "자막 숨김", 800)

    def change_sub_delay(self, delta: float | None) -> None:
        delay = 0.0 if delta is None else round(float(self.video.get("sub-delay", 0.0)) + delta, 3)
        self._set_property("sub-delay", delay)
        self.video.show_text(f"자막 싱크 {delay:+.1f}초" if delay else "자막 싱크 원래대로")

    def change_sub_scale(self, delta: float) -> None:
        scale = min(3.0, max(0.3, round(float(self.video.get("sub-scale", 1.0)) + delta, 2)))
        self._set_property("sub-scale", scale)
        self.settings["sub_scale"] = scale
        self.video.show_text(f"자막 크기 {round(scale * 100)}%", 800)

    def change_sub_pos(self, delta: int) -> None:
        position = min(150, max(0, int(self.video.get("sub-pos", 100)) + delta))
        self._set_property("sub-pos", position)
        self.settings["sub_pos"] = position

    # ---- 화면 ----------------------------------------------------------------

    def _on_video_clicked(self) -> None:
        self._click_time = time.monotonic()
        self.video.toggle_pause()

    def _on_video_double_clicked(self) -> None:
        if time.monotonic() - self._click_time < 0.7:
            self.video.toggle_pause()   # 첫 번째 클릭이 바꾼 재생 상태를 되돌린다
        self.toggle_fullscreen()

    def _main_menu(self) -> QMenu:
        """메뉴 막대를 숨겨 두었으므로, 모든 메뉴를 한 메뉴 안에 모아 보여 준다."""
        menu = QMenu(self)
        menu.addAction(self.act_open)
        menu.addAction(self.act_play)
        menu.addSeparator()
        for sub in self._top_menus():
            menu.addMenu(sub)
        menu.addSeparator()
        menu.addAction(self.act_fullscreen)
        menu.addAction(self.act_quit)
        return menu

    def _show_context_menu(self, pos: QPoint) -> None:
        self._main_menu().exec(self.video.mapToGlobal(pos))

    def _popup_main_menu(self) -> None:
        self._popup_above(self._main_menu(), self.controls.menu_button)

    def toggle_menu_bar(self) -> None:
        visible = not bool(self.settings["show_menu_bar"])
        self.settings["show_menu_bar"] = visible
        self.act_menu_bar.setChecked(visible)
        if not self.isFullScreen():
            self.menuBar().setVisible(visible)

    def toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.menuBar().setVisible(bool(self.settings["show_menu_bar"]))
            self.controls.show()
            if self._was_maximized:
                self.showMaximized()
            else:
                self.showNormal()
        else:
            self._was_maximized = self.isMaximized()
            self.menuBar().hide()
            self.controls.hide()
            self.controls.set_dimmed(False, animate=False)
            self.showFullScreen()
        self._mouse_time = time.monotonic()
        self.video.update_cursor(hidden=False)
        self.controls.set_fullscreen(self.isFullScreen())
        self.events.emit("fullscreen", self.isFullScreen())

    def escape(self) -> None:
        if self.video.mark is not None:
            self.video.clear_mark()
        elif self.isFullScreen():
            self.toggle_fullscreen()

    def _on_mouse_activity(self) -> None:
        self._mouse_time = time.monotonic()
        self.controls.set_dimmed(False)
        self.video.update_cursor(hidden=False)

    def _poll_idle(self) -> None:
        """재생 중에 마우스를 가만히 두면 조작 막대의 내용과 커서를 숨기고, 움직이면 다시 보인다.

        창 모드에서는 막대의 자리(검은 띠)는 그대로 두고 안의 내용만 숨긴다. 영상 크기가 바뀌지 않는다.
        전체 화면에서는 막대를 아예 치워 두었다가 마우스를 맨 아래로 가져가면 꺼낸다.
        """
        now = time.monotonic()
        pos = QCursor.pos()
        local = self.mapFromGlobal(pos)
        inside = self.rect().contains(local)
        if pos != self._cursor_pos:
            self._cursor_pos = pos
            if inside:
                self._mouse_time = now
        playing = self.video.loaded and not self._paused and not self._ended
        busy = (QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None
                or self.controls.is_dragging() or QApplication.mouseButtons() != Qt.NoButton)
        idle = playing and not busy and now - self._mouse_time > IDLE_SECONDS
        if self.isFullScreen():
            reach = self.controls.height() + 8 if self.controls.isVisible() else 4
            show = inside and local.y() >= self.height() - reach
            if self.controls.isVisible() != show:
                self.controls.setVisible(show)
            self.video.update_cursor(hidden=idle and not show)
        else:
            over_bar = self.controls.rect().contains(self.controls.mapFromGlobal(pos))
            hide = idle and not over_bar and bool(self.settings["auto_hide_controls"])
            self.controls.set_dimmed(hide)
            self.video.update_cursor(hidden=hide)

    def changeEvent(self, event) -> None:
        if event.type() == QEvent.ActivationChange and not self.isActiveWindow():
            self.controls.hide_preview()    # 다른 창으로 넘어가면 미리보기가 그 위에 남지 않게 한다
        super().changeEvent(event)

    def about(self) -> None:
        active = [info.name for info in self.plugins.plugins if info.active]
        QMessageBox.information(
            self, f"{APP_NAME} 정보",
            f"{APP_NAME} {__version__}\n\n"
            f"재생 엔진: {self.video.get('mpv-version', 'mpv')}\n"
            f"켜져 있는 확장 기능: {', '.join(active) if active else '없음'}\n\n"
            "화면을 우클릭하면 메뉴가 나옵니다.",
        )

    # ---- 창 ------------------------------------------------------------------

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        names = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if names:
            event.acceptProposedAction()
            self.open_paths(names)

    def closeEvent(self, event) -> None:
        if not self.isFullScreen() and not self.isMaximized():
            geometry = self.geometry()
            self.settings["window"] = [geometry.x(), geometry.y(), geometry.width(), geometry.height()]
        self._idle_timer.stop()
        self.controls.hide_preview()
        self.thumbs.shutdown()
        self.plugins.shutdown()
        self.video.shutdown()
        self.settings.save()
        super().closeEvent(event)
