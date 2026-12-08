"""실제 창을 띄워 재생, 자막, 드래그 표시, AI 패널까지 확인하는 시험.

    .venv\\Scripts\\python.exe tests\\smoke_gui.py <sample.mp4> <결과 폴더> [--real claude|codex] [--model 이름]

영상은 tests/make_sample.py 로 만든 것이어야 한다 (오른쪽 위가 초록 구역, 옆에 한/영 SMI).
실제 마우스는 건드리지 않고 Qt 이벤트를 직접 보낸다. --real 을 주면 설치된 CLI 로 진짜 질문을 한 번 보낸다
(구독 사용량이 조금 든다). 주지 않으면 가짜 AI 로 패널 동작만 확인한다.
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("video")
parser.add_argument("out")
parser.add_argument("--real", choices=["claude", "codex"])
parser.add_argument("--model", default="")
parser.add_argument("--hold", type=float, default=0.0)
opts = parser.parse_args()

out = Path(opts.out).resolve()
out.mkdir(parents=True, exist_ok=True)
os.environ["MARKPLAYER_DATA"] = str(out / "data")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from markplayer.builtin.ai import llm  # noqa: E402
from markplayer.app import apply_theme  # noqa: E402
from markplayer.geometry import norm_to_osd  # noqa: E402
from markplayer.settings import Settings  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not ok:
        failures.append(name)


class FakeProvider(llm.Provider):
    key, label, exe, plan, login_command = "fake", "가짜 AI", "fake", "시험", "echo"
    calls = []

    @classmethod
    def find(cls):
        return "fake"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._talking = False

    def has_conversation(self):
        return self._talking

    def reset(self):
        self._talking = False

    def ask(self, prompt, images, model, effort, workdir):
        FakeProvider.calls.append({"prompt": prompt, "images": [str(i) for i in images], "effort": effort})
        self._busy = True
        self._talking = True
        self._blocks = ["**가짜 답** "]
        self.status.emit("웹 검색 중: 시험")
        QTimer.singleShot(120, lambda: (self._blocks.__setitem__(0, "**가짜 답** 입니다. [출처](https://example.com)"),
                                        self.text.emit(self._current_text())))
        QTimer.singleShot(260, lambda: self._finish(self._current_text(), "ok"))


if not opts.real:
    llm.PROVIDERS.clear()
    llm.PROVIDERS["fake"] = FakeProvider

from markplayer.mainwindow import MainWindow  # noqa: E402

# ---- 시험용 확장 기능: 사용자가 넣은 것처럼 데이터 폴더의 plugins 에 만들어 둔다 ----
PLUGINS = {
    "probe": ('{"id": "probe", "name": "시험", "version": "0.1", "api": 1}', """
from markplayer.plugin_api import Plugin as Base

seen = []


class Plugin(Base):
    def activate(self, api):
        self.api = api
        self.action = api.add_action("시험 항목", lambda: seen.append("action"), shortcut="Ctrl+Shift+P", menu="시험")
        self.clash = api.add_action("겹치는 단축키", lambda: None, shortcut="Space", menu="시험")
        self.button = api.add_control_button("T", "시험 버튼", lambda: seen.append("button"))
        api.on("file-loaded", lambda path: seen.append(("file-loaded", path.name)))
        api.on("pause", self.on_pause)
        api.on("pause", lambda paused: seen.append(("pause-after-error", paused)))
        api.on("mark-made", lambda rect: seen.append("mark-made"))
        api.on("fullscreen", lambda on: seen.append(("fullscreen", on)))
        api.settings.set_defaults({"runs": 0})
        api.settings["runs"] += 1
        self.raised = 0

    def on_pause(self, paused):
        if self.raised < 2:
            self.raised += 1
            raise RuntimeError("일부러 낸 오류")

    def deactivate(self):
        seen.append("deactivate")
"""),
    "noisy": ('{"id": "noisy", "name": "오류만 내는 것", "api": 1}', """
from markplayer.plugin_api import Plugin as Base


class Plugin(Base):
    def activate(self, api):
        api.add_action("시끄러운 항목", lambda: None, menu="시끄러움")
        api.on("position", self.fail)

    def fail(self, seconds):
        raise ValueError("재생 위치를 받을 때마다 나는 오류")
