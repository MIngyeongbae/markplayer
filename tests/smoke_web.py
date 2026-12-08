"""실제 창을 띄워 인터넷 주소 재생과 내려받기를 확인하는 시험.

    .venv\\Scripts\\python.exe tests\\smoke_web.py <결과 폴더> [--no-ytdlp] [--online]

이 PC 안에 작은 웹 서버를 띄워 여러 모양의 페이지를 만들어 두고 플레이어로 연다 (ffmpeg 필요).
  영상 파일의 주소 / <video> 가 든 페이지, 다른 페이지(iframe) 안의 스크립트에 재생 목록이 든 페이지 (플레이어가 페이지를
  읽어 찾는다) / 스크립트가 실행돼야 주소가 나오는 페이지 (브라우저로 찾는다. playwright 가 있을 때만) /
  플레이어는 못 찾고 yt-dlp 만 아는 모양의 페이지 (yt-dlp 가 있을 때만) / 영상이 없는 페이지
--no-ytdlp 를 주면 yt-dlp 가 없는 PC 처럼 군다: 플레이어가 직접 찾는 것만으로 재생하고 ffmpeg 로 내려받는지 본다.
인터넷은 쓰지 않는다. --online 을 주면 유튜브 영상 하나를 실제로 열고 받아 본다 (yt-dlp 필요).
브라우저로 찾는 시험에서는 Chrome 창이 잠깐 떴다 닫힌다.
"""
import argparse
import http.server
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

parser = argparse.ArgumentParser()
parser.add_argument("out")
parser.add_argument("--online", action="store_true")
parser.add_argument("--no-ytdlp", action="store_true")
opts = parser.parse_args()
if opts.no_ytdlp:
    os.environ["MARKPLAYER_NO_YTDLP"] = "1"

out = Path(opts.out).resolve()
out.mkdir(parents=True, exist_ok=True)
os.environ["MARKPLAYER_DATA"] = str(out / "data")
os.environ["MARKPLAYER_SCAN_TIMEOUT"] = "8"         # 영상이 없는 페이지에서 브라우저가 기다리는 시간을 줄인다
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QMimeData, QProcess, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from markplayer import web  # noqa: E402
from markplayer.app import apply_theme  # noqa: E402
from markplayer.settings import Settings  # noqa: E402

failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


# ---- 시험용 영상과 페이지 -----------------------------------------------------
if shutil.which("ffmpeg") is None:
    sys.exit("ffmpeg 가 필요합니다")
site = out / "site"
shutil.rmtree(site, ignore_errors=True)
(site / "hls").mkdir(parents=True)
LENGTH = 40
quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "check": True}
subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d={LENGTH}", "-f", "lavfi", "-i",
                f"sine=f=440:d={LENGTH}", "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "800k", "-minrate", "800k",
                "-maxrate", "800k", "-bufsize", "800k", "-pix_fmt", "yuv420p", "-g", "30", "-c:a", "aac", "-shortest",
                "-movflags", "+faststart", str(site / "big.mp4")], **quiet)
subprocess.run(["ffmpeg", "-y", "-i", str(site / "big.mp4"), "-c", "copy", "-f", "hls", "-hls_time", "2",
                "-hls_playlist_type", "vod", "-hls_segment_filename", str(site / "hls" / "seg%03d.ts"),
                str(site / "hls" / "index.m3u8")], **quiet)
BIG = (site / "big.mp4").stat().st_size


def page(name, title, body):
    (site / name).write_text(f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>'
                             f"<body>{body}</body></html>", encoding="utf-8")


page("tag.html", "태그 페이지", '<video src="/big.mp4" controls></video>')
page("outer.html", "바깥 페이지", '<p>영상은 안쪽 페이지에 있다</p><iframe src="/inner.html"></iframe>')
page("inner.html", "안쪽", '<script>var conf = {"file": "/guard/index.m3u8"};</script>')
page("script.html", "스크립트 페이지", '<script>document.cookie = "pass=1; path=/"; setTimeout(function () { '
     'fetch(["/cookie/in", "dex.m3", "u8"].join("")); }, 300);</script>')
page("empty.html", "빈 페이지", "<p>영상이 없는 페이지</p>")
# 재생기 설정 안의 그냥 .mp4: 플레이어는 스크립트 속 mp4 를 광고나 미리보기로 보고 넘기고, yt-dlp 는 이 재생기를 안다
page("jw.html", "재생기 페이지", '<div id="p"></div><script>jwplayer("p").setup({"file": "/big.mp4"});</script>')

