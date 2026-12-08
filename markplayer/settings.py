"""설정과 데이터 폴더. 설정은 %LOCALAPPDATA%\\MarkPlayer\\settings.json 에 저장한다."""
from __future__ import annotations

import copy
import json
import os
import time
from pathlib import Path

APP_NAME = "MarkPlayer"

DEFAULTS: dict = {
    "volume": 100,
    "mute": False,
    "sub_scale": 1.0,          # 자막 크기 배율
    "sub_pos": 100,            # 자막 세로 위치 (100 = 맨 아래)
    "sub_codepage": "cp949",   # UTF-8 이 아닌 자막 파일을 읽을 때 쓰는 인코딩
    "sub_lang": "ko",          # 먼저 고를 자막 언어
    "hwdec": True,             # 그래픽카드로 디코딩 (끄면 CPU 로 푼다: 그래픽카드 메모리를 덜 쓰고 CPU 를 더 쓴다)
    "display_sync": True,      # 프레임을 모니터 주사율에 맞춰 내보낸다 (끄면 소리 시계에 맞춘다)
    "deinterlace": True,       # 인터레이스 영상(방송 녹화, DVD)의 빗살 무늬를 자동으로 없앤다
    "light_render": False,     # 화면 처리를 가볍게 (내장 그래픽처럼 약한 PC 에서 4K 가 버거울 때)
    "single_instance": True,   # 파일을 열 때 새 창을 띄우지 않고 떠 있는 창에서 연다
    "auto_hide_controls": True,  # 재생 중 마우스를 가만히 두면 조작 막대와 커서를 숨긴다
    "show_menu_bar": False,    # 위쪽 메뉴 막대 (꺼 두면 우클릭 메뉴와 ☰ 버튼으로 쓴다)
    "plugins": {},             # 확장 기능: {id: {"enabled": 켜짐 여부, "data": 그 확장 기능의 설정}}
    "web_ytdlp": True,         # 플레이어가 직접 못 찾은 페이지를 yt-dlp 로도 열어 본다 (설치되어 있을 때만)
    "web_quality": "best",     # yt-dlp 로 연 영상의 화질: best 또는 세로 크기 (web.QUALITIES)
    "web_titles": {},          # 최근에 본 인터넷 영상의 제목 {주소: 제목}. 최근 목록에 보인다
    "recent": [],              # 최근에 연 파일과 인터넷 주소
    "last_dir": "",
    "window": None,            # [x, y, w, h]
}

# 0.1 에서는 AI 설정이 맨 바깥에 있었다. AI 가 확장 기능이 되면서 그 확장 기능의 설정으로 옮긴다.
_LEGACY_AI = {"ai_provider": "provider", "ai_model": "model", "ai_effort": "effort", "ai_auto_ask": "auto_ask",
              "ai_panel_width": "panel_width"}


def _migrate(values: dict) -> dict:
    old = {new: values.pop(key) for key, new in _LEGACY_AI.items() if key in values}
    if old:
        plugins = values.setdefault("plugins", {})
        if isinstance(plugins, dict):
            entry = plugins.setdefault("ai", {})
            data = entry.setdefault("data", {}) if isinstance(entry, dict) else {}
            for key, value in old.items():
                data.setdefault(key, value)
    return values


def data_dir() -> Path:
    base = os.environ.get("MARKPLAYER_DATA")
    if not base:
        base = os.path.join(os.environ.get("LOCALAPPDATA") or str(Path.home()), APP_NAME)
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def sub_dir(name: str) -> Path:
    path = data_dir() / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def prune(folder: Path, keep: int = 0, max_age_days: float = 0) -> None:
    """오래된 항목을 지운다. keep 개만 남기거나, max_age_days 보다 오래된 것을 지운다."""
    import shutil

    try:
        items = sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return
    now = time.time()
    for index, item in enumerate(items):
        too_many = keep and index >= keep
        too_old = max_age_days and now - item.stat().st_mtime > max_age_days * 86400
        if too_many or too_old:
            if item.is_dir():
                shutil.rmtree(item, ignore_errors=True)
            else:
                item.unlink(missing_ok=True)


class Settings:
    def __init__(self, values: dict | None = None, path: Path | None = None):
        self._values = copy.deepcopy(DEFAULTS)
        self._path = path
        for key, value in _migrate(dict(values or {})).items():
            if key not in DEFAULTS:
                continue
            if isinstance(DEFAULTS[key], dict) and isinstance(value, dict):
                self._values[key].update(value)
            else:
                self._values[key] = value

    @classmethod
    def load(cls) -> "Settings":
        path = data_dir() / "settings.json"
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            values = {}
        return cls(values if isinstance(values, dict) else {}, path)

    def save(self) -> None:
        if self._path is None:
            return
        tmp = self._path.with_suffix(".tmp")
        # 확장 기능이 JSON 으로 못 적는 값을 넣어도 설정 전체가 날아가지 않게 글자로 바꿔 적는다
        tmp.write_text(json.dumps(self._values, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        tmp.replace(self._path)

    def __getitem__(self, key: str):
        return self._values[key]

    def __setitem__(self, key: str, value) -> None:
        self._values[key] = value

    def add_recent(self, path: str, limit: int = 10, title: str = "") -> None:
        """최근 목록의 맨 앞에 넣는다. title: 인터넷 주소일 때 목록에 보일 제목."""
        recent = [p for p in self._values["recent"] if p != path]
        self._values["recent"] = [path, *recent][:limit]
        titles = self._values["web_titles"] if isinstance(self._values["web_titles"], dict) else {}
        if title:
            titles[path] = title[:200]
        self._values["web_titles"] = {key: value for key, value in titles.items() if key in self._values["recent"]}
