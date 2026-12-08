"""내려받기: 보고 있는 인터넷 영상을 파일로 받는다 (Ctrl+D).

인터넷 영상을 볼 때만 조작 막대에 버튼이 생긴다. 받는 동안에는 그 버튼에 얼마나 받았는지가 나온다.
받는 일은 따로 띄운 프로그램이 한다 (job.py): yt-dlp 가 있으면 그것으로 (빠르고 이어받는다), 없으면 ffmpeg 로.
yt-dlp 는 없어도 된다. 다만 yt-dlp 가 알아낸 영상(유튜브 등)은 yt-dlp 로만 받을 수 있다.
플레이어가 페이지에서 직접 찾아낸 영상(api.stream)은 그 주소와 헤더를 넘겨 받는다.
"""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFileDialog

from ...plugin_api import Plugin as BasePlugin
from .job import QUALITIES, FfmpegJob, Job, Target, page_key

ICON = ""         # Windows 아이콘 글꼴(Segoe MDL2 Assets)의 '내려받기'
MENU = "내려받기"
DEFAULTS = {
    "folder": "",       # 비워 두면 동영상 폴더 아래 MarkPlayer
    "quality": "best",  # best | 1080 | 720 | 480
}


class Plugin(BasePlugin):
    def activate(self, api) -> None:
        self.api = api
        api.settings.set_defaults(DEFAULTS)
        self.job: Job | None = None
        self.job_title = ""
        self.last_file: Path | None = None
        self.act_start = api.add_action("보고 있는 영상 내려받기", self.start, shortcut="Ctrl+D", menu=MENU)
        self.act_stop = api.add_action("내려받기 중지", self.stop, menu=MENU)
        api.add_action("내려받은 폴더 열기", self.open_folder, menu=MENU)
        api.add_action("저장할 폴더 바꾸기…", self.choose_folder, menu=MENU)
        self.quality_actions = {
            value: api.add_action(f"받을 화질 (yt-dlp): {label}", lambda v=value: self.set_quality(v), menu=MENU, checkable=True)
            for value, label in QUALITIES
        }
        self.button = api.add_control_button("100%", "", self.on_button)
        self.button.setAutoRaise(True)
        self._text_font = QFont(self.button.font())
        self._icon_font = QFont("Segoe MDL2 Assets", 12)
        self.button.setFixedWidth(self.button.sizeHint().width())     # 받는 동안 글자가 바뀌어도 옆의 것들이 밀리지 않게
        api.on("url-loaded", lambda _url: self.refresh())
        api.on("file-loaded", lambda _path: self.refresh())
        api.on("duration", lambda _seconds: self.refresh())
        self.set_quality(str(api.settings["quality"]))
        self.refresh()

    def deactivate(self) -> None:
        if self.job is not None:        # 받다 만 조각은 남는다. 다시 받으면 이어진다
            self.job.stop()
            self.job = None

    # ---- 설정 ----------------------------------------------------------------

    def folder(self) -> Path:
        chosen = str(self.api.settings["folder"] or "")
        return Path(chosen) if chosen else Path.home() / "Videos" / "MarkPlayer"

    def choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self.api.window, "내려받은 영상을 둘 폴더", str(self.folder()))
        if chosen:
            self.api.settings["folder"] = chosen
            self.refresh()

    def open_folder(self) -> None:
        if self.last_file is not None and self.last_file.is_file():     # 방금 받은 파일을 골라 둔 채로 연다
            subprocess.Popen(["explorer", "/select,", str(self.last_file)])
            return
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)

    def set_quality(self, quality: str) -> None:
        if quality not in self.quality_actions:
            quality = "best"
        self.api.settings["quality"] = quality
        for value, action in self.quality_actions.items():
            action.setChecked(value == quality)

    # ---- 받기 ----------------------------------------------------------------

    def watching_online(self) -> bool:
        api = self.api
        return api.url is not None and (api.has_video or api.duration > 0)

    @staticmethod
    def has_ytdlp() -> bool:
        if os.environ.get("MARKPLAYER_NO_YTDLP"):       # 시험: yt-dlp 가 없는 PC 처럼 군다
            return False
        return importlib.util.find_spec("yt_dlp") is not None

    def target(self) -> Target:
        """지금 보는 영상을 받으려면 받는 프로그램에 무엇을 넘겨야 하는지."""
        api = self.api
        stream = api.stream
        if stream:      # 플레이어가 페이지에서 직접 찾아낸 영상: 그 영상 주소와, 받는 데 필요한 헤더
            return Target(stream["url"], dict(stream.get("headers") or {}), stream.get("title") or api.title, page_key(api.url))
        entry = str(api.get_property("path", "") or "").removeprefix("ytdl://")
        in_list = int(api.get_property("playlist-count", 1) or 1) > 1      # 여러 개가 든 주소면 지금 보는 것 하나만 받는다
        return Target(entry if in_list and entry else api.url)

    def make_job(self):
        """지금 보는 영상을 받을 일을 만든다. 받을 수 없으면 (None, 이유)."""
        api = self.api
        if self.has_ytdlp():
            return Job(self.target(), self.folder(), str(api.settings["quality"])), ""
        if api.via == "yt-dlp":
            return None, "yt-dlp 가 알아낸 영상은 yt-dlp 가 있어야 받을 수 있습니다"
        if shutil.which("ffmpeg") is None:
            return None, "내려받으려면 ffmpeg 나 yt-dlp 가 필요합니다"
        return FfmpegJob(self.target(), self.folder(), api.duration), ""

    def start(self) -> None:
        api = self.api
        if self.job is not None:
            api.show_text(f"이미 받고 있습니다: {self.job.progress.long()}", 2500)
            return
        if not self.watching_online():
            api.show_text("인터넷 영상을 보고 있을 때 내려받을 수 있습니다", 2500)
            return
        job, reason = self.make_job()
        if job is None:
            api.show_text(reason, 4000)
            return
        self.job_title = api.title
        self.job = job
        self.job.changed.connect(self.refresh)
        self.job.finished.connect(self.on_finished)
        self.job.start()
        api.show_text(f"내려받기 시작: {self.job_title}", 2500)
        self.refresh()

    def stop(self) -> None:
        if self.job is None:
            return
        resumable = self.job.tool == "yt-dlp"
        self.job.stop()
        self.job.deleteLater()
        self.job = None
        self.api.show_text("내려받기를 멈췄습니다" + (" (다시 받으면 이어서 받습니다)" if resumable else ""), 3000)
        self.refresh()

    def on_finished(self, ok: bool, text: str) -> None:
        job, self.job = self.job, None
        if job is None:
            return
        job.deleteLater()
        if ok:
            self.last_file = Path(text)
            words = "이미 받아 둔 영상입니다" if job.progress.already else "내려받았습니다"
            self.api.show_text(f"{words}: {self.last_file.name}", 4000)
        else:
            self.api.show_text(f"내려받지 못했습니다: {text}", 6000)
            self.api.log(f"내려받기 실패 ({job.target.url}): {text}")
        self.refresh()

    def on_button(self) -> None:
        if self.job is None:
            self.start()
        else:
            self.api.show_text(f"{self.job.progress.long()} · 멈추려면 메뉴 → 내려받기 → 내려받기 중지", 3000)

    def refresh(self) -> None:
        """메뉴와 버튼을 지금 상태에 맞춘다."""
        running = self.job is not None
        online = self.watching_online()
        self.act_start.setEnabled(online and not running)
        self.act_stop.setEnabled(running)
        self.button.setVisible(online or running)      # 파일을 볼 때는 조작 막대에 나오지 않는다
        if running:
            self.button.setFont(self._text_font)
            self.button.setText(self.job.progress.short())
            self.button.setToolTip(f"{self.job.progress.long()}\n{self.job_title}\n멈추려면 메뉴 → 내려받기 → 내려받기 중지")
        else:
            self.button.setFont(self._icon_font)
            self.button.setText(ICON)
            self.button.setToolTip(f"보고 있는 영상 내려받기 (Ctrl+D)\n저장하는 곳: {self.folder()}")
