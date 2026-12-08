"""인터넷 주소(URL)를 여는 데 쓰는 것들: 주소 알아보기, yt-dlp 찾기, 인증서 묶음, 페이지에서 영상 찾기 실행.

주소를 재생하는 것은 mpv 엔진이다. 차례로 이렇게 해 본다 (STAGES).
  direct   영상 파일의 주소(mp4, m3u8)면 엔진이 바로 연다
  page     페이지의 글을 읽어 그 안의 영상 주소를 찾는다 (pagescan.py)
  yt-dlp   있고 켜 두었으면, 엔진 안의 ytdl_hook 이 yt-dlp 를 실행해 알아낸다. 유튜브처럼 주소를 감추는 사이트에 쓴다
  browser  브라우저를 띄워 받아 가는 영상 주소를 잡는다 (pagescan.py)
기본은 플레이어가 직접 찾는 것이다. yt-dlp 는 없어도 되는 보조다: 사이트가 바뀌면 한동안 못 쓰게 되는 일이 잦으므로
거기에 기대지 않는다. 없거나 꺼 두었거나 막혔으면 그 단계만 건너뛴다.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

ROOT = Path(__file__).resolve().parent.parent
MAX_URL = 8192
STAGES = ("direct", "page", "yt-dlp", "browser")       # 주소를 여는 차례. 앞의 것이 못 열면 다음 것

# 인터넷 영상의 화질. 값은 영상의 세로 크기 (이 크기 이하에서 가장 좋은 것을 고른다)
QUALITIES = (("best", "가장 좋은 화질"), ("2160", "4K (2160p)"), ("1080", "1080p"), ("720", "720p"), ("480", "480p"))

# 영상 파일의 주소를 바로 열 때 보내는 브라우저 이름. 엔진의 기본값("libmpv")은 막아 둔 서버가 있다
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")

_URL = re.compile(r"https?://[^\s<>\"'`]+", re.IGNORECASE)
_BARE = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}(?::\d+)?(?:[/?#]\S*)?$", re.IGNORECASE)


# ---- 주소 -------------------------------------------------------------------

def is_url(text) -> bool:
    """http(s) 주소인지. 다른 종류(file:, edl: 등)는 주소로 치지 않는다: 끌어다 놓은 글이 엔진에 그대로 넘어가지 않게."""
    if not isinstance(text, str) or not text or len(text) > MAX_URL or any(c.isspace() or ord(c) < 32 for c in text):
        return False
    try:
        parts = urlsplit(text)
        return parts.scheme.lower() in ("http", "https") and bool(parts.hostname)
    except ValueError:
        return False


def find_url(text) -> str | None:
    """붙여 넣거나 끌어다 놓은 글에서 첫 번째 주소를 꺼낸다."""
    if not isinstance(text, str):
        return None
    match = _URL.search(text[:MAX_URL * 2])
    if match is None:
        return None
    url = match.group(0).rstrip(".,;")
    return url if is_url(url) else None


def clean_url(text) -> str | None:
    """사람이 손으로 넣은 글을 주소로 바꾼다. 'youtube.com/watch?v=..' 처럼 앞을 빼고 넣어도 받는다."""
    if not isinstance(text, str):
        return None
    text = text.strip().strip("\"'<>")
    found = find_url(text)
    if found:
        return found
    if _BARE.match(text) and is_url("https://" + text):
        return "https://" + text
    return None


def short(url: str, limit: int = 72) -> str:
    """화면에 보일 짧은 주소: 앞의 https:// 를 떼고, 길면 줄인다."""
    try:
        parts = urlsplit(url)
        text = parts.netloc + parts.path + (f"?{parts.query}" if parts.query else "")
    except ValueError:
        text = url
    text = text.removeprefix("www.")
    return text if len(text) <= limit else text[:limit - 1] + "…"


def ytdl_format(quality) -> str:
    """엔진의 ytdl-format 에 줄 값. 빈 글이면 엔진의 기본값(가장 좋은 화질)."""
    quality = str(quality)
    if not quality.isdigit():
        return ""
    return f"bestvideo*[height<=?{quality}]+bestaudio/best[height<=?{quality}]/best"


