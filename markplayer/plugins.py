"""확장 기능을 찾고, 켜고, 끈다.

확장 기능 하나는 폴더 하나다. 폴더에는 plugin.json(이름과 설명)과 __init__.py(`Plugin` 클래스)가 있다.

  기본 확장 기능 : markplayer/builtin/<이름>/            처음부터 켜져 있다
  사용자가 넣은 것: %LOCALAPPDATA%\\MarkPlayer\\plugins\\<이름>/   사용자가 켜기 전에는 실행하지 않는다

확장 기능은 이 PC 에서 프로그램처럼 실행되는 코드라서, 폴더에 넣기만 해서는 돌지 않게 했다.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import re
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

from .plugin_api import API_VERSION, PlayerApi, Plugin, PluginSettings
from .settings import data_dir, sub_dir

MANIFEST = "plugin.json"
BUILTIN_DIR = Path(__file__).resolve().parent / "builtin"
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")
MAX_ERRORS = 10             # 한 번 실행하는 동안 오류가 이만큼 나면 그 확장 기능을 끈다
LOG_LIMIT = 512 * 1024


class ManifestError(ValueError):
    pass


@dataclass
class PluginInfo:
    id: str
    name: str
    folder: Path
    builtin: bool
    version: str = ""
    description: str = ""
    author: str = ""
    api: int = API_VERSION
    problem: str = ""               # 불러올 수 없는 이유 (plugin.json 문제). 비어 있으면 정상
    error: str = ""                 # 켜다가, 또는 돌다가 난 오류
    active: bool = False
    error_count: int = 0
    instance: Plugin | None = None
    api_object: PlayerApi | None = None


def read_manifest(folder: Path, builtin: bool = False) -> PluginInfo:
    """plugin.json 을 읽는다. 잘못됐으면 ManifestError."""
    path = folder / MANIFEST
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    except OSError as error:
        raise ManifestError(f"{MANIFEST} 을 읽지 못했습니다: {error}") from None
    except ValueError as error:
        raise ManifestError(f"{MANIFEST} 이 올바른 JSON 이 아닙니다: {error}") from None
    if not isinstance(raw, dict):
        raise ManifestError(f"{MANIFEST} 의 내용이 사전({{...}})이 아닙니다")
    plugin_id = raw.get("id")
    if not isinstance(plugin_id, str) or not ID_PATTERN.match(plugin_id):
        raise ManifestError("id 는 영어 소문자, 숫자, -, _ 로 2~40자여야 합니다")
    api = raw.get("api")
    if not isinstance(api, int) or isinstance(api, bool):
        raise ManifestError('api 에 이 확장 기능이 맞춘 버전 숫자를 적어야 합니다 (예: "api": 1)')
    info = PluginInfo(
        id=plugin_id, folder=folder, builtin=builtin, api=api,
        name=str(raw.get("name") or plugin_id)[:60],
        version=str(raw.get("version") or "")[:20],
        description=str(raw.get("description") or "")[:300],
        author=str(raw.get("author") or "")[:60],
    )
    if api > API_VERSION:
        info.problem = f"더 새로운 플레이어가 필요합니다 (확장 기능 api {api}, 이 플레이어 {API_VERSION})"
    elif api < 1:
        info.problem = f"api 버전이 올바르지 않습니다: {api}"
    elif not (folder / "__init__.py").is_file():
        info.problem = "__init__.py 가 없습니다"
    return info


def discover(builtin_dir: Path, user_dir: Path | None) -> list[PluginInfo]:
    """두 폴더에서 확장 기능을 찾는다. 읽지 못한 것도 이유와 함께 목록에 넣는다."""
    found: list[PluginInfo] = []
    seen: set[str] = set()
    for base, builtin in ((builtin_dir, True), (user_dir, False)):
        if base is None or not base.is_dir():
            continue
        for folder in sorted(p for p in base.iterdir() if p.is_dir() and p.name[:1] not in "._"):
            if not (folder / MANIFEST).is_file():
                if builtin:
                    continue
                info = PluginInfo(id=folder.name.lower(), name=folder.name, folder=folder, builtin=False,
                                  problem=f"{MANIFEST} 이 없습니다")
            else:
                try:
                    info = read_manifest(folder, builtin)
                except ManifestError as error:
                    info = PluginInfo(id=folder.name.lower(), name=folder.name, folder=folder, builtin=builtin,
                                      problem=str(error))
            if info.id in seen:
                info.problem = info.problem or "같은 id 의 확장 기능이 이미 있습니다"
                info.id = f"{info.id}@{folder.name}"
            seen.add(info.id)
            found.append(info)
    return found


class PluginManager(QObject):
    changed = Signal()              # 목록이나 상태가 바뀜
    _to_main = Signal(object)

    def __init__(self, window, settings, builtin_dir: Path = BUILTIN_DIR, user_dir: Path | None = None):
        super().__init__(window)
        self.window = window
        self.settings = settings
        self.builtin_dir = builtin_dir
        self.user_dir = user_dir if user_dir is not None else sub_dir("plugins")
        self.plugins: list[PluginInfo] = []
        self._to_main.connect(self._call_on_main)       # 다른 스레드에서 보내면 화면 스레드에서 실행된다

    # ---- 목록 ----------------------------------------------------------------

    def load(self) -> None:
        """확장 기능을 찾아, 켜 두기로 한 것을 켠다."""
        self.plugins = discover(self.builtin_dir, self.user_dir)
        for info in self.plugins:
            if self.is_enabled(info):
                self._activate(info)
        self.changed.emit()

    def rescan(self) -> None:
        """폴더를 다시 읽는다. 켜져 있는 것은 그대로 두고, 나머지는 새로 읽은 내용으로 바꾼다."""
        active = {info.id: info for info in self.plugins if info.active}
        merged = [active.pop(info.id, info) for info in discover(self.builtin_dir, self.user_dir)]
        merged.extend(active.values())          # 폴더가 사라졌어도 켜져 있는 것은 끌 때까지 목록에 둔다
        self.plugins = merged
        self.changed.emit()

    def get(self, plugin_id: str) -> PluginInfo | None:
        return next((p for p in self.plugins if p.id == plugin_id), None)

    def instance(self, plugin_id: str):
        """켜져 있는 확장 기능의 객체 (시험과 확장 기능끼리의 연동에 쓴다)."""
        info = self.get(plugin_id)
        return info.instance if info and info.active else None

    def _store(self, plugin_id: str) -> dict:
        store = self.settings["plugins"].setdefault(plugin_id, {})
        if not isinstance(store.get("data"), dict):
            store["data"] = {}
        return store

    def is_enabled(self, info: PluginInfo) -> bool:
        state = self.settings["plugins"].get(info.id, {}).get("enabled")
        return info.builtin if state is None else bool(state)

    def set_enabled(self, plugin_id: str, enabled: bool) -> bool:
        """켜거나 끈다. 켜는 데 실패하면 False (이유는 info.error)."""
        info = self.get(plugin_id)
        if info is None:
            return False
        self._store(info.id)["enabled"] = bool(enabled)
        ok = True
        if enabled and not info.active:
            info.error, info.error_count = "", 0
            ok = self._activate(info)
        elif not enabled and info.active:
            self._deactivate(info)
        self.changed.emit()
        return ok

    def shutdown(self) -> None:
        for info in self.plugins:
            if info.active:
                self._deactivate(info)

    # ---- 켜기와 끄기 ----------------------------------------------------------

    def _load_module(self, info: PluginInfo):
        if info.builtin:
            return importlib.import_module(f"{__package__}.builtin.{info.folder.name}")
        name = self._module_name(info)
        self._forget_module(info)                       # 켤 때마다 파일에서 새로 읽는다 (고친 코드가 바로 반영된다)
        spec = importlib.util.spec_from_file_location(name, info.folder / "__init__.py",
                                                      submodule_search_locations=[str(info.folder)])
        if spec is None or spec.loader is None:
            raise ManifestError("__init__.py 를 불러올 수 없습니다")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
        return module

    @staticmethod
    def _module_name(info: PluginInfo) -> str:
        return "markplayer_ext_" + info.id.replace("-", "_")

    def _forget_module(self, info: PluginInfo) -> None:
        if info.builtin:
            return
        name = self._module_name(info)
        for key in [key for key in sys.modules if key == name or key.startswith(name + ".")]:
            sys.modules.pop(key, None)

    def _activate(self, info: PluginInfo) -> bool:
        if info.active:
            return True
        if info.problem:
            return False
        api = None
        try:
            module = self._load_module(info)
            cls = getattr(module, "Plugin", None)
            if not (isinstance(cls, type) and issubclass(cls, Plugin)) or cls is Plugin:
                raise ManifestError("__init__.py 에 markplayer.plugin_api.Plugin 을 물려받은 Plugin 클래스가 없습니다")
            api = PlayerApi(self.window, info.id, info.name, PluginSettings(self._store(info.id)["data"]),
                            data_dir() / "plugin_data" / info.id,
                            lambda text, count=True, i=info: self.report(i, text, count), self.run_on_main)
            instance = cls()
            instance.activate(api)
        except Exception as error:
            info.error = f"켜지 못했습니다: {error}"
            self.log(f"[{info.id}] 켜는 중 오류\n{traceback.format_exc()}")
            if api is not None:
                api._dispose()
            return False
        info.instance, info.api_object, info.active = instance, api, True
        return True

    def _deactivate(self, info: PluginInfo) -> None:
        if not info.active:
            return
        info.active = False
        try:
            info.instance.deactivate()
        except Exception:
            self.log(f"[{info.id}] 끄는 중 오류\n{traceback.format_exc()}")
        if info.api_object is not None:
            info.api_object._dispose()
        info.instance, info.api_object = None, None

    # ---- 오류와 기록 ----------------------------------------------------------

    def report(self, info: PluginInfo, text: str, count: bool = True) -> None:
        """확장 기능이 낸 글이나 오류를 적는다. 오류가 계속 나면 그 확장 기능을 끈다."""
        self.log(text)
        if not count:
            return
        info.error_count += 1
        if info.error_count == MAX_ERRORS and info.active:
            info.error = "오류가 계속 나서 껐습니다 (plugins.log 참고)"
            QTimer.singleShot(0, lambda: (self._deactivate(info), self.changed.emit()))

    def log(self, text: str) -> None:
        path = data_dir() / "plugins.log"
        try:
            if path.is_file() and path.stat().st_size > LOG_LIMIT:
                path.write_text("", encoding="utf-8")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text.rstrip()}\n")
        except OSError:
            pass

    def run_on_main(self, callback) -> None:
        """어느 스레드에서 불러도 callback 을 화면 스레드에서 실행한다."""
        self._to_main.emit(callback)

    def _call_on_main(self, callback) -> None:
        try:
            callback()
        except Exception:
            self.log(f"run_on_main 으로 넘긴 함수에서 오류\n{traceback.format_exc()}")
