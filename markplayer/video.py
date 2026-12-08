"""영상을 그리는 위젯. 재생은 mpv 엔진이 하고, 이 위젯은 마우스와 '표시'를 맡는다.

mpv 는 이 위젯 안에 자기 창을 하나 만들어 영상을 그린다. 그 창이 마우스를 가져가지 않게
입력을 꺼 두고(EnableWindow), 클릭과 드래그는 이 위젯이 받는다. 표시(사각형)는 mpv 의
OSD 위에 그리므로 영상과 한 화면에 합쳐져 나온다.

파일뿐 아니라 인터넷 주소도 연다. 영상 파일의 주소는 엔진이 바로 연다. 영상이 든 페이지를 여는 차례는 메인 창이
정한다 (web.py 참고). 엔진 안의 ytdl_hook(yt-dlp 를 실행해 영상 주소를 알아낸다)은 load(ytdl=True) 로 부를 때만 돈다.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes
from pathlib import Path

import mpv
from PIL import Image
from PySide6.QtCore import QPointF, Qt, QTimer, Signal
from PySide6.QtWidgets import QWidget

from . import web
from .geometry import OsdDims, Rect, norm_to_osd, norm_to_pixels, rect_to_norm
from .settings import data_dir

MARK_OVERLAY_ID = 1
HINT_OVERLAY_ID = 2
DRAG_THRESHOLD = 8      # 이만큼 움직여야 드래그로 본다 (픽셀)
MIN_MARK_PIXELS = 12    # 이보다 작은 표시는 실수로 보고 버린다 (영상 픽셀)
HINT_TEXT = "영상 파일을 여기에 끌어다 놓으세요\n우클릭하면 메뉴가 나옵니다"
FAIL_CHECK_MS = 150     # 엔진이 '열지 못했다'고 알린 뒤 이만큼 있다가 정말 멈췄는지 본다 (재생 목록이면 다음 것으로 넘어간다)

# '가벼운 화면 처리'에서 바꾸는 값들 (mpv 의 fast 프로필과 같다). 끄면 처음 값으로 되돌린다.
LIGHT_RENDER = {
    "scale": "bilinear", "dscale": "bilinear", "dither": "no", "correct-downscaling": False,
    "linear-downscaling": False, "sigmoid-upscaling": False, "hdr-compute-peak": "no",
}

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_user32.FindWindowExW.restype = wintypes.HWND
_user32.FindWindowExW.argtypes = [wintypes.HWND, wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR]
_user32.IsWindowEnabled.argtypes = [wintypes.HWND]
_user32.EnableWindow.argtypes = [wintypes.HWND, wintypes.BOOL]


class _PowerStatus(ctypes.Structure):
    _fields_ = [("ac_line", ctypes.c_ubyte), ("battery_flag", ctypes.c_ubyte), ("battery_percent", ctypes.c_ubyte),
                ("saver", ctypes.c_ubyte), ("lifetime", wintypes.DWORD), ("full_lifetime", wintypes.DWORD)]


def ass_text(text: str) -> str:
    """화면에 그릴 글(ASS)로 바꾼다. 주소나 경로에 든 \\ 와 { } 가 꾸밈 명령으로 읽히지 않게 한다."""
    text = text.replace("\\", "\\\ufeff").replace("{", "\\{").replace("}", "\\}")
    return "\\N".join(line.strip() for line in text.splitlines())


def on_battery() -> bool:
    """노트북을 전원 없이 배터리로 쓰는 중인지. 알 수 없으면 False (데스크톱 포함)."""
    status = _PowerStatus()
    try:
        ok = _kernel32.GetSystemPowerStatus(ctypes.byref(status))
    except Exception:
        return False
    return bool(ok) and status.ac_line == 0


def sync_mode(display_sync: bool, battery: bool) -> str:
    """프레임을 무엇에 맞춰 내보낼지.

    display-resample: 모니터의 화면 갱신에 맞춘다. 프레임마다 화면에 머무는 시간이 똑같아진다. 대신 화면 갱신마다
        (120Hz 면 초당 120번) 다시 그리므로 그래픽카드가 쉬지 못한다 (4K 에서 3W, CPU 코어의 3~4% 쯤 더 든다).
    audio: 소리 시계에 맞춘다. 덜 쓰지만, 영상과 모니터의 박자가 어긋나는 구간(24프레임 영상이면 40초쯤마다)에서
        갱신 한 번만큼 빠르거나 늦게 나가는 프레임이 섞인다.
    배터리로 쓸 때는 설정이 켜져 있어도 audio 로 둔다.
    """
    return "display-resample" if display_sync and not battery else "audio"


class VideoWidget(QWidget):
    positionChanged = Signal(float)
    durationChanged = Signal(float)
    pauseChanged = Signal(bool)
    volumeChanged = Signal(float)
    muteChanged = Signal(bool)
    speedChanged = Signal(float)
    eofChanged = Signal(bool)
    tracksChanged = Signal()
    fileLoaded = Signal()
    loadFailed = Signal(str)     # 열지 못함 (이유)
    titleChanged = Signal(str)   # 영상의 제목 (인터넷 영상은 열린 뒤에야 안다)
    bufferingChanged = Signal(bool)     # 인터넷 영상을 받아 오느라 잠시 멈춤
    clicked = Signal()
    doubleClicked = Signal()
    wheelStep = Signal(int)
    mouseActivity = Signal()
    markMade = Signal()          # 드래그가 끝나 표시가 생김
    markCleared = Signal()
    _dimsChanged = Signal()
    _endedWithError = Signal(int)       # 몇 번째로 연 것이 실패했는지

    def __init__(self, settings, watch_dir: Path, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_DontCreateNativeAncestors)
        self.setAttribute(Qt.WA_NativeWindow)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 180)

        self.settings = settings
        self.mark: Rect | None = None            # 영상 기준 0~1 비율
        self.mark_frame: Image.Image | None = None
        self.mark_enabled = False                # 표시를 받아 쓰는 확장 기능이 있을 때만 드래그로 표시를 만든다
        self.log: list[str] = []
        self._hint = True                        # 아무것도 열지 않았을 때의 안내 글
        self._notice: str | None = None          # 화면 가운데에 띄워 둔 글 (여는 중, 열지 못함)
        self._opening = False                    # 열어 달라고 했고 아직 결과를 모른다
        self._load_count = 0                     # 지금까지 연 횟수 (늦게 온 실패 알림을 가려낸다)
        self._load_errors: list[tuple[str, str]] = []      # 여는 동안 엔진이 낸 오류 (어디서, 글)
        self._network_ready = False
        self.ytdlp = web.find_ytdlp()            # load(ytdl=True) 일 때 엔진이 실행하는 프로그램. 없으면 None (없어도 된다)
        self._cursor_hidden = False
        self._press: QPointF | None = None
        self._dragging = False
        self._loaded = False
        self._last_pos = -10.0
        self._last_pos_emit = 0.0

        # exclude 에 모든 주소를 넣어 둔다: 엔진이 주소를 못 열었을 때 제멋대로 yt-dlp 를 돌리지 않고, ytdl:// 로 부를 때만 돈다
        hook = {"ytdl_hook-exclude": "."}
        if self.ytdlp:
            hook["ytdl_hook-ytdl_path"] = self.ytdlp
        self.player = mpv.MPV(
            wid=str(int(self.winId())),
            config=False,
            idle="yes",
            force_window="yes",
            keep_open="yes",
            input_default_bindings=False,
            input_vo_keyboard=False,
            input_cursor=False,
            cursor_autohide="no",
            osc=False,
            osd_bar=False,
            hwdec="auto-safe" if settings["hwdec"] else "no",
            video_sync=sync_mode(settings["display_sync"], on_battery()),   # 영상 속도를 1% 넘게 바꿔야 하면 엔진이 맞추지 않는다
            deinterlace="auto" if settings["deinterlace"] else "no",
            sub_auto="no",
            audio_file_auto="no",
            sub_codepage=settings["sub_codepage"],
            slang="ko,kor,ko-KR,en,eng",
            subs_fallback="yes",        # 언어 표시가 없는 내장 자막도 하나뿐이면 켠다 (기본값은 '기본' 표시된 것만)
            sub_font="Malgun Gothic",
            osd_font="Malgun Gothic",
            osd_font_size=32,
            sub_scale=float(settings["sub_scale"]),
            sub_pos=int(settings["sub_pos"]),
            volume_max=130,
            volume=float(settings["volume"]),
            mute=bool(settings["mute"]),
            save_position_on_quit=True,
            watch_later_dir=str(watch_dir),
            watch_later_options="start",
            ytdl=True,
            ytdl_format=web.ytdl_format(settings["web_quality"]),
            loglevel="warn",
            log_handler=self._on_log,
            script_opts=web.script_opts(hook),
        )
        self._quality_render = {name: self.get(name) for name in LIGHT_RENDER}
        if settings["light_render"]:
            self._apply_render(light=True)
        self._observe()
        self._dimsChanged.connect(self._render_overlays)
        self._endedWithError.connect(lambda count: QTimer.singleShot(FAIL_CHECK_MS, lambda: self._check_failed(count)))
        self.pauseChanged.connect(self._on_pause_changed)

        # mpv 가 창을 다시 만들 수도 있으므로 주기적으로 입력을 꺼 둔다.
        self._passthrough = QTimer(self, interval=1000, timeout=self._ensure_passthrough)
        self._passthrough.start()
        QTimer.singleShot(0, self._ensure_passthrough)

    # ---- mpv 연결 ------------------------------------------------------------

    def _observe(self) -> None:
        p = self.player
        p.observe_property("time-pos", self._on_time)
        p.observe_property("duration", lambda _n, v: self.durationChanged.emit(float(v or 0)))
        p.observe_property("pause", lambda _n, v: self.pauseChanged.emit(bool(v)))
        p.observe_property("volume", lambda _n, v: self.volumeChanged.emit(float(v or 0)))
        p.observe_property("mute", lambda _n, v: self.muteChanged.emit(bool(v)))
        p.observe_property("speed", lambda _n, v: self.speedChanged.emit(float(v or 1.0)))
        p.observe_property("eof-reached", lambda _n, v: self.eofChanged.emit(bool(v)))
        p.observe_property("track-list", lambda _n, _v: self.tracksChanged.emit())
        p.observe_property("osd-dimensions", lambda _n, _v: self._dimsChanged.emit())
        p.observe_property("media-title", lambda _n, v: self.titleChanged.emit(str(v or "")))
        p.observe_property("paused-for-cache", lambda _n, v: self.bufferingChanged.emit(bool(v)))

        @p.event_callback("file-loaded")
        def _loaded(_event):
            self._loaded = True
            self._opening = False
            self.fileLoaded.emit()

        @p.event_callback("end-file")
        def _ended(event):      # 엔진의 스레드에서 불린다. event 는 이 함수 안에서만 읽을 수 있다
            if event.data.reason == mpv.MpvEventEndFile.ERROR:
                self._endedWithError.emit(self._load_count)

    def _on_time(self, _name, value) -> None:
        if value is None:
            return
        now = time.monotonic()
        if now - self._last_pos_emit >= 0.1 or abs(value - self._last_pos) > 1.0:
            self._last_pos_emit, self._last_pos = now, value
            self.positionChanged.emit(float(value))

    def _on_log(self, level: str, component: str, message: str) -> None:
        self.log.append(f"[{level}] {component}: {message.strip()}")
        del self.log[:-200]
        if self._opening and level in ("error", "fatal"):
            self._load_errors.append((component, message.strip()))

    def _check_failed(self, count: int) -> None:
        """여는 데 실패했는지 확인하고 알린다. 엔진이 다음 것으로 넘어갔거나 그사이 다른 것을 열었으면 아무 일도 없다."""
        if count == self._load_count and self._opening and not self._loaded and bool(self.get("idle-active", False)):
            self._opening = False
            self.loadFailed.emit(self._failure_reason())

    def _failure_reason(self) -> str:
        errors = [(part, text) for part, text in self._load_errors if text]
        for part, text in errors:
            if part == "ytdl_hook" and "ERROR:" in text:        # yt-dlp 가 알려 준 이유
                reason = text.split("ERROR:", 1)[1].strip()
                if reason.startswith("Unsupported URL"):
                    return "yt-dlp 가 모르는 페이지입니다"
                return reason[:200]
        if any(part == "ytdl_hook" and "not found" in text for part, text in errors):
            return "yt-dlp 를 실행하지 못했습니다"
        if any("certificate" in text.lower() for _part, text in errors):
            return "사이트의 인증서를 확인하지 못했습니다"
        for part, text in errors:
            if "HTTP error" in text or part == "cplayer":
                return text[:200]
        return errors[-1][1][:200] if errors else ""

    def _ensure_passthrough(self) -> None:
        parent = int(self.winId())
        child = _user32.FindWindowExW(parent, None, None, None)
        while child:
            if _user32.IsWindowEnabled(child):
                _user32.EnableWindow(child, False)
            child = _user32.FindWindowExW(parent, child, None, None)

    def get(self, name: str, default=None):
        """mpv 속성을 읽는다. 지금 값이 없으면 default."""
        try:
            value = getattr(self.player, name.replace("-", "_"))
        except Exception:
            return default
        return default if value is None else value

    def command(self, *args, **kwargs):
        try:
            return self.player.command(*args, **kwargs)
        except Exception as exc:  # 재생 중이 아닐 때의 명령 실패 등
            self.log.append(f"[command] {args[:1]}: {exc}")
            return None

    def _set(self, name: str, value) -> bool:
        try:
            self.player[name] = value
        except Exception as exc:
            self.log.append(f"[option] {name}={value}: {exc}")
            return False
        return True

    def _apply_render(self, light: bool) -> None:
        for name, value in (LIGHT_RENDER if light else self._quality_render).items():
            if value is not None:
                self._set(name, value)

    def apply_playback_settings(self) -> None:
        """설정에서 바꾼 재생 방식을 지금 재생 중인 영상에도 적용한다."""
        self._set("hwdec", "auto-safe" if self.settings["hwdec"] else "no")
        self._set("video-sync", sync_mode(self.settings["display_sync"], on_battery()))
        self._set("deinterlace", "auto" if self.settings["deinterlace"] else "no")
        self._apply_render(bool(self.settings["light_render"]))

    def _save_position(self) -> None:
        """이어 보기 위치를 적어 둔다. 처음이나 끝 근처에서 닫았으면 다음에는 처음부터 본다."""
        if not self._loaded:
            return
        position = float(self.get("time-pos", 0.0))
        duration = float(self.get("duration", 0.0))
        near_end = bool(self.get("eof-reached", False)) or (duration > 0 and position > duration - 10)
        if position < 5 or near_end:
            self.command("delete-watch-later-config")
        else:
            self.command("write-watch-later-config")

    def shutdown(self) -> None:
        self._passthrough.stop()
        self._save_position()
        self.player.terminate()

    # ---- 재생 ----------------------------------------------------------------

    def load(self, source: Path | str, headers: dict | None = None, title: str = "", ytdl: bool = False) -> None:
        """파일(Path)이나 인터넷 주소(str)를 연다. 열리면 fileLoaded, 못 열면 loadFailed 가 나온다.

        headers, title: 페이지에서 직접 찾아낸 영상 주소를 열 때, 그 주소를 받는 데 필요한 헤더와 영상의 제목.
        ytdl: 주소가 영상이 든 페이지이고, yt-dlp 를 실행해 영상 주소를 알아내게 한다.
        """
        self.clear_mark()
        self._save_position()
        self._loaded = False
        self._hint = False
        self._notice = None
        self._render_hint()
        self._set("video-sync", sync_mode(self.settings["display_sync"], on_battery()))    # 그사이 전원을 뽑았을 수 있다
        if isinstance(source, str):
            self._prepare_network()
        # 아래 값은 이번에 여는 것에만 쓴다. 열 때마다 다시 정하므로 앞의 것이 남지 않는다
        sent = {str(key).lower(): str(value) for key, value in (headers or {}).items()}
        self._set("user-agent", sent.pop("user-agent", "") or web.USER_AGENT)
        self._set("referrer", sent.pop("referer", ""))
        self._set("http-header-fields", [f"{key}: {value}" for key, value in sent.items()])
        self._set("force-media-title", title)
        self._load_errors = []
        self._load_count += 1
        self._opening = True
        self.player.loadfile(f"ytdl://{source}" if ytdl else str(source), "replace")
        self.player.pause = False

    def stop(self) -> None:
        """보던 것을 닫는다 (아무것도 열지 않은 상태로)."""
        self.clear_mark()
        self._save_position()
        self._loaded = False
        self._opening = False
        self._load_count += 1
        self.command("stop")

    def _prepare_network(self) -> None:
        """인터넷 주소를 처음 열 때 한 번: https 를 확인할 인증서 묶음을 엔진에 알려 준다 (web.ca_bundle 의 설명)."""
        if self._network_ready:
            return
        self._network_ready = True
        bundle = web.ca_bundle(data_dir())
        if bundle:
            self._set("tls-ca-file", bundle)

    def set_web_quality(self, quality) -> None:
        """인터넷 영상의 화질. 다음에 여는 주소부터 쓰인다."""
        self._set("ytdl-format", web.ytdl_format(quality))

    def set_notice(self, text: str | None) -> None:
        """화면 가운데에 흐린 글을 띄워 둔다 (여는 중, 열지 못함). None 이면 지운다. 다른 것을 열면 지워진다."""
        self._notice = text or None
        self._render_hint()

    @property
    def loaded(self) -> bool:
        return self._loaded

    def has_video(self) -> bool:
        return self._loaded and bool(self.get("dwidth"))

    def display_size(self) -> tuple[int, int] | None:
        """영상이 화면에 나가는 크기 (화면 비율과 회전을 맞춘 뒤). 영상이 없거나 음악 파일의 표지 그림이면 None."""
        track = self.get("current-tracks/video")    # 음악 파일에서는 없다 (dwidth 는 빈 창의 크기가 나온다)
        if not self._loaded or not isinstance(track, dict) or track.get("albumart") or track.get("image"):
            return None
        width, height = self.get("dwidth"), self.get("dheight")
        if not width or not height:
            return None
        if int(self.get("video-out-params/rotate", 0)) % 180 == 90:     # 세워 찍은 영상: 화면에는 돌려서 나간다
            width, height = height, width
        return int(width), int(height)

    def toggle_pause(self) -> None:
        if not self._loaded:
            return
        if self.get("eof-reached", False):
            self.command("seek", "0", "absolute")
            self.player.pause = False
        else:
            self.player.pause = not self.player.pause

    def seek_relative(self, seconds: float) -> None:
        if self._loaded:
            self.clear_mark()
            self.command("seek", str(seconds), "relative+exact")

    def seek_absolute(self, seconds: float, exact: bool = True) -> None:
        if self._loaded:
            self.clear_mark()
            self.command("seek", f"{max(0.0, seconds):.3f}", "absolute+exact" if exact else "absolute+keyframes")

    def frame_step(self, forward: bool = True) -> None:
        if self._loaded:
            self.clear_mark()
            self.command("frame-step" if forward else "frame-back-step")

    def show_text(self, text: str, ms: int = 1500) -> None:
        self.command("show-text", text, str(ms))

    def tracks(self, kind: str) -> list[dict]:
        return [t for t in self.get("track-list", []) if t.get("type") == kind]

    def add_subtitle(self, path: Path, title: str = "", lang: str = "", select: bool = False) -> None:
        args = ["sub-add", str(path), "select" if select else "auto"]
        if title or lang:
            args.append(title or path.name)
        if lang:
            args.append(lang)
        self.command(*args)

    # ---- 화면 가져오기 -------------------------------------------------------

    def dims(self) -> OsdDims | None:
        return OsdDims.from_mpv(self.get("osd-dimensions"))

    def current_frame(self) -> Image.Image | None:
        """지금 화면을 원본 크기로 가져온다 (자막과 표시는 빠진다)."""
        if not self.has_video():
            return None
        res = self.command("screenshot-raw", "video")
        if not isinstance(res, dict) or not res.get("data"):
            return None
        raw = {"bgr0": "BGRX", "bgra": "BGRA", "rgba": "RGBA"}.get(res.get("format"))
        if raw is None:
            return None
        mode = "RGB" if raw == "BGRX" else "RGBA"
        image = Image.frombuffer(mode, (res["w"], res["h"]), bytes(res["data"]), "raw", raw, res["stride"], 1)
        return image.convert("RGB")

    # ---- 표시 ----------------------------------------------------------------

    def clear_mark(self) -> None:
        had = self.mark is not None
        self.mark = None
        self.mark_frame = None
        self._dragging = False
        self._render_mark()
        if had:
            self.markCleared.emit()

    def set_mark(self, rect: Rect) -> bool:
        """비율 사각형으로 표시를 만든다 (드래그가 끝났을 때와 같은 동작)."""
        frame = self.current_frame()
        if frame is None:
            self.clear_mark()
            return False
        left, top, right, bottom = norm_to_pixels(rect, frame.width, frame.height)
        if right - left < MIN_MARK_PIXELS or bottom - top < MIN_MARK_PIXELS:
            self.clear_mark()
            return False
        self.mark, self.mark_frame = rect, frame
        self._render_mark()
        self.markMade.emit()
        return True

    def _render_overlays(self) -> None:
        self._render_mark()
        self._render_hint()

    def _render_hint(self) -> None:
        dims = self.dims()
        text = self._notice or (HINT_TEXT if self._hint else None)
        if text is None or dims is None:
            self.command("osd-overlay", id=HINT_OVERLAY_ID, format="none", data="")
            return
        size = max(14, round(min(dims.w, dims.h) / 30))
        color = "707070" if self._notice else "505050"      # 알리는 글은 안내 글보다 조금 밝게
        data = f"{{\\an5\\fnMalgun Gothic\\fs{size}\\bord0\\shad0\\1c&H{color}&}}{ass_text(text)}"
        self.command("osd-overlay", id=HINT_OVERLAY_ID, format="ass-events", data=data,
                     res_x=dims.w, res_y=dims.h, z=0, hidden=False)

    def _render_mark(self) -> None:
        dims = self.dims()
        if self.mark is None or dims is None:
            self.command("osd-overlay", id=MARK_OVERLAY_ID, format="none", data="")
            return
        x1, y1, x2, y2 = norm_to_osd(self.mark, dims)
        w, h = dims.w, dims.h
        # 바깥은 어둡게, 안은 그대로 (안쪽 사각형을 반대 방향으로 그려 구멍을 낸다)
        dimmer = (
            "{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H000000&\\1a&H90&\\p1}"
            f"m 0 0 l {w} 0 {w} {h} 0 {h} m {x1} {y1} l {x1} {y2} {x2} {y2} {x2} {y1}{{\\p0}}"
        )
        frame = (
            "{\\an7\\pos(0,0)\\bord2\\shad0\\1a&HFF&\\3c&H00E5FF&\\p1}"
            f"m {x1} {y1} l {x2} {y1} {x2} {y2} {x1} {y2}{{\\p0}}"
        )
        self.command("osd-overlay", id=MARK_OVERLAY_ID, format="ass-events", data=f"{dimmer}\n{frame}",
                     res_x=w, res_y=h, z=0, hidden=False)

    def _drag_rect(self, a: QPointF, b: QPointF) -> Rect | None:
        dims = self.dims()
        if dims is None:
            return None
        sx, sy = dims.w / max(1, self.width()), dims.h / max(1, self.height())
        return rect_to_norm(a.x() * sx, a.y() * sy, b.x() * sx, b.y() * sy, dims)

    def _on_pause_changed(self, paused: bool) -> None:
        if not paused:
            self.clear_mark()
        self.update_cursor()

    def set_mark_enabled(self, enabled: bool) -> None:
        self.mark_enabled = bool(enabled)
        if not enabled:
            self.clear_mark()
        self.update_cursor()

    def update_cursor(self, hidden: bool | None = None) -> None:
        """커서 모양을 정한다: 숨김(재생 중 가만히 둘 때), 십자(멈춰서 표시할 수 있을 때), 보통."""
        if hidden is not None:
            self._cursor_hidden = hidden
        if self._cursor_hidden:
            shape = Qt.BlankCursor
        elif self.mark_enabled and self.has_video() and bool(self.get("pause", False)):
            shape = Qt.CrossCursor
        else:
            shape = Qt.ArrowCursor
        if self.cursor().shape() != shape:
            self.setCursor(shape)

    # ---- 마우스 --------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        self.setFocus()
        if event.button() == Qt.LeftButton:
            self._press = event.position()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        self.mouseActivity.emit()
        if self._press is not None and event.buttons() & Qt.LeftButton:
            if not self._dragging and (event.position() - self._press).manhattanLength() >= DRAG_THRESHOLD:
                if self.mark_enabled and self.has_video():
                    self._dragging = True
                    if not self.player.pause:
                        self.player.pause = True
            if self._dragging:
                self.mark = self._drag_rect(self._press, event.position())
                self.mark_frame = None
                self._render_mark()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.LeftButton or self._press is None:
            return
        press, self._press = self._press, None
        if self._dragging:
            self._dragging = False
            rect = self._drag_rect(press, event.position())
            if rect is None or not self.set_mark(rect):
                self.clear_mark()
        elif self.mark is not None:
            self.clear_mark()          # 표시가 있을 때의 클릭은 표시만 지운다
        else:
            self.clicked.emit()

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._press = None
            self.doubleClicked.emit()

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y()
        if delta:
            self.wheelStep.emit(1 if delta > 0 else -1)