"""),
    "broken": ('{"id": "broken", "name": "켜지지 않는 것", "api": 1}', """
from markplayer.plugin_api import Plugin as Base


class Plugin(Base):
    def activate(self, api):
        api.add_action("남으면 안 되는 항목", lambda: None, shortcut="Ctrl+Shift+B", menu="깨짐")
        raise RuntimeError("켜다가 실패")
"""),
    "idle": ('{"id": "idle", "name": "켜지 않은 것", "api": 1}', """
from markplayer.plugin_api import Plugin as Base


class Plugin(Base):
    def activate(self, api):
        pass
"""),
    "newer": ('{"id": "newer", "name": "새 버전용", "api": 99}', "raise SystemExit('실행되면 안 된다')"),
}
plugin_dir = out / "data" / "plugins"
import shutil  # noqa: E402

shutil.rmtree(plugin_dir, ignore_errors=True)
shutil.copytree(Path(__file__).resolve().parent.parent / "examples" / "plugins" / "screenshot", plugin_dir / "screenshot",
                ignore=shutil.ignore_patterns("__pycache__"))       # 저장소에 든 예제도 사용자가 넣은 것처럼 시험한다
for name, (manifest, code) in PLUGINS.items():
    (plugin_dir / name).mkdir(parents=True, exist_ok=True)
    (plugin_dir / name / "plugin.json").write_text(manifest, encoding="utf-8")
    (plugin_dir / name / "__init__.py").write_text(code, encoding="utf-8")

app = QApplication(sys.argv)
apply_theme(app)
settings = Settings.load()
for name in ("probe", "noisy", "broken", "newer"):        # idle 은 켜지 않는다: 넣기만 한 확장 기능은 실행되지 않아야 한다
    settings["plugins"][name] = {"enabled": True}
settings["plugins"]["screenshot"] = {"enabled": True, "data": {"folder": str(out / "shots")}}
if opts.real:
    settings["plugins"]["ai"] = {"data": {"provider": opts.real, "model": {opts.real: opts.model}}}
win = MainWindow(settings)
win.resize(1120, 700)
win.show()
video = win.video
ai_plugin = win.plugins.instance("ai")
ai = ai_plugin.panel
plugin_log = out / "data" / "plugins.log"


def wait(condition, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


def pump(seconds):
    wait(lambda: False, seconds)


def mouse(kind, pos, button=Qt.LeftButton, buttons=Qt.LeftButton):
    point = QPointF(*pos)
    event = QMouseEvent(kind, point, video.mapToGlobal(point), button, buttons, Qt.NoModifier)
    QApplication.sendEvent(video, event)


def click(pos):
    mouse(QEvent.MouseButtonPress, pos)
    mouse(QEvent.MouseButtonRelease, pos, buttons=Qt.NoButton)


# ---- 재생과 자막 ----
win.open_paths([opts.video])
check("파일을 불러옴", wait(lambda: video.loaded and win.duration > 0), f"길이 {win.duration:.1f}초")
check("재생이 진행됨", wait(lambda: float(video.get("time-pos", 0)) > 0.3), f"위치 {video.get('time-pos', 0):.2f}초")
print("     영상 출력:", video.get("current-vo"), "/ 하드웨어 디코딩:", video.get("hwdec-current"),
      "/ 크기:", video.get("dwidth"), "x", video.get("dheight"))

# ---- 확장 기능 ----
info = {p.id: p for p in win.plugins.plugins}
probe = sys.modules.get("markplayer_ext_probe")
check("기본 확장 기능(AI)이 켜짐", info["ai"].active and info["ai"].builtin)
check("사용자가 켠 확장 기능이 켜짐", info["probe"].active and probe is not None)
check("넣기만 하고 켜지 않은 확장 기능은 실행되지 않음", not info["idle"].active and "markplayer_ext_idle" not in sys.modules)
check("더 새 버전용 확장 기능은 이유와 함께 막힘", not info["newer"].active and "더 새로운 플레이어" in info["newer"].problem
      and "markplayer_ext_newer" not in sys.modules, info["newer"].problem)
check("켜다가 실패한 확장 기능은 꺼진 채 이유가 남음", not info["broken"].active and "켜다가 실패" in info["broken"].error,
      info["broken"].error)
check("실패한 확장 기능이 등록하던 메뉴와 단축키는 치워짐", "깨짐" not in win._extension_menus
      and not win.shortcut_in_use("Ctrl+Shift+B"))
check("확장 기능의 메뉴와 버튼이 생김", "시험" in win._extension_menus and probe.Plugin is not None
      and win.controls._layout.indexOf(info["probe"].instance.button) >= 0)
check("이미 쓰는 단축키(Space)는 확장 기능에 주지 않음", info["probe"].instance.clash.shortcut().isEmpty()
      and info["probe"].instance.action.shortcut().toString() == "Ctrl+Shift+P")
info["probe"].instance.action.trigger()
check("확장 기능의 메뉴 항목이 동작함", "action" in probe.seen)
check("영상을 불러온 것을 확장 기능이 알게 됨", ("file-loaded", Path(opts.video).name) in probe.seen)
check("오류만 내는 확장 기능은 자동으로 꺼짐", wait(lambda: not info["noisy"].active, 5) and "계속" in info["noisy"].error,
      f"오류 {info['noisy'].error_count}번")
check("꺼진 확장 기능의 메뉴가 사라짐", "시끄러움" not in win._extension_menus)
check("그동안에도 재생은 계속됨", wait(lambda: float(video.get("time-pos", 0)) > 1.0, 5))
check("확장 기능의 오류가 plugins.log 에 적힘", plugin_log.is_file() and "재생 위치를 받을 때마다 나는 오류" in
      plugin_log.read_text(encoding="utf-8"))

# ---- 화면: 영상 말고는 눈에 걸리는 것이 없어야 한다 ----
check("메뉴 막대는 숨겨져 있음", not win.menuBar().isVisible())
names = [a.text() for a in win._main_menu().actions() if a.menu()]
check("우클릭 메뉴에 모든 메뉴가 들어 있음", names == ["파일", "재생", "자막", "소리", "AI", "내려받기", "시험", "화면 저장", "보기", "도움말"],
      str(names))
check("파일을 볼 때는 내려받기 버튼이 조작 막대에 없음", not win.plugins.instance("download").button.isVisible())
check("화면 색이 검정", win.palette().window().color().name() == "#000000"
      and win.controls.palette().window().color().name() == "#000000")
from PySide6.QtGui import QCursor  # noqa: E402

pointer_on_bar = win.controls.rect().contains(win.controls.mapFromGlobal(QCursor.pos()))
if pointer_on_bar or QApplication.mouseButtons() != Qt.NoButton:
    print("SKIP 조작 막대 숨김 (지금 마우스가 조작 막대 위에 있거나 눌려 있음)")
else:
    win._mouse_time = time.monotonic() - 10
    win._poll_idle()
    check("재생 중 가만히 두면 조작 막대의 내용과 커서가 숨음", win.controls.is_dimmed() and video.cursor().shape() == Qt.BlankCursor,
          f"숨김 {win.controls.is_dimmed()}, 커서 {video.cursor().shape().name}, 멈춤 {win._paused}, 끝 {win._ended}, "
          f"팝업 {QApplication.activePopupWidget()}, 대화상자 {QApplication.activeModalWidget()}, 끄는 중 {win.controls.is_dragging()}")
    height = win.controls.height()
    check("숨어도 막대의 자리는 그대로 (영상 크기가 안 바뀜)", win.controls.isVisible() and height == win.controls.height())
    win._on_mouse_activity()
    check("마우스를 움직이면 바로 다시 보임", not win.controls.is_dimmed() and video.cursor().shape() != Qt.BlankCursor)
    video.player.pause = True
    wait(lambda: win._paused, 2)
    win._mouse_time = time.monotonic() - 10
    win._poll_idle()
    check("멈춰 있을 때는 숨기지 않음", not win.controls.is_dimmed())
    video.player.pause = False
    wait(lambda: not win._paused, 2)
win.toggle_menu_bar()
check("메뉴 막대를 켤 수 있음 (Ctrl+M)", win.menuBar().isVisible())
win.toggle_menu_bar()

# ---- 재생 방식 ----
check("모니터 주사율에 맞춰 내보냄", video.get("video-sync") == "display-resample", str(video.get("video-sync")))
check("디인터레이스 자동", str(video.get("deinterlace")) == "auto", str(video.get("deinterlace")))
win.opt_sync.trigger()
check("메뉴에서 끄면 바로 바뀜", video.get("video-sync") == "audio" and settings["display_sync"] is False)
win.opt_sync.trigger()
win.opt_light.trigger()
check("가벼운 화면 처리", video.get("scale") == "bilinear" and video.get("dscale") == "bilinear")
win.opt_light.trigger()
check("원래 화면 처리로 돌아옴", video.get("scale") != "bilinear", str(video.get("scale")))
import markplayer.video as video_module  # noqa: E402

real_battery, video_module.on_battery = video_module.on_battery, lambda: True
video.apply_playback_settings()
check("배터리로 쓸 때는 주사율 맞춤을 쉼", video.get("video-sync") == "audio")
video_module.on_battery = real_battery
video.apply_playback_settings()
check("전원이 있으면 다시 맞춤", video.get("video-sync") == "display-resample" and real_battery() is False)

subs = video.tracks("sub")
check("SMI 가 언어별 자막 두 개로 들어옴", [t.get("lang") for t in subs] == ["ko", "en"],
      ", ".join(f"{t.get('title')}[{t.get('lang')}]" for t in subs))
check("한국어 자막이 먼저 선택됨", any(t.get("lang") == "ko" and t.get("selected") for t in subs))

video.player.pause = True
video.seek_absolute(1.5)
check("1.5초의 한국어 자막", wait(lambda: video.get("sub-text", "") == "첫 번째 자막\n두 번째 줄", 3),
      repr(video.get("sub-text", "")))
english = next((t["id"] for t in subs if t.get("lang") == "en"), None)
win._set_property("sid", english)
check("영어 자막으로 바꿈", wait(lambda: video.get("sub-text", "") == "First subtitle\nsecond line", 3),
      repr(video.get("sub-text", "")))
win._set_property("secondary-sid", next(t["id"] for t in subs if t.get("lang") == "ko"))
check("두 번째 자막 함께 표시", wait(lambda: "첫 번째 자막" in str(video.get("secondary-sub-text", "")), 3))
win._set_property("secondary-sid", "no")
win._set_property("sid", next(t["id"] for t in subs if t.get("lang") == "ko"))
win.change_sub_delay(0.5)
check("자막 싱크 조절", abs(float(video.get("sub-delay", 0)) - 0.5) < 1e-6)
win.change_sub_delay(None)
win.change_sub_scale(0.1)
check("자막 크기 조절", abs(float(video.get("sub-scale", 0)) - 1.1) < 1e-6)
win.change_sub_scale(-0.1)

# ---- 배속: 조작 막대의 버튼과 메뉴 ----
controls = win.controls
check("배속 버튼이 조작 막대에 있고 지금 속도를 보여 줌", controls.speed_button.text() == "1x"
      and controls._layout.indexOf(controls.speed_button) >= 0 and controls.speed_button.isVisible(), controls.speed_button.text())
win._fill_speed_menu()
choices = {a.text(): a for a in win.menu_speed.actions() if a.isCheckable()}
check("배속 메뉴에 0.25~2배가 있고 '보통'이 골라져 있음", list(choices) == ["0.25배", "0.5배", "0.75배", "보통", "1.25배", "1.5배",
                                                             "1.75배", "2배"] and choices["보통"].isChecked(), str(list(choices)))
choices["1.5배"].trigger()
check("메뉴에서 고르면 속도와 버튼이 바뀜", wait(lambda: controls.speed_button.text() == "1.5x", 2)
      and abs(float(video.get("speed", 0)) - 1.5) < 1e-6, f"{controls.speed_button.text()} / {video.get('speed')}")
win.change_speed(0.1)
win._fill_speed_menu()
chosen = [a.text() for a in win.menu_speed.actions() if a.isChecked()]
check("키로 맞춘 속도(1.6배)도 버튼과 메뉴에 나옴", wait(lambda: controls.speed_button.text() == "1.6x", 2)
      and chosen == ["직접 맞춘 속도 (1.6배)"], str(chosen))
win.change_speed(None)
check("원래 속도로 돌아옴", wait(lambda: controls.speed_button.text() == "1x", 2) and float(video.get("speed", 0)) == 1.0)

# ---- 탐색 막대 미리보기: 마우스를 올린 자리의 시간과 화면 (영상은 1.5초에 멈춰 있다) ----
preview = controls.preview


def hover(fraction):
    point = QPointF(controls.seek.x_at(fraction), controls.seek.height() / 2)
    QApplication.sendEvent(controls.seek, QMouseEvent(QEvent.MouseMove, point, controls.seek.mapToGlobal(point),
                                                      Qt.NoButton, Qt.NoButton, Qt.NoModifier))


hover(0.9)
check("탐색 막대에 마우스를 올리면 그 자리의 시간이 뜸", preview.isVisible() and preview.time.text() == "00:18", preview.time.text())
check("그 자리의 화면이 뜸", wait(preview.has_image, 8), "; ".join(win.thumbs.log[-2:]))
late = preview.picture.pixmap().toImage()
check("미리보기는 조작 막대 바로 위, 가리킨 자리에 뜸", preview.geometry().bottom() < controls.mapToGlobal(QPoint(0, 0)).y()
      and abs(preview.geometry().center().x() - controls.seek.mapToGlobal(QPoint(round(controls.seek.x_at(0.9)), 0)).x()) <= 2,
      str(preview.geometry().getRect()))
hover(0.1)
check("자리를 옮기면 시간과 화면이 바뀜", preview.time.text() == "00:02"
      and wait(lambda: preview.picture.pixmap().toImage() != late, 5), preview.time.text())
early = preview.picture.pixmap().toImage()
corner = early.pixelColor(early.width() * 3 // 4, early.height() // 4)      # 오른쪽 위는 초록 구역
check("미리보기 그림이 그 영상의 화면", abs(early.width() / early.height() - 16 / 9) < 0.02 and corner.green() > 120 and corner.red() < 110,
      f"크기 {early.width()}x{early.height()}, 오른쪽 위 색 ({corner.red()},{corner.green()},{corner.blue()})")
check("미리보기를 보는 동안 보던 자리는 그대로", abs(float(video.get("time-pos", 0)) - 1.5) < 0.05 and bool(video.get("pause")),
      f"{video.get('time-pos', 0):.2f}초")
QApplication.sendEvent(controls.seek, QEvent(QEvent.Leave))
check("마우스가 벗어나면 사라짐", not preview.isVisible())

video.seek_absolute(3.0)
wait(lambda: abs(float(video.get("time-pos", 0)) - 3.0) < 0.05, 3)
pump(0.3)

# ---- 드래그로 표시 ----
dims = video.dims()
target = (0.55, 0.10, 0.97, 0.42)                     # 초록 구역 안, 글자가 있는 자리
x1, y1, x2, y2 = norm_to_osd(target, dims)
scale = video.width() / dims.w
start, end = (x1 * scale, y1 * scale), (x2 * scale, y2 * scale)
mouse(QEvent.MouseButtonPress, start)
for step in range(1, 9):
    mouse(QEvent.MouseMove, (start[0] + (end[0] - start[0]) * step / 8, start[1] + (end[1] - start[1]) * step / 8))
check("드래그하는 동안 표시가 따라옴", video.mark is not None and video.mark_frame is None)
mouse(QEvent.MouseButtonRelease, end, buttons=Qt.NoButton)
pump(0.5)

mark = video.mark
check("표시가 생김", mark is not None and all(abs(a - b) < 0.01 for a, b in zip(mark, target)), str(mark))
check("AI 패널이 열림", ai_plugin.side.visible)
capture = ai.capture
check("표시한 부분과 전체 화면이 저장됨", bool(capture and capture.crop and capture.crop.is_file() and capture.frame.is_file()))
if capture and capture.crop:
    with Image.open(capture.crop) as crop:
        r, g, b = crop.convert("RGB").resize((1, 1)).getpixel((0, 0))
        check("잘라낸 그림이 초록 구역", g > 120 and r < 110 and b < 120, f"크기 {crop.size}, 평균색 ({r},{g},{b})")
    check("그 순간의 정보가 함께 저장됨", capture.title == Path(opts.video).name and abs(capture.position - 3.0) < 0.1
          and capture.subtitle == "첫 번째 자막\n두 번째 줄", f"{capture.title} / {capture.position:.2f}초 / {capture.subtitle!r}")
check("표시를 만든 것을 확장 기능이 알게 됨", "mark-made" in probe.seen)
saved_shot = win.plugins.instance("screenshot").save()
check("예제 확장 기능(화면 저장)이 지금 화면을 그림으로 저장함", saved_shot is not None and saved_shot.is_file()
      and Image.open(saved_shot).size == (1280, 720) and saved_shot.parent == out / "shots", str(saved_shot and saved_shot.name))
check("확장 기능 하나가 오류를 내도 다른 받는 쪽은 계속 받음", ("pause-after-error", True) in probe.seen
      and info["probe"].active and info["probe"].error_count >= 1, f"오류 {info['probe'].error_count}번")
video.command("screenshot-to-file", str(out / "player_mark.png"), "window")
check("패널이 열려 창이 줄어도 표시가 같은 자리", video.mark == mark)

# ---- AI 패널 ----
if opts.real:
    provider = ai.current_provider()
    check(f"{opts.real} CLI 를 찾음", provider is not None and provider.key == opts.real)
    started = time.time()
    ai.ask("여기 적힌 곳이 어디인지 웹에서 확인해서 두 문장으로 알려줘.")
    check("질문을 보냄", ai.is_busy())
    check("답을 받음", wait(lambda: not ai.is_busy(), 180), f"{time.time() - started:.1f}초")
    answer = ai.transcript()[-1][1]
    print("----- 첫 답 -----\n" + answer + "\n-----------------")
    check("답에 장소 이름이 들어 있음", "경복궁" in answer or "근정전" in answer)
    print("     안내:", ai.login_label.text().replace("\n", " | "))
    started = time.time()
    ai.ask("방금 그 장소 이름을 한 단어로만 다시 말해줘.")
    check("이어 묻기 답을 받음", wait(lambda: not ai.is_busy(), 120), f"{time.time() - started:.1f}초")
    follow = ai.transcript()[-1][1]
    print("----- 이어 물은 답 -----\n" + follow + "\n------------------------")
    check("이어 묻기가 앞 대화를 기억함", "근정전" in follow or "경복궁" in follow)
else:
    ai.ask()
    check("빈 질문은 기본 질문으로 보냄", ai.transcript()[0][1] == llm.DEFAULT_QUESTION)
    check("답을 받는 동안 '중지' 로 바뀜", ai.send_button.text() == "중지")
    check("답이 패널에 표시됨", wait(lambda: not ai.is_busy() and "가짜 답" in ai.view.toPlainText(), 3), ai.view.toPlainText()[-40:])
    first = FakeProvider.calls[0]
    check("첫 질문에 그림 두 장과 영상 정보가 실림", [Path(p).name for p in first["images"]] == ["crop.png", "frame.jpg"]
          and "파일 이름: sample.mp4" in first["prompt"] and "첫 번째 자막" in first["prompt"])
    ai.ask("둘째 질문")
    wait(lambda: not ai.is_busy(), 3)
    second = FakeProvider.calls[1]
    check("이어 묻기는 글만 보냄", second["prompt"] == "둘째 질문" and second["images"] == [])
    check("그림 복사", ai.copy_image() and not QApplication.clipboard().image().isNull())

if opts.hold:
    print(f"HOLD {int(win.winId())}", flush=True)     # 이 상태(표시 + 답)로 잠시 멈춰, 밖에서 창을 캡처할 수 있게 한다
    pump(opts.hold)

# ---- 표시 지우기, 클릭, 전체 화면 ----
click((40, 40))
check("표시가 있을 때 클릭하면 표시만 지워짐", video.mark is None and bool(video.get("pause")))
click((40, 40))
check("클릭하면 재생", wait(lambda: not video.get("pause", True), 2))
click((40, 40))
check("다시 클릭하면 멈춤", wait(lambda: bool(video.get("pause", False)), 2))
video.set_mark(target)
video.player.pause = False
check("재생을 다시 시작하면 표시가 사라짐", wait(lambda: video.mark is None, 2))
video.player.pause = True

win.toggle_fullscreen()
check("전체 화면", wait(lambda: win.isFullScreen() and not win.controls.isVisible(), 3))
win.toggle_fullscreen()
check("창으로 돌아옴", wait(lambda: not win.isFullScreen() and win.controls.isVisible(), 3))

check("전체 화면을 확장 기능이 알게 됨", ("fullscreen", True) in probe.seen and ("fullscreen", False) in probe.seen)

# ---- 확장 기능을 끄고 켜기 ----
win.plugins.set_enabled("probe", False)
check("끄면 메뉴, 버튼, 단축키가 사라짐", "시험" not in win._extension_menus and not win.shortcut_in_use("Ctrl+Shift+P")
      and "deactivate" in probe.seen and settings["plugins"]["probe"]["enabled"] is False)
before = len(probe.seen)
video.player.pause = False
wait(lambda: not win._paused, 2)
video.player.pause = True
wait(lambda: win._paused, 2)
check("꺼진 뒤에는 불리지 않음", len(probe.seen) == before)
(plugin_dir / "probe" / "__init__.py").write_text(PLUGINS["probe"][1].replace('"시험 항목"', '"고친 항목"'), encoding="utf-8")
check("다시 켤 수 있음", win.plugins.set_enabled("probe", True) and "시험" in win._extension_menus
      and settings["plugins"]["probe"]["data"]["runs"] == 2)
check("껐다 켜면 고친 코드를 다시 읽음", info["probe"].instance.action.text() == "고친 항목")
# ---- 확장 기능 관리 창 ----
from markplayer.plugindialog import PluginDialog  # noqa: E402

dialog = PluginDialog(win.plugins, win)
dialog.setAttribute(Qt.WA_ShowWithoutActivating)
dialog.show()
pump(0.3)


def row(plugin_id):
    return next((dialog.list.item(i) for i in range(dialog.list.count()) if dialog.list.item(i).data(Qt.UserRole) == plugin_id), None)


titles = [dialog.list.item(i).text() for i in range(dialog.list.count())]
check("관리 창에 모든 확장 기능이 나옴", dialog.list.count() == len(win.plugins.plugins) and "(기본)" in row("ai").text()
      and "⚠" in row("broken").text() and "⚠" in row("newer").text() and "⚠" not in row("screenshot").text(), str(titles))
check("쓸 수 없는 것은 켤 수 없게 나옴", not (row("newer").flags() & Qt.ItemIsUserCheckable)
      and row("idle").checkState() == Qt.Unchecked and row("screenshot").checkState() == Qt.Checked)
dialog.list.setCurrentItem(row("newer"))
check("고르면 이유가 보임", "더 새로운 플레이어" in dialog.detail.text(), " / ".join(dialog.detail.text().splitlines()))
row("idle").setCheckState(Qt.Checked)
pump(0.3)
check("관리 창에서 체크하면 켜짐", info["idle"].active and row("idle").checkState() == Qt.Checked
      and settings["plugins"]["idle"]["enabled"] is True)
row("screenshot").setCheckState(Qt.Unchecked)
pump(0.3)
check("체크를 풀면 꺼짐", not info["screenshot"].active and "화면 저장" not in win._extension_menus)
(plugin_dir / "late").mkdir()
(plugin_dir / "late" / "plugin.json").write_text('{"id": "late", "name": "나중에 넣은 것", "api": 1}', encoding="utf-8")
(plugin_dir / "late" / "__init__.py").write_text(PLUGINS["idle"][1], encoding="utf-8")
(plugin_dir / "newer" / "plugin.json").write_text('{"id": "newer", "name": "고쳐진 것", "api": 1}', encoding="utf-8")
(plugin_dir / "newer" / "__init__.py").write_text(PLUGINS["idle"][1], encoding="utf-8")
dialog._rescan()
pump(0.3)
check("'다시 찾기'가 새로 넣은 것과 고친 것을 올림", row("late") is not None and row("late").checkState() == Qt.Unchecked
      and bool(row("newer").flags() & Qt.ItemIsUserCheckable) and "고쳐진 것" in row("newer").text()
      and win.plugins.get("probe").active and row("probe").checkState() == Qt.Checked)
info = {p.id: p for p in win.plugins.plugins}
dialog.close()

win.plugins.set_enabled("probe", False)      # 이것도 표시를 받아 쓰므로, 꺼야 AI 만 남는다
win.plugins.set_enabled("ai", False)
check("AI 를 끄면 패널, 메뉴, 버튼이 사라지고 드래그 표시도 꺼짐", "AI" not in win._extension_menus
      and not video.mark_enabled and win.plugins.instance("ai") is None and not win.shortcut_in_use("A"))
mouse(QEvent.MouseButtonPress, start)
for step in range(1, 9):
    mouse(QEvent.MouseMove, (start[0] + (end[0] - start[0]) * step / 8, start[1] + (end[1] - start[1]) * step / 8))
mouse(QEvent.MouseButtonRelease, end, buttons=Qt.NoButton)
check("AI 가 꺼져 있으면 드래그해도 표시가 생기지 않음", video.mark is None)
video.player.pause = True
wait(lambda: win._paused, 2)
check("AI 를 다시 켜면 돌아옴", win.plugins.set_enabled("ai", True) and video.mark_enabled and "AI" in win._extension_menus)

win.change_volume(-20)
check("볼륨 조절", wait(lambda: round(float(video.get("volume", 0))) == 80, 2))
warnings = [line for line in video.log if "[error]" in line or "[fatal]" in line]
check("재생 엔진 오류 없음", not warnings, "; ".join(warnings[:3]))

video.seek_absolute(9.0)
wait(lambda: abs(float(video.get("time-pos", 0)) - 9.0) < 0.05, 3)
win.close()
pump(0.3)
saved = json.loads((out / "data" / "settings.json").read_text(encoding="utf-8"))
check("닫을 때 설정이 저장됨", saved.get("volume") == 80 and saved.get("recent", [None])[0] == str(Path(opts.video)))

# ---- 다시 열면 보던 자리부터 ----
again = MainWindow(Settings.load())
again.show()
again.open_paths([opts.video])
wait(lambda: again.video.loaded and float(again.video.get("time-pos", 0)) > 0, 8)
resumed = float(again.video.get("time-pos", 0))
check("다시 열면 보던 자리(9초)부터 이어짐", 8.5 <= resumed <= 11.0, f"{resumed:.2f}초")
check("볼륨 설정이 유지됨", round(float(again.video.get("volume", 0))) == 80)

# ---- 방송처럼 줄을 번갈아 찍은 영상: 빗살 무늬를 없애는지 ----
interlaced = Path(opts.video).with_name("interlaced.mkv")
if not interlaced.is_file():
    print("SKIP 빗살 무늬 없애기 (interlaced.mkv 가 없음. tests\\make_sample.py 를 다시 돌리면 생긴다)")
else:
    from PIL import ImageChops, ImageStat  # noqa: E402

    def comb() -> float:
        """이웃한 줄끼리 얼마나 다른지 (0~255). 빗살 무늬가 있으면 크다."""
        end = time.time() + 5
        frame = None
        while frame is None and time.time() < end:
            pump(0.3)
            frame = again.video.current_frame()
        gray = frame.convert("L")
        width, height = gray.size
        return ImageStat.Stat(ImageChops.difference(gray.crop((0, 0, width, height - 1)), gray.crop((0, 1, width, height)))).mean[0]

    again.open_paths([str(interlaced)])
    wait(lambda: again.video.loaded and float(again.video.get("time-pos", 0)) > 1.0, 8)
    clean = comb()
    shown_fps = float(again.video.get("estimated-vf-fps", 0))
    again.opt_deinterlace.trigger()
    pump(0.8)
    combed = comb()
    again.opt_deinterlace.trigger()
    pump(0.8)
    back = comb()
    check("인터레이스 영상의 빗살 무늬를 없앰", combed > 2.0 and clean < combed / 4 and back < combed / 4,
          f"이웃 줄 차이: 켬 {clean:.2f}, 끔 {combed:.2f}, 다시 켬 {back:.2f} / 디코딩 {again.video.get('hwdec-current')}, "
          f"표시 {shown_fps:.2f}fps")
    check("인터레이스 영상에서도 누락 없음", int(again.video.get("frame-drop-count", 0)) == 0,
          f"누락 {again.video.get('frame-drop-count')}")
again.close()
pump(0.3)

print(f"\n{'실패 ' + str(len(failures)) + '건: ' + ', '.join(failures) if failures else '모두 통과'}")
sys.exit(1 if failures else 0)
