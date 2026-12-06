"""실제 영상 파일 하나를 플레이어로 열어 재생 상태를 재는 시험.

    .venv\\Scripts\\python.exe tests\\probe_file.py <영상> <결과 폴더> [--at 초] [--rect u1,v1,u2,v2]
                                                  [--ask "질문" --real claude|codex --model 이름]

소리는 끄고 돌린다. 프레임 누락, 탐색 속도, 자막, 화면 가져오기 속도를 재고,
--rect 를 주면 그 자리를 표시해 잘라낸 그림을 저장한다. --ask 를 주면 진짜 AI 에게 한 번 묻는다.
설정과 이어 보기 위치는 결과 폴더 안에 따로 두므로 평소 쓰는 설정은 건드리지 않는다.
"""
import argparse
import os
import shutil
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("video")
parser.add_argument("out")
parser.add_argument("--at", type=float, default=600.0)
parser.add_argument("--rect", default="")
parser.add_argument("--ask", default="")
parser.add_argument("--real", choices=["claude", "codex"], default="claude")
parser.add_argument("--model", default="")
parser.add_argument("--hold", type=float, default=0.0)
parser.add_argument("--quick", action="store_true", help="재생 측정과 탐색 측정을 건너뛴다")
opts = parser.parse_args()

out = Path(opts.out).resolve()
out.mkdir(parents=True, exist_ok=True)
os.environ["MARKPLAYER_DATA"] = str(out / "data")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from markplayer.app import apply_theme  # noqa: E402
from markplayer.mainwindow import MainWindow  # noqa: E402
from markplayer.settings import Settings  # noqa: E402

app = QApplication(sys.argv)
apply_theme(app)
settings = Settings.load()
settings["mute"] = True
settings["plugins"]["ai"] = {"data": {"provider": opts.real, "model": {opts.real: opts.model}}}
win = MainWindow(settings)
win.resize(1280, 760)
win.show()
video = win.video
ai_plugin = win.plugins.instance("ai")
ai = ai_plugin.panel


