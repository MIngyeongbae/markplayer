"""지금 화면을 그림 파일로 저장하는 확장 기능. 확장 기능을 만드는 법을 보여 주는 예제다 (docs/PLUGINS.md).

쓰려면 이 폴더(screenshot)를 %LOCALAPPDATA%\\MarkPlayer\\plugins 에 복사하고,
플레이어에서 우클릭 → 보기 → 확장 기능 관리 에서 켠다.
"""
import os
import re
from pathlib import Path

from markplayer.plugin_api import Plugin as Base


class Plugin(Base):
    def activate(self, api):
        self.api = api
        api.settings.set_defaults({"folder": ""})          # 비워 두면 사진 폴더 아래 MarkPlayer
        api.add_action("지금 화면을 그림으로 저장", self.save, shortcut="Ctrl+S", menu="화면 저장")
        api.add_action("저장한 폴더 열기", self.open_folder, menu="화면 저장")

    def folder(self) -> Path:
        chosen = self.api.settings["folder"]
        return Path(chosen) if chosen else Path.home() / "Pictures" / "MarkPlayer"

    def save(self):
        api = self.api
        frame = api.current_frame()                        # 자막과 표시가 빠진 원본 크기의 그림 (PIL.Image)
        if frame is None:
            api.show_text("저장할 화면이 없습니다")
            return None
        seconds = int(api.position)
        stamp = f"{seconds // 3600:02d}-{seconds % 3600 // 60:02d}-{seconds % 60:02d}"
        title = re.sub(r'[\\/:*?"<>|]', "_", api.path.stem if api.path else "화면")[:80]
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        target, number = folder / f"{title} {stamp}.png", 2
        while target.exists():                             # 같은 자리에서 또 저장하면 번호를 붙인다
            target = folder / f"{title} {stamp} ({number}).png"
            number += 1
        frame.save(target)
        api.show_text(f"저장했습니다: {target.name}")
        return target

    def open_folder(self):
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        os.startfile(folder)