def script_opts(options: dict[str, str]) -> str:
    """엔진의 script-opts 에 줄 글. 값에 쉼표나 한글이 있어도 되게 길이를 적는 방식(%n%)으로 싼다."""
    return ",".join(f"{key}=%{len(value.encode('utf-8'))}%{value}" for key, value in options.items())


# ---- 바깥 프로그램 -----------------------------------------------------------

def find_ytdlp() -> str | None:
    """yt-dlp 실행 파일. 없으면 None (없어도 된다). pip 는 파이썬 옆의 Scripts 폴더에 만들어 둔다
    (가상환경, 사용자 설치, 파이썬 본체 순으로 찾는다)."""
    if os.environ.get("MARKPLAYER_NO_YTDLP"):       # 시험: yt-dlp 가 없는 PC 처럼 군다
        return None
    name = "yt-dlp.exe" if os.name == "nt" else "yt-dlp"
    here = Path(sys.executable).parent
    folders = [here, here / "Scripts"]
    for scheme in ("", f"{os.name}_user"):
        try:
            folders.append(Path(sysconfig.get_path("scripts", scheme) if scheme else sysconfig.get_path("scripts")))
        except (KeyError, TypeError):
            pass
    folders.append(Path(sys.base_prefix) / "Scripts")
    for folder in folders:
        if (folder / name).is_file():
            return str(folder / name)
    return shutil.which("yt-dlp")


def python_exe() -> str:
    """따로 띄울 파이썬. 플레이어는 창 없는 pythonw 로 돌지만, 글을 주고받으려면 옆의 python 이 필요하다."""
    here = Path(sys.executable)
    console = here.with_name("python.exe")
    return str(console if here.name.lower() == "pythonw.exe" and console.is_file() else here)


def ca_bundle(folder: Path) -> str | None:
    """https 주소를 열 때 엔진에 넘길 인증서 묶음 파일. certifi 가 없으면 None (엔진의 기본 동작).

    엔진은 Windows 의 인증서 저장소를 보는데, Windows 는 한 번이라도 쓴 적이 있는 발급 기관만 거기에 넣어 둔다.
    그래서 처음 가 보는 사이트가 '인증서를 확인할 수 없다'며 열리지 않는 일이 있다 (브라우저는 자기 목록을 따로 들고 있다).
    certifi 의 목록(모질라가 관리한다)에 Windows 저장소의 것(회사에서 넣어 둔 것 등)을 더해 넘긴다.
    """
    try:
        import certifi
        text = Path(certifi.where()).read_text(encoding="utf-8")
    except Exception:
        return None
    extra: dict[str, None] = {}
    try:
        import ssl
        for der, encoding, trust in ssl.enum_certificates("ROOT"):
            if encoding == "x509_asn" and (trust is True or "1.3.6.1.5.5.7.3.1" in trust):   # 서버 확인에 쓰는 것만
                extra[ssl.DER_cert_to_PEM_cert(der)] = None
    except Exception:       # Windows 가 아니거나 저장소를 읽지 못함
        pass
    text = text.rstrip() + "\n" + "".join(extra)
    target = folder / "ca-bundle.pem"
    try:
        if not target.is_file() or target.read_text(encoding="utf-8") != text:
            tmp = target.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(target)
    except OSError:
        return None
    return str(target)


def can_use_browser() -> bool:
    """브라우저를 띄워 페이지에서 영상을 찾을 수 있는지 (playwright 패키지가 있어야 한다)."""
    import importlib.util
    try:
        return importlib.util.find_spec("playwright") is not None
    except (ImportError, ValueError):
        return False


def kill_tree(pid: int) -> None:
    """프로세스와 그것이 띄운 것들(브라우저, ffmpeg)을 함께 끝낸다."""
    if not pid:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


# ---- 페이지에서 영상 찾기 ------------------------------------------------------