def wait(condition, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


def pump(seconds):
    wait(lambda: False, seconds)


def get(name, default=None):
    return video.get(name, default)


started = time.time()
win.open_paths([opts.video])
ok = wait(lambda: video.loaded and win.duration > 0 and get("dwidth"), 20)
print(f"열기: {'성공' if ok else '실패'} ({time.time() - started:.2f}초), 길이 {win.duration / 60:.1f}분")
if not ok:
    print("\n".join(video.log[-10:]))
    sys.exit(1)
wait(lambda: float(get("time-pos", 0)) > 0.2, 10)
params = get("video-params", {}) or {}
print(f"영상: {get('video-codec')} / {params.get('w')}x{params.get('h')} {params.get('pixelformat')} "
      f"/ 전송 {params.get('gamma')} 색역 {params.get('primaries')} / {get('container-fps', 0):.3f}fps")
print(f"출력: vo={get('current-vo')} gpu-api={get('current-gpu-context')} 하드웨어 디코딩={get('hwdec-current')} "
      f"/ 모니터 {get('display-fps', 0):.1f}Hz")
audio = get("audio-params", {}) or {}
print(f"소리: {get('audio-codec')} / {audio.get('channels')} {audio.get('samplerate')}Hz → 출력 "
      f"{(get('audio-out-params', {}) or {}).get('channels')} (음소거 {get('mute')})")
for track in get("track-list", []):
    print(f"  트랙 {track.get('type')} #{track.get('id')}: lang={track.get('lang')} title={track.get('title')} "
          f"codec={track.get('codec')} 기본={track.get('default')} 선택={track.get('selected')} 외부={track.get('external')}")

if not opts.quick:
    # ---- 재생: 10초 동안 프레임 누락과 진행 속도 ----
    video.seek_absolute(opts.at)
    wait(lambda: not get("seeking", True), 10)
    pump(1.5)
    drop0, dec0, delayed0, mist0 = (int(get(n, 0)) for n in
                                    ("frame-drop-count", "decoder-frame-drop-count", "vo-delayed-frame-count",
                                     "mistimed-frame-count"))
    pos0, wall0 = float(get("time-pos", 0)), time.time()
    pump(10.0)
    pos1, wall1 = float(get("time-pos", 0)), time.time()
    drops = int(get("frame-drop-count", 0)) - drop0
    decoder_drops = int(get("decoder-frame-drop-count", 0)) - dec0
    print(f"재생 10초: 영상 {pos1 - pos0:.2f}초 진행 (실제 {wall1 - wall0:.2f}초), 화면 누락 {drops}프레임, "
          f"디코더 누락 {decoder_drops}프레임, 늦은 프레임 {int(get('vo-delayed-frame-count', 0)) - delayed0}, "
          f"어긋난 프레임 {int(get('mistimed-frame-count', 0)) - mist0}, 소리-영상 차이 {float(get('avsync', 0)) * 1000:.0f}ms, "
          f"표시 fps {float(get('estimated-vf-fps', 0)):.2f}")

    # ---- 탐색 속도 ----
    video.player.pause = True
    for target in (win.duration * 0.1, win.duration * 0.8, win.duration * 0.45, opts.at):
        t0 = time.time()
        video.seek_absolute(target, exact=True)
        done = wait(lambda: not get("seeking", True) and abs(float(get("time-pos", -1)) - target) < 0.1, 15)
        print(f"탐색 → {target / 60:6.1f}분: {'%.2f초' % (time.time() - t0) if done else '15초 안에 못 감'}")
    t0 = time.time()
    for _ in range(10):
        video.frame_step(True)
        pump(0.05)
    print(f"프레임 넘기기 10번: {time.time() - t0:.2f}초, 위치 {float(get('time-pos', 0)):.3f}초")
else:
    video.player.pause = True
    video.seek_absolute(opts.at)
    wait(lambda: not get("seeking", True) and abs(float(get("time-pos", -1)) - opts.at) < 0.1, 15)

# ---- 자막 ----
def describe(text: str) -> str:
    """자막 글은 내용 대신 길이와 글자 종류만 적는다."""
    hangul = sum(1 for c in text if "가" <= c <= "힣")
    return f"{len(text)}자 (한글 {hangul}자, {text.count(chr(10)) + 1 if text else 0}줄)"


subs = video.tracks("sub")
print(f"자막 트랙 {len(subs)}개, 자동으로 켜진 트랙: {get('sid', False) or '없음'}")
if subs:
    pump(0.6)
    print(f"{float(get('time-pos', 0)):.2f}초의 자막: {describe(str(get('sub-text', '') or ''))}")
    video.command("screenshot-to-file", str(out / "frame_with_subs.png"), "window")

# ---- 화면 가져오기와 표시 ----
t0 = time.time()
frame = video.current_frame()
grab = time.time() - t0
print(f"화면 가져오기: {grab:.3f}초, {frame.size if frame else None}")
if frame:
    frame.save(out / "frame_full.jpg", quality=90)
    stat = frame.convert("L").resize((64, 64)).getextrema()
    print(f"  밝기 범위 {stat} (0=검정, 255=흰색)")

if opts.rect and frame:
    rect = tuple(float(x) for x in opts.rect.split(","))
    t0 = time.time()
    made = video.set_mark(rect)
    wait(lambda: ai.capture is not None, 3)
    print(f"표시: {'성공' if made else '실패'} ({time.time() - t0:.3f}초), 패널 열림 {ai_plugin.side.visible}")
    pump(0.5)
    video.command("screenshot-to-file", str(out / "window_mark.png"), "window")
    capture = ai.capture
    if capture and capture.crop:
        shutil.copyfile(capture.crop, out / "crop.png")
        shutil.copyfile(capture.frame, out / "context.jpg")
        print(f"  잘라낸 그림 {capture.crop.stat().st_size // 1024}KB, 전체 화면 {capture.frame.stat().st_size // 1024}KB, "
              f"함께 넘길 자막 {describe(capture.subtitle)}, 위치 {capture.position:.1f}초")
    if opts.ask:
        t0 = time.time()
        ai.ask(opts.ask)
        done = wait(lambda: not ai.is_busy(), 240)
        print(f"AI ({opts.real} {opts.model or '기본 모델'}): {'답 받음' if done else '시간 초과'} {time.time() - t0:.1f}초")
        print("----- 답 -----\n" + ai.transcript()[-1][1] + "\n--------------")
        print("안내:", ai.login_label.text().replace("\n", " | "))

if opts.hold:
    print(f"HOLD {int(win.winId())}", flush=True)
    pump(opts.hold)

problems = [line for line in video.log if "[error]" in line or "[fatal]" in line]
print(f"재생 엔진 오류 {len(problems)}건" + ("" if not problems else ":\n  " + "\n  ".join(problems[:8])))
warnings = [line for line in video.log if "[warn]" in line]
if warnings:
    print(f"경고 {len(warnings)}건 (앞의 5건):\n  " + "\n  ".join(warnings[:5]))
win.close()
pump(0.3)