TYPES = {".html": "text/html; charset=utf-8", ".mp4": "video/mp4", ".m3u8": "application/vnd.apple.mpegurl", ".ts": "video/mp2t",
         ".m3u": "audio/x-mpegurl"}
hits = []                   # (경로, 요청 헤더)
state = {"slow": False}     # True 면 /slow/ 를 천천히 보낸다 (내려받다가 멈추는 시험)


class Handler(http.server.BaseHTTPRequestHandler):
    """주소의 일부만 보내 달라는 요청(Range)을 받는 작은 서버. 파이썬에 든 것은 그걸 못 해서 영상을 넘겨 볼 수 없다."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.answer(False)

    def do_GET(self):
        self.answer(True)

    def refuse(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def answer(self, with_body):
        path = urlsplit(self.path).path
        headers = {key.lower(): value for key, value in self.headers.items()}
        hits.append((path, headers))
        name = path.lstrip("/")
        if name.startswith("guard/"):       # 안쪽 페이지에서 온 요청만 받는다
            if "/inner.html" not in headers.get("referer", ""):
                return self.refuse(403)
            name = "hls/" + name[6:]
        elif name.startswith("cookie/"):    # 브라우저가 받은 쿠키가 있어야 한다
            if "pass=1" not in headers.get("cookie", ""):
                return self.refuse(403)
            name = "hls/" + name[7:]
        elif name.startswith("slow/"):
            name = name[5:]
        target = (site / name).resolve()
        if site not in target.parents or not target.is_file():
            return self.refuse(404)
        size = target.stat().st_size
        first, last = 0, size - 1
        partial = headers.get("range", "").startswith("bytes=")
        if partial:
            begin, _, end = headers["range"][6:].partition("-")
            first = int(begin) if begin else max(0, size - int(end))
            last = min(int(end), size - 1) if begin and end else size - 1
            if first >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                return self.end_headers()
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", TYPES.get(target.suffix, "application/octet-stream"))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(last - first + 1))
        if partial:
            self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
        self.end_headers()
        if not with_body:
            return
        slow = path.startswith("/slow/")
        try:
            with open(target, "rb") as file:
                file.seek(first)
                left = last - first + 1
                while left > 0:
                    chunk = file.read(min(16384, left))
                    self.wfile.write(chunk)
                    left -= len(chunk)
                    if slow and state["slow"]:
                        time.sleep(0.06)
        except OSError:     # 받는 쪽이 끊었다 (탐색, 닫기)
            self.close_connection = True


server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
server.daemon_threads = True
server.handle_error = lambda *_: None       # 받는 쪽이 연결을 끊는 것은 흔한 일이다 (탐색, 닫기)
threading.Thread(target=server.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{server.server_address[1]}"
(site / "list.m3u").write_text(f"{BASE}/big.mp4\n{BASE}/hls/index.m3u8\n", encoding="utf-8")     # 영상 두 개가 든 재생 목록

# ---- 창 ---------------------------------------------------------------------
from markplayer.mainwindow import MainWindow  # noqa: E402

app = QApplication(sys.argv[:1])
apply_theme(app)
settings = Settings.load()
settings["plugins"]["download"] = {"enabled": True, "data": {"folder": str(out / "downloads"), "quality": "best"}}
shutil.rmtree(out / "downloads", ignore_errors=True)
win = MainWindow(settings)
win.resize(1000, 620)
win.show()
video = win.video
plugin = win.plugins.instance("download")
folder = out / "downloads"
FAILED = "이 주소에서 영상을 열지 못했습니다"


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


def open_and_wait(url, timeout=60.0):
    """주소를 열고, 열리거나 열지 못했다고 나올 때까지 기다린다. 걸린 시간을 돌려준다."""
    started = time.time()
    win.open_paths([url])
    wait(lambda: video.loaded or (video._notice or "").startswith(FAILED), timeout)
    pump(0.8)
    return time.time() - started


def playing(seconds=1.5):
    before = float(video.get("time-pos", 0.0))
    pump(seconds)
    return float(video.get("time-pos", 0.0)) > before + 0.5


def download(timeout=90.0):
    """지금 보는 것을 내려받고 끝날 때까지 기다린다. 받은 파일(없으면 None)."""
    plugin.last_file = None
    plugin.start()
    if plugin.job is None:
        return None
    wait(lambda: plugin.job is None, timeout)
    return plugin.last_file


YTDLP = video.ytdlp is not None and plugin.has_ytdlp()
if opts.no_ytdlp:
    check("yt-dlp 가 없는 것처럼 굶", not YTDLP and not win.use_ytdlp() and not win.act_ytdlp.isEnabled())
else:
    check("yt-dlp 를 찾음", YTDLP and win.use_ytdlp() and win.act_ytdlp.isChecked(), str(video.ytdlp))
check("내려받기 확장 기능이 켜져 있음", plugin is not None)
check("처음에는 내려받기 버튼이 안 보임", not plugin.button.isVisible())

# ---- 1. 영상 파일의 주소 ----
direct = f"{BASE}/big.mp4"
took = open_and_wait(direct)
check("영상 파일의 주소를 바로 엶", video.loaded and win.url == direct and win.current is None, f"{took:.1f}초")
check("길이와 제목", abs(win.duration - LENGTH) < 1 and win.title == "big.mp4", f"{win.duration:.1f}초 {win.title!r}")
check("창 제목", win.windowTitle() == "big.mp4 - MarkPlayer", win.windowTitle())
check("여는 중 글이 지워짐", video._notice is None)
check("재생이 진행됨", playing())
agents = {headers.get("user-agent", "") for path, headers in hits if path == "/big.mp4"}
check("브라우저 이름으로 요청함", agents == {web.USER_AGENT}, str(agents)[:80])
check("최근 목록에 들어감", settings["recent"][0] == direct and settings["web_titles"].get(direct) == "big.mp4")
check("내려받기 버튼이 보임", plugin.button.isVisible() and plugin.act_start.isEnabled())
video.command("seek", "20", "absolute")
check("주소로 연 영상에서 탐색", wait(lambda: abs(float(video.get("time-pos", 0.0)) - 20) < 1.5, 8))
win._on_seek_hover(0.5)     # 바로 확인한다: 창이 앞에 있지 않으면 미리보기는 곧 치워진다
check("탐색 막대 미리보기는 시간만", win.controls.preview.isVisible() and not win.controls.preview.picture.isVisible()
      and win.controls.preview.time.text() == "00:20", win.controls.preview.time.text())
win.controls.hide_preview()
api = plugin.api
check("확장 기능에서 본 주소", api.url == direct and api.path is None and api.title == "big.mp4" and api.stream is None
      and api.via == "direct")
check("yt-dlp 는 쓰이지 않음", not any("ytdl" in line for line in video.log))

# ---- 2. <video> 가 든 페이지: 플레이어가 페이지를 읽어 찾는다 ----
tag = f"{BASE}/tag.html"
took = open_and_wait(tag)
stream = win.stream or {}
check("영상 태그가 든 페이지를 직접 찾아 엶", video.loaded and win.url == tag and win.via == "page"
      and stream.get("url") == f"{BASE}/big.mp4" and stream.get("kind") == "file", f"{took:.1f}초 {win.via} {video._notice!r}")
check("페이지의 제목을 씀", win.title == "태그 페이지" and win.windowTitle() == "태그 페이지 - MarkPlayer", win.title)
check("최근 목록에 제목이 남음", settings["web_titles"].get(tag) == "태그 페이지")
check("여기까지 yt-dlp 는 쓰이지 않음", not any("ytdl" in line for line in video.log))
saved = download()
check("찾아낸 영상 파일을 내려받음", saved is not None and saved.is_file()
      and (saved.stat().st_size == BIG if YTDLP else saved.stat().st_size > BIG * 0.7), f"{saved.name if saved else None}")
check("받는 데 쓴 프로그램", plugin.make_job()[0].tool == ("yt-dlp" if YTDLP else "ffmpeg"))
check("파일 이름에 제목이 들어감", saved is not None and saved.name.startswith("태그 페이지 [") and saved.parent == folder)
check("받은 뒤 버튼이 아이콘으로 돌아옴", plugin.job is None and plugin.button.text() == "\ue896" and plugin.act_start.isEnabled())
again = download()
check("이미 받은 것은 다시 받지 않음", again == saved and saved.stat().st_size > BIG * 0.7)

# ---- 2-1. 플레이어는 못 찾고 yt-dlp 만 아는 페이지: yt-dlp 가 있고 켜 두었을 때만 열린다 ----
jw = f"{BASE}/jw.html"
if YTDLP:
    took = open_and_wait(jw, 90)
    check("직접 못 찾은 페이지를 yt-dlp 로 엶", video.loaded and win.via == "yt-dlp" and win.stream is None and api.via == "yt-dlp",
          f"{took:.1f}초 {win.via} {video._notice!r}")
    check("yt-dlp 가 알려 준 제목", win.title.startswith("재생기 페이지"), win.title)
    saved = download()
    check("yt-dlp 가 연 영상을 내려받음", saved is not None and saved.is_file() and saved.stat().st_size == BIG,
          f"{saved.name if saved else None}")
    video.command("seek", "12", "absolute")
    wait(lambda: abs(float(video.get("time-pos", 0.0)) - 12) < 1.5, 8)
    win.set_web_quality("720")
    check("화질을 바꾸면 다시 엶", (video._notice or "").startswith("여는 중") and not video.loaded)
    wait(lambda: video.loaded, 60)
    pump(0.8)
    check("바꾼 화질이 엔진에 들어감", video.get("ytdl-format") == web.ytdl_format("720"), str(video.get("ytdl-format")))
    check("보던 자리에서 이어 감", video.loaded and win.via == "yt-dlp" and float(video.get("time-pos", 0.0)) >= 10,
          f"{video.get('time-pos')}")
    win.set_web_quality("best")
    wait(lambda: video.loaded, 60)

    win.act_ytdlp.setChecked(False)     # 메뉴에서 끈 것처럼
    win._set_use_ytdlp()
    took = open_and_wait(jw, 120)
    check("yt-dlp 를 꺼 두면 쓰지 않음", not video.loaded and (video._notice or "").startswith(FAILED)
          and "yt-dlp" in (video._notice or "") and "yt-dlp" not in win._reasons, f"{took:.1f}초 {video._notice!r}")
    win.act_ytdlp.setChecked(True)
    win._set_use_ytdlp()
else:
    took = open_and_wait(jw, 120)
    check("yt-dlp 가 없으면 그런 페이지는 못 열었다고 알림", not video.loaded and (video._notice or "").startswith(FAILED)
          and "yt-dlp" in (video._notice or ""), f"{took:.1f}초 {video._notice!r}")

# ---- 3. 안쪽 페이지의 스크립트에 재생 목록이 든 페이지: 플레이어가 페이지를 읽어 찾는다 ----
outer = f"{BASE}/outer.html"
took = open_and_wait(outer)
stream = win.stream or {}
check("페이지를 읽어 영상을 찾음", video.loaded and win.via == "page" and stream.get("via") == "page" and stream.get("kind") == "hls",
      f"{took:.1f}초 {stream.get('url')}")
check("찾은 주소와 보낼 헤더", stream.get("url") == f"{BASE}/guard/index.m3u8"
      and stream.get("headers", {}).get("Referer") == f"{BASE}/inner.html", str(stream.get("headers"))[:120])
check("바깥 페이지의 제목을 씀", win.title == "바깥 페이지" and settings["web_titles"].get(outer) == "바깥 페이지", win.title)
check("헤더를 실어 재생함 (조각까지)", playing() and abs(win.duration - LENGTH) < 1.5, f"{win.duration:.1f}초")
check("확장 기능에서 본 찾은 영상", api.url == outer and (api.stream or {}).get("url") == stream.get("url"))
saved = download()
check("찾아낸 영상을 내려받음", saved is not None and saved.is_file() and saved.stat().st_size > BIG * 0.7,
      f"{saved.name if saved else None} {saved.stat().st_size if saved else 0}")
check("파일 이름은 페이지의 제목", saved is not None and saved.name.startswith("바깥 페이지 [") and saved.suffix == ".mp4")
if saved is not None and shutil.which("ffprobe"):
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(saved)],
                           capture_output=True, text=True)
    check("받은 파일의 길이", abs(float(probe.stdout.strip() or 0) - LENGTH) < 1.5, probe.stdout.strip())

# ---- 4. 스크립트가 실행돼야 주소가 나오는 페이지: 브라우저로 찾는다 ----
script = f"{BASE}/script.html"
if web.can_use_browser():
    took = open_and_wait(script, 90)
    stream = win.stream or {}
    check("브라우저로 영상을 찾음", video.loaded and win.via == "browser" and stream.get("via") == "browser" and stream.get("kind") == "hls",
          f"{took:.1f}초 {stream.get('url')} {video._notice!r}")
    check("브라우저의 쿠키를 실어 재생함", "pass=1" in stream.get("headers", {}).get("Cookie", "") and playing())
    check("브라우저가 본 제목을 씀", win.title == "스크립트 페이지", win.title)
    saved = download()
    check("쿠키가 필요한 영상을 내려받음", saved is not None and saved.is_file() and saved.stat().st_size > BIG * 0.7)

    win.find_in_browser()
    check("브라우저 창을 띄워 찾기를 시작함", not video.loaded and "브라우저 창" in (video._notice or ""), repr(video._notice))
    wait(lambda: video.loaded or (video._notice or "").startswith(FAILED), 90)
    pump(0.8)
    check("보이는 브라우저 창에서 찾아 재생함", video.loaded and win.via == "browser" and (win.stream or {}).get("via") == "browser" and playing(),
          repr(video._notice))
else:
    print("SKIP 브라우저로 찾기 (playwright 가 없음)")

# ---- 5. 열 수 없는 주소 ----
empty = f"{BASE}/empty.html"
recent_before = list(settings["recent"])
took = open_and_wait(empty, 120)
notice = video._notice or ""
check("영상이 없는 페이지는 못 열었다고 알림", not video.loaded and notice.startswith(FAILED), f"{took:.1f}초 {notice!r}")
check("못 연 주소는 최근 목록에 안 들어감", settings["recent"] == recent_before)
check("못 열면 창 제목이 비고 내려받기를 못 함", win.windowTitle() == "MarkPlayer")
plugin.start()
check("볼 것이 없을 때는 내려받지 않음", plugin.job is None)

closed = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
dead = f"http://127.0.0.1:{closed.server_address[1]}/none.html"
closed.server_close()
took = open_and_wait(dead, 120)
check("서버가 없는 주소도 알리고 끝남", not video.loaded and (video._notice or "").startswith(FAILED),
      f"{took:.1f}초 {video._notice!r}")

win.open_paths([str(site / "big.mp4")])
check("못 연 뒤에 파일을 엶", wait(lambda: video.loaded, 10) and win.url is None and win.current == site / "big.mp4")
pump(0.5)
check("파일을 보면 알림이 지워지고 내려받기 버튼이 숨음", video._notice is None and not plugin.button.isVisible())

# ---- 6. 받다가 멈추고 이어받기 ----
slow = f"{BASE}/slow/big.mp4"
open_and_wait(slow)
pump(1.5)       # 엔진이 영상을 다 읽어 가게 둔다
state["slow"] = True
plugin.start()
job = plugin.job
check("내려받기를 시작함", job is not None and plugin.act_stop.isEnabled() and not plugin.act_start.isEnabled())
wait(lambda: plugin.job is None or (job.progress.percent or 0) >= 5, 60)
check("받는 동안 버튼에 진행 상황이 나옴", plugin.job is job and plugin.button.text().endswith("%"), plugin.button.text())
check("받는 동안에도 재생이 이어짐", playing(1.0))
process = job._process
plugin.stop()
check("내려받기를 멈춤", plugin.job is None and process.state() == QProcess.NotRunning)
parts = list(folder.glob("big*.part"))
state["slow"] = False
if YTDLP:
    check("받다 만 조각이 남음", len(parts) == 1 and 0 < parts[0].stat().st_size < BIG, str([p.name for p in parts]))
    mark = len(hits)
    saved = download()
    resumed = [headers.get("range", "") for path, headers in hits[mark:] if path == "/slow/big.mp4"]
    check("다시 받으면 이어받음", saved is not None and saved.stat().st_size == BIG
          and any(r.startswith("bytes=") and r[6:].split("-")[0] not in ("", "0") for r in resumed), str(resumed)[:120])
else:       # ffmpeg 는 이어받지 못한다: 받다 만 것은 지우고, 다시 받으면 처음부터 받는다
    check("받다 만 것을 지움", not parts and not list(folder.glob("big*")), str([p.name for p in folder.glob("big*")]))
    saved = download()
    check("다시 받으면 처음부터 받음", saved is not None and saved.is_file() and saved.stat().st_size > BIG * 0.7,
          f"{saved.name if saved else None}")
check("조각이 치워짐", not list(folder.glob("*.part")))

# ---- 7. 붙여넣기, 끌어다 놓기, 최근 목록 ----
mime = QMimeData()
mime.setUrls([QUrl(tag)])
check("브라우저에서 끌어온 주소", win._names_from(mime) == [tag])
mime = QMimeData()
mime.setText(f"이거 봐 {outer} 재밌어")
check("글 속의 주소", win._names_from(mime) == [outer])
mime = QMimeData()
mime.setUrls([QUrl.fromLocalFile(str(site / "big.mp4"))])
check("탐색기에서 온 파일", [Path(n) for n in win._names_from(mime)] == [site / "big.mp4"])
mime = QMimeData()
mime.setText("주소가 없는 글")
check("주소가 없는 글은 무시", win._names_from(mime) == [])
win._fill_recent()
labels = [action.text() for action in win.menu_recent.actions()]
check("최근 목록에 제목으로 보임", "태그 페이지" in labels and "바깥 페이지" in labels and "big.mp4" in labels, str(labels))
win.open_paths([tag, outer])
wait(lambda: video.loaded and win.url == tag, 60)
check("주소 여러 개는 목록이 됨", win.playlist == [tag, outer] and win.url == tag)
win.step_playlist(1)
check("다음 주소로 넘어감", wait(lambda: video.loaded and win.url == outer and win.stream is not None, 60))
took = open_and_wait(f"{BASE}/hls/index.m3u8")
check("재생 목록(m3u8) 주소를 바로 엶", video.loaded and win.stream is None and abs(win.duration - LENGTH) < 1.5 and playing(),
      f"{took:.1f}초")
listing = f"{BASE}/list.m3u"
open_and_wait(listing)
check("영상 여러 개가 든 주소를 엶", video.loaded and win.url == listing and int(video.get("playlist-count", 0)) == 2
      and int(video.get("playlist-pos", -1)) == 0, f"{video.get('playlist-count')}개 {video.get('path')}")
win.step_playlist(1)
check("그 안에서 다음 영상으로", wait(lambda: int(video.get("playlist-pos", -1)) == 1
                              and str(video.get("path", "")).endswith("/hls/index.m3u8"), 20) and playing())
check("여러 개 가운데 보고 있는 것만 내려받음", plugin.target().url == f"{BASE}/hls/index.m3u8" and win.url == listing)
win.step_playlist(1)
pump(0.5)
check("마지막 영상에서는 더 넘어가지 않음", int(video.get("playlist-pos", -1)) == 1 and video.loaded)
win.step_playlist(-1)
check("이전 영상으로", wait(lambda: int(video.get("playlist-pos", -1)) == 0, 20))
check("주소가 아닌 것은 열지 않음", web.clean_url("file:///C:/Windows/win.ini") is None and web.clean_url("영화") is None)

# ---- 8. 인터넷 (--online) ----
if opts.online and YTDLP:
    tube = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
    took = open_and_wait(tube, 90)
    check("유튜브 영상을 엶 (yt-dlp)", video.loaded and win.via == "yt-dlp" and win.title == "Me at the zoo",
          f"{took:.1f}초 {win.title!r} {video._notice!r}")
    check("유튜브 영상이 재생됨", playing(2.0) and win.duration > 15)
    plugin.set_quality("480")
    saved = download(180)
    check("유튜브 영상을 내려받음", saved is not None and saved.is_file() and saved.stat().st_size > 100_000,
          f"{saved.name if saved else None}")
    plugin.set_quality("best")

# ---- 9. 받는 중에 닫기 ----
open_and_wait(slow)
for old in folder.glob("big*"):
    old.unlink()
state["slow"] = True
plugin.start()
job = plugin.job
wait(lambda: (job.progress.percent or 0) > 0, 60)
process = job._process
win.close()
pump(0.3)
check("닫으면 내려받기도 끝남", process.state() == QProcess.NotRunning)
check("확장 기능 오류 기록이 없음", not (out / "data" / "plugins.log").exists()
      or "Traceback" not in (out / "data" / "plugins.log").read_text(encoding="utf-8", errors="replace"))
server.shutdown()

print()
print("실패: " + ", ".join(failures) if failures else "모두 통과")
sys.exit(1 if failures else 0)