class PageScan(QObject):
    """pagescan.py 를 따로 띄운 파이썬에서 돌린다. 브라우저까지 띄우는 일이라 플레이어와 한 프로세스에 두지 않는다.

    끝나면 finished(물어본 주소, 찾은 것 또는 None, 못 찾은 이유) 가 나온다. 찾은 것은
    {"url": 영상 주소, "headers": {요청에 실을 헤더}, "title": 제목, "kind": "hls" | "dash" | "file", "via": "page" | "browser"}.
    """

    finished = Signal(str, object, str)
    status = Signal(str, str)           # 물어본 주소, 지금 하는 일

    def __init__(self, profile: Path, parent=None):
        super().__init__(parent)
        self.profile = profile          # 브라우저의 로그인 정보를 둘 폴더
        self._process: QProcess | None = None
        self._url = ""
        self.mode = ""                  # 마지막으로 찾은 방법: page | browser | show
        self._buffer = b""
        self._result: dict | None = None
        self._error = ""

    def is_running(self) -> bool:
        return self._process is not None

    def start(self, url: str, mode: str) -> None:
        """url 의 페이지에서 영상을 찾는다.

        mode: "page" 페이지의 글을 읽는다 / "browser" 화면 없는 브라우저로 찾는다 /
              "show" 브라우저 창을 보이게 띄워 사용자가 직접 로그인하고 재생하게 한다.
        """
        self.cancel()
        self._url, self._buffer, self._result, self._error = url, b"", None, ""
        self.mode = mode
        process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONIOENCODING", "utf-8")
        environment.insert("PYTHONPATH", str(ROOT))
        process.setProcessEnvironment(environment)
        process.setWorkingDirectory(str(ROOT))
        process.setProcessChannelMode(QProcess.SeparateChannels)
        process.readyReadStandardOutput.connect(lambda p=process: self._read(p))
        process.finished.connect(lambda *_, p=process: self._done(p))
        process.errorOccurred.connect(lambda error, p=process: self._failed_to_start(p, error))
        self._process = process
        arguments = ["-m", "markplayer.pagescan", url, "--profile", str(self.profile)]
        timeout = os.environ.get("MARKPLAYER_SCAN_TIMEOUT")     # 시험에서 기다리는 시간을 줄일 때
        if timeout:
            arguments += ["--timeout", timeout]
        arguments += ["--show"] if mode == "show" else ["--only", mode]
        process.start(python_exe(), arguments)

    def cancel(self) -> None:
        """찾는 것을 그만둔다 (다른 것을 열 때). finished 는 나오지 않는다."""
        process, self._process = self._process, None
        if process is None:
            return
        process.blockSignals(True)
        kill_tree(process.processId())
        process.kill()
        process.waitForFinished(1000)
        process.deleteLater()

    def _read(self, process: QProcess) -> None:
        if process is not self._process:
            return
        self._buffer += bytes(process.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            try:
                message = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if not isinstance(message, dict):
                continue
            if isinstance(message.get("status"), str):
                self.status.emit(self._url, message["status"])
            if isinstance(message.get("error"), str):
                self._error = message["error"]
            stream = message.get("stream")
            if isinstance(stream, dict) and is_url(stream.get("url")):
                headers = stream.get("headers")
                self._result = {
                    "url": stream["url"],
                    "headers": {str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else {},
                    "title": str(stream.get("title") or ""),
                    "kind": str(stream.get("kind") or ""),
                    "via": str(stream.get("via") or ""),
                }

    def _done(self, process: QProcess) -> None:
        if process is not self._process:
            return
        self._read(process)
        self._process = None
        process.deleteLater()
        self.finished.emit(self._url, self._result, "" if self._result else (self._error or "페이지에서 영상을 찾지 못했습니다"))

    def _failed_to_start(self, process: QProcess, error) -> None:
        if process is not self._process or error != QProcess.FailedToStart:
            return
        self._process = None
        process.deleteLater()
        self.finished.emit(self._url, None, "페이지를 살펴볼 파이썬을 실행하지 못했습니다")
