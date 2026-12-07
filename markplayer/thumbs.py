"""탐색 막대에 마우스를 올렸을 때 보여 줄 작은 화면(미리보기)을 만든다.

보고 있는 영상은 건드리지 않는다. 화면도 소리도 없는 두 번째 mpv 엔진이 같은 파일을 따로 열어, 가리킨 자리
바로 앞의 키프레임 한 장만 풀고 작게 줄여서 넘긴다 (1080p 는 10ms, 4K HEVC 10비트는 50ms 쯤).
그래픽카드는 쓰지 않는다 (CPU 로 푼다). 엔진은 처음 마우스를 올릴 때 만들고, 한동안 쓰지 않으면 파일을 닫는다.

일은 따로 둔 스레드 하나가 차례로 한다. 마우스가 움직이는 동안 밀린 요청은 버리고 마지막 것만 만든다.
"""
from __future__ import annotations

import threading
from pathlib import Path

import mpv
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

RELEASE_SECONDS = 20.0      # 이만큼 쓰지 않으면 파일을 닫아 메모리를 돌려준다
LOAD_TIMEOUT = 8.0
SEEK_TIMEOUT = 3.0

_FORMATS = {"bgr0": QImage.Format_RGB32, "bgra": QImage.Format_ARGB32, "rgba": QImage.Format_RGBA8888}


def to_image(shot) -> QImage | None:
    """mpv 의 screenshot-raw 결과를 QImage 로 바꾼다."""
    if not isinstance(shot, dict) or not shot.get("data"):
        return None
    kind = _FORMATS.get(shot.get("format"))
    if kind is None:
        return None
    data = bytes(shot["data"])
    return QImage(data, shot["w"], shot["h"], shot["stride"], kind).copy()      # copy: data 가 사라져도 남게


class Thumbnailer(QObject):
    ready = Signal(str, float, QImage)      # 파일, 물어본 자리(초), 그 자리의 화면

    def __init__(self, parent=None):
        super().__init__(parent)
        self.log: list[str] = []
        self._cond = threading.Condition()
        self._job: tuple[str, float, int] | None = None     # 다음에 만들 것: (파일, 자리, 그림의 긴 쪽 픽셀)
        self._asked: tuple[str, float, int] | None = None
        self._quit = False
        self._thread: threading.Thread | None = None
        # 아래는 일하는 스레드만 만진다
        self._player: mpv.MPV | None = None
        self._restart = threading.Event()                   # 탐색이 끝나 새 화면이 준비됨
        self._loaded: tuple[str, int] | None = None
        self._failed: str | None = None

    # ---- 화면 스레드에서 부르는 것 ------------------------------------------------

    def request(self, path: Path | str, seconds: float, box: int) -> None:
        """path 의 seconds 자리 화면을 부탁한다. 다 되면 ready 가 나온다. box: 그림의 긴 쪽 길이 (픽셀)."""
        job = (str(path), round(max(0.0, float(seconds)), 1), max(16, int(box)))
        with self._cond:
            if job == self._asked or self._quit:
                return
            self._asked = self._job = job
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="thumbnails", daemon=True)
                self._thread.start()
            self._cond.notify()

    def cancel(self) -> None:
        """아직 만들지 않은 요청을 버린다 (다른 파일을 열 때)."""
        with self._cond:
            self._job = self._asked = None

    def shutdown(self) -> None:
        with self._cond:
            self._quit = True
            self._job = None
            self._cond.notify()
        self._restart.set()
        if self._thread is not None:
            self._thread.join(3.0)

    # ---- 일하는 스레드 ----------------------------------------------------------

    def _run(self) -> None:
        while True:
            with self._cond:
                if self._job is None and not self._quit:
                    self._cond.wait(RELEASE_SECONDS if self._loaded or self._failed else None)
                if self._quit:
                    break
                job, self._job = self._job, None
            try:
                if job is None:
                    self._unload()      # 한동안 쓰지 않았다
                else:
                    self._serve(*job)
            except Exception as exc:    # 엔진이 낸 오류. 미리보기만 못 만들 뿐이다
                self._note(f"{type(exc).__name__}: {exc}")
                self._loaded = None
        if self._player is not None:
            self._player.terminate()
            self._player = None

    def _note(self, message: str) -> None:
        self.log.append(message)
        del self.log[:-50]

    def _engine(self) -> mpv.MPV:
        if self._player is None:
            player = mpv.MPV(
                config=False, idle="yes", pause=True, keep_open="always",
                vo="null", ao="null", aid="no", sid="no", audio_display="no",
                osc=False, osd_level=0, input_default_bindings=False, load_scripts=False, ytdl=False,
                sub_auto="no", audio_file_auto="no", resume_playback=False,
                hr_seek="no",                   # 키프레임으로만 간다: 한 장만 풀면 된다
                hwdec="no",                     # 그래픽카드 메모리를 더 쓰지 않는다
                vd_lavc_threads=2, vd_lavc_fast=True, vd_lavc_skiploopfilter="all",
                demuxer_readahead_secs=0, demuxer_max_bytes="1MiB",
                sws_scaler="fast-bilinear", deinterlace="no",
                loglevel="error", log_handler=lambda level, part, text: self._note(f"[{level}] {part}: {text.strip()}"),
            )
            player.event_callback("playback-restart")(lambda _event: self._restart.set())
            self._player = player
        return self._player

    def _unload(self) -> None:
        if self._player is not None and self._loaded is not None:
            self._player.command("stop")
        self._loaded = self._failed = None

    def _load(self, player: mpv.MPV, path: str, box: int) -> bool:
        self._loaded = None
        try:    # 풀어낸 화면을 엔진 안에서 바로 줄인다 (4K 를 그대로 받아 오면 한 장에 33MB 다)
            player["vf"] = f"lavfi=[scale=w={box}:h={box}:force_original_aspect_ratio=decrease:flags=fast_bilinear]"
        except Exception as exc:
            self._note(f"줄이는 필터를 쓰지 못함: {exc}")
            player["vf"] = ""
        self._restart.clear()
        player.loadfile(path, "replace")
        opened = self._restart.wait(LOAD_TIMEOUT)
        if self._quit:
            return False
        if not opened:      # 같은 파일을 마우스가 움직일 때마다 다시 열어 보지 않게 적어 둔다 (한동안 쉬면 지운다)
            self._failed = path
            self._note(f"열지 못함: {path}")
            return False
        self._loaded = (path, box)
        return True

    def _serve(self, path: str, seconds: float, box: int) -> None:
        if path == self._failed:
            return
        player = self._engine()
        if self._loaded != (path, box) and not self._load(player, path, box):
            return
        self._restart.clear()
        player.command("seek", f"{seconds:.3f}", "absolute+keyframes")
        if not self._restart.wait(SEEK_TIMEOUT) or self._quit:     # 엔진은 첫 화면을 내보낸 뒤에야 탐색이 끝났다고 알린다
            return
        image = to_image(player.command("screenshot-raw", "video"))
        if image is not None:
            self.ready.emit(path, seconds, image)
