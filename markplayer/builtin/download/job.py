"""내려받기 한 건. 받는 프로그램을 따로 띄우고, 그것이 내는 글을 읽어 얼마나 받았는지 알린다.

받는 프로그램은 둘이다.
  Job        yt-dlp. 조각 여러 개를 한꺼번에 받아 빠르고, 받다 만 조각을 남겨 두었다가 이어서 받는다.
             yt-dlp 가 알아낸 영상(유튜브 등)은 이것으로만 받을 수 있다.
  FfmpegJob  ffmpeg. yt-dlp 가 없을 때, 주소를 아는 영상(영상 파일의 주소, 플레이어가 페이지에서 찾아낸 영상)을
             다시 만들지 않고 그대로 옮겨 담는다. 이어받지는 못한다.
플레이어와 다른 프로세스에서 돈다: 받는 동안 재생이 끊기지 않고, 멈출 때는 그 프로세스만 끝내면 된다.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

QUALITIES = (("best", "가장 좋은 화질"), ("1080", "1080p"), ("720", "720p"), ("480", "480p"))
PROGRESS = "MPDL"       # yt-dlp 가 내는 글에서 진행 상황을 적은 줄의 표시
STAGE = "MPPP"          # 받은 뒤의 처리(합치기 등)를 알리는 줄의 표시
_FORMATS = re.compile(r"Downloading \d+ format\(s\): (\S+)")
_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


@dataclass
class Target:
    url: str                                        # yt-dlp 에 넘길 주소
    headers: dict = field(default_factory=dict)     # 그 주소를 받을 때 실을 헤더 (플레이어가 페이지에서 직접 찾아낸 영상일 때)
    name: str = ""                                  # 파일 이름으로 쓸 제목. 비우면 yt-dlp 가 알아낸 제목과 id 를 쓴다
    key: str = ""                                   # name 을 쓸 때 이름 뒤에 붙는 표시 (같은 영상이면 같은 값: 이어받기에 쓰인다)


def page_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]


def safe_name(title: str, limit: int = 90) -> str:
    """제목을 Windows 의 파일 이름으로 쓸 수 있게 다듬는다."""
    name = " ".join(_BAD_NAME.sub(" ", title).split()).strip(" .")
    return name[:limit].rstrip(" .") or "video"


def python_exe() -> str:
    """yt-dlp 를 돌릴 파이썬. 플레이어는 창 없는 pythonw 로 돌지만 글을 읽어 오려면 옆의 python 이 필요하다."""
    here = Path(sys.executable)
    console = here.with_name("python.exe")
    return str(console if here.name.lower() == "pythonw.exe" and console.is_file() else here)


def build_arguments(target: Target, folder: Path, quality: str, done_file: Path, merge: bool) -> list[str]:
    """yt-dlp 에 줄 인자. merge: ffmpeg 가 있어 따로 받은 영상과 소리를 합칠 수 있는지."""
    resolution = "res" if quality == "best" else f"res:{quality}"
    if target.name:
        template = f"{safe_name(target.name).replace('%', '%%')} [{target.key}].%(ext)s"
    else:
        template = "%(title).100B [%(id)s].%(ext)s"
    arguments = [
        "-m", "yt_dlp", "--ignore-config", "--no-update", "--no-playlist", "--newline", "--no-colors",
        "--progress-template", f"download:{PROGRESS}|%(progress.status)s|%(progress.downloaded_bytes)s|"
                               "%(progress.total_bytes)s|%(progress.total_bytes_estimate)s|"
                               "%(progress.fragment_index)s|%(progress.fragment_count)s|%(progress.speed)s",
        "--progress-template", f"postprocess:{STAGE}|%(progress.status)s|%(progress.postprocessor)s",
        "--print-to-file", "after_move:%(filepath)s", str(done_file),
        # ffmpeg 가 없으면 영상과 소리가 이미 합쳐진 것만 받는다 (화질이 낮을 수 있다)
        "--format", "bv*+ba/b" if merge else "b",
        "--format-sort", f"{resolution},ext:mp4:m4a",
        "--merge-output-format", "mp4",
        "--concurrent-fragments", "8", "--retries", "5", "--fragment-retries", "5",
        "--continue", "--no-overwrites", "--windows-filenames", "--socket-timeout", "25",
        "--paths", str(folder), "--output", template,
    ]
    for name, value in target.headers.items():
        arguments += ["--add-header", f"{name}:{value}"]
    return [*arguments, "--", target.url]


def ffmpeg_arguments(target: Target, output: Path) -> list[str]:
    """ffmpeg 에 줄 인자: 영상과 소리를 다시 만들지 않고(copy) mp4 하나에 옮겨 담는다."""
    headers = {str(name): str(value) for name, value in target.headers.items()}
    names = {name.lower(): name for name in headers}
    arguments = ["-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-nostats", "-progress", "pipe:1"]
    for option, name in (("-user_agent", "user-agent"), ("-referer", "referer")):
        if name in names:
            arguments += [option, headers.pop(names[name])]
    if headers:     # 쿠키 등. 조각으로 나뉜 영상이면 조각을 받을 때도 실린다
        arguments += ["-headers", "".join(f"{name}: {value}\r\n" for name, value in headers.items())]
    return [*arguments, "-i", target.url, "-sn", "-dn", "-c", "copy", "-movflags", "+faststart", "-f", "mp4", str(output)]


def file_name(target: Target) -> str:
    """ffmpeg 로 받을 때의 파일 이름 (yt-dlp 는 스스로 짓는다)."""
    name = target.name or Path(unquote(urlsplit(target.url).path)).stem
    return f"{safe_name(name)} [{target.key or page_key(target.url)}].mp4"


def percent_of(downloaded, total, estimate, fragment, fragments) -> float | None:
    """받은 비율(0~100). 조각으로 나뉜 영상(m3u8)은 크기 추정이 부정확해서 조각 수로 센다."""
    if total:
        return min(100.0, downloaded / total * 100)
    if fragments:
        return min(100.0, fragment / fragments * 100)
    if estimate:
        return min(100.0, downloaded / estimate * 100)
    return None


def speed_text(speed: float) -> str:
    for unit in ("B", "KB", "MB"):
        if speed < 1024:
            return f"{speed:.0f}{unit}/s" if unit == "B" else f"{speed:.1f}{unit}/s"
        speed /= 1024
    return f"{speed:.1f}GB/s"


class Progress:
    """yt-dlp 가 내는 글을 한 줄씩 받아 지금 상태를 정리한다."""

    def __init__(self) -> None:
        self.parts = 1              # 받을 파일 수 (영상과 소리가 따로면 2)
        self.part = 0               # 지금 받는 것이 몇 번째인지
        self.percent: float | None = None       # 전체에서 받은 비율
        self.speed = 0.0
        self.stage = "준비 중"
        self.already = False        # 전에 다 받아 둔 파일이었다

    def feed(self, line: str) -> bool:
        """한 줄을 읽는다. 상태가 바뀌었으면 True."""
        if line.startswith(PROGRESS + "|"):
            fields = line.split("|")
            if len(fields) < 8:
                return False
            numbers = [_number(value) for value in fields[2:8]]
            self.part = max(self.part, 1)
            self.stage = "받는 중"
            self.speed = numbers[5]
            inner = 100.0 if fields[1] == "finished" else percent_of(*numbers[:5])
            if inner is not None:
                self.percent = min(100.0, (min(self.part, self.parts) - 1 + inner / 100) / self.parts * 100)
            return True
        if line.startswith(STAGE + "|"):
            fields = line.split("|")
            if len(fields) >= 3 and fields[1] == "started" and fields[2] in ("Merger", "FixupM3u8", "VideoRemuxer"):
                self.stage = "합치는 중"
                return True
            return False
        match = _FORMATS.search(line)
        if match:
            self.parts = match.group(1).count("+") + 1
            return True
        if line.startswith("[download] Destination:"):
            self.part += 1
            return True
        if line.startswith("[download]") and "has already been downloaded" in line:
            self.already = True
            return True
        return False

    def feed_ffmpeg(self, line: str, duration: float) -> bool:
        """ffmpeg 가 -progress 로 내는 한 줄(이름=값)을 읽는다. duration: 영상의 길이 (얼마나 받았는지는 시간으로 센다)."""
        name, _, value = line.partition("=")
        if name in ("out_time_us", "out_time_ms"):      # 둘 다 100만분의 1초다 (뒤의 것은 이름이 잘못 붙었다)
            self.stage = "받는 중"
            if duration > 0 and value.lstrip("-").isdigit():
                self.percent = max(0.0, min(100.0, int(value) / 1_000_000 / duration * 100))
            return True
        if name == "progress" and value == "end":
            self.percent = 100.0
            return True
        return False

    def short(self) -> str:
        """조작 막대의 버튼에 넣을 짧은 글."""
        if self.stage == "합치는 중":
            return "합침"
        return f"{self.percent:.0f}%" if self.percent is not None else "…"

    def long(self) -> str:
        if self.stage != "받는 중":
            return self.stage
        text = "받는 중" if self.percent is None else f"받는 중 {self.percent:.0f}%"
        if self.parts > 1:
            text += f" ({min(max(self.part, 1), self.parts)}/{self.parts})"
        return text + (f" · {speed_text(self.speed)}" if self.speed else "")


def _number(text: str) -> float:
    try:
        return float(text)
    except ValueError:      # 모르는 값은 NA 로 온다
        return 0.0


class Job(QObject):
    """yt-dlp 로 받는다."""

    changed = Signal()                  # 진행 상황이 바뀜 (progress 를 읽는다)
    finished = Signal(bool, str)        # 성공 여부, 저장된 파일의 경로 또는 실패한 이유
    tool = "yt-dlp"

    def __init__(self, target: Target, folder: Path, quality: str = "best", parent=None):
        super().__init__(parent)
        self.target = target
        self.folder = folder
        self.quality = quality
        self.progress = Progress()
        self._errors: list[str] = []      # 받는 프로그램이 알려 준 오류
        self._last_line = ""              # 오류 쪽으로 나온 마지막 줄 (yt-dlp 가 뜨지도 못했을 때의 이유)
        self._buffers = {"out": b"", "err": b""}
        self._stopped = False
        self._done_file: Path | None = None     # 다 받으면 yt-dlp 가 저장한 파일의 경로를 여기에 적는다
        self._process = QProcess(self)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONIOENCODING", "utf-8")
        environment.insert("PYTHONUTF8", "1")
        self._process.setProcessEnvironment(environment)
        self._process.readyReadStandardOutput.connect(lambda: self._read("out"))
        self._process.readyReadStandardError.connect(lambda: self._read("err"))
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)

    def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(prefix="markplayer-download-", suffix=".txt")
        os.close(handle)
        self._done_file = Path(name)
        arguments = build_arguments(self.target, self.folder, self.quality, self._done_file, shutil.which("ffmpeg") is not None)
        self._process.start(python_exe(), arguments)

    def stop(self) -> None:
        """그만 받는다. finished 는 나오지 않는다."""
        if self._stopped:
            return
        self._stopped = True
        self._process.blockSignals(True)
        pid = self._process.processId()
        if pid:     # yt-dlp 가 띄운 ffmpeg 까지 함께 끝낸다
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except (OSError, subprocess.SubprocessError):
                pass
        self._process.kill()
        self._process.waitForFinished(2000)
        self._clean(stopped=True)

    def _clean(self, stopped: bool) -> None:
        """받는 동안 만든 것을 치운다. 받다 만 조각(.part)은 남긴다: 다시 받으면 yt-dlp 가 이어서 받는다."""
        if self._done_file is not None:
            self._done_file.unlink(missing_ok=True)

    def _read(self, channel: str) -> None:
        data = self._process.readAllStandardOutput() if channel == "out" else self._process.readAllStandardError()
        *lines, self._buffers[channel] = (self._buffers[channel] + bytes(data)).split(b"\n")
        changed = False
        for raw in lines:
            line = raw.decode("utf-8", "replace").strip()
            if channel == "err":
                if line.startswith("ERROR:"):
                    self._errors.append(line.removeprefix("ERROR:").strip())
                elif line and not line.startswith("WARNING:"):
                    self._last_line = line
            elif self._feed(line):
                changed = True
        if changed:
            self.changed.emit()

    def _feed(self, line: str) -> bool:
        return self.progress.feed(line)

    def _on_error(self, error) -> None:
        if error == QProcess.FailedToStart and not self._stopped:
            self._stopped = True
            self._clean(stopped=True)
            self.finished.emit(False, f"{self.tool} 를 실행하지 못했습니다")

    def _on_finished(self, code: int, _status) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._read("out")
        self._read("err")
        saved = self._saved(code)
        self._clean(stopped=False)
        if saved is not None:
            self.finished.emit(True, str(saved))
        elif "No module named" in self._last_line and "yt_dlp" in self._last_line:
            self.finished.emit(False, "yt-dlp 가 설치되어 있지 않습니다")
        else:
            reason = self._errors[-1] if self._errors else self._last_line
            self.finished.emit(False, reason[:300] or f"{self.tool} 가 오류로 끝났습니다 ({code})")

    def _saved(self, code: int) -> Path | None:
        """다 받은 파일. 실패했으면 None."""
        try:
            lines = [line for line in self._done_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        except OSError:
            lines = []
        return Path(lines[-1]) if code == 0 and lines and Path(lines[-1]).is_file() else None


class FfmpegJob(Job):
    """ffmpeg 로 받는다: yt-dlp 가 없을 때. 주소를 아는 영상만 받을 수 있다."""

    tool = "ffmpeg"

    def __init__(self, target: Target, folder: Path, duration: float = 0.0, parent=None):
        super().__init__(target, folder, parent=parent)
        self.duration = duration                    # 영상의 길이 (초). 모르면 얼마나 받았는지 알 수 없다
        self.output = folder / file_name(target)
        self._part = self.output.with_name(self.output.name + ".part")

    def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        if self.output.is_file():       # 전에 받아 둔 것
            self.progress.already = True
            QTimer.singleShot(0, self._already)
            return
        self._process.start("ffmpeg", ffmpeg_arguments(self.target, self._part))

    def _already(self) -> None:
        if not self._stopped:
            self._stopped = True
            self.finished.emit(True, str(self.output))

    def _feed(self, line: str) -> bool:
        return self.progress.feed_ffmpeg(line, self.duration)

    def _clean(self, stopped: bool) -> None:
        self._part.unlink(missing_ok=True)      # ffmpeg 는 이어받지 못한다. 받다 만 것은 지운다

    def _saved(self, code: int) -> Path | None:
        if code != 0 or not self._part.is_file() or self._part.stat().st_size == 0:
            return None
        try:
            self._part.replace(self.output)
        except OSError as error:
            self._errors.append(str(error))
            return None
        return self.output
