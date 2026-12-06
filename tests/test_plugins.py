"""화면 없이 도는 시험: 확장 기능 찾기, 설정 옮기기, 창 하나만 띄우기의 통신 형식.

    .venv\\Scripts\\python.exe -m unittest discover -s tests -v

확장 기능을 실제로 켜고 끄는 것은 창이 있어야 하므로 tests\\smoke_gui.py 에서 본다.
"""
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from markplayer import single  # noqa: E402
from markplayer.plugin_api import API_VERSION, PluginSettings  # noqa: E402
from markplayer.plugins import BUILTIN_DIR, ManifestError, discover, read_manifest  # noqa: E402
from markplayer.settings import Settings  # noqa: E402


def make_plugin(base: Path, folder: str, manifest, code: str | None = "") -> Path:
    path = base / folder
    path.mkdir(parents=True)
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest, ensure_ascii=False)
        (path / "plugin.json").write_text(text, encoding="utf-8")
    if code is not None:
        (path / "__init__.py").write_text(code, encoding="utf-8")
    return path


class ManifestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_good_manifest(self):
        folder = make_plugin(self.base, "shot", {"id": "shot", "name": "스크린샷", "version": "1.2", "api": 1,
                                                 "description": "설명", "author": "누군가"})
        info = read_manifest(folder)
        self.assertEqual((info.id, info.name, info.version, info.api, info.problem), ("shot", "스크린샷", "1.2", 1, ""))
        self.assertFalse(info.builtin)

    def test_bad_manifests_are_rejected(self):
        cases = {
            "nojson": "{not json",
            "list": "[1, 2]",
            "noid": {"name": "x", "api": 1},
            "badid": {"id": "Has Space", "api": 1},
            "noapi": {"id": "noapi"},
            "boolapi": {"id": "boolapi", "api": True},
        }
        for folder, manifest in cases.items():
            with self.subTest(folder):
                with self.assertRaises(ManifestError):
                    read_manifest(make_plugin(self.base, folder, manifest))

    def test_newer_api_and_missing_code_are_listed_with_reason(self):
        newer = read_manifest(make_plugin(self.base, "newer", {"id": "newer", "api": API_VERSION + 1}))
        self.assertIn("더 새로운 플레이어", newer.problem)
        nocode = read_manifest(make_plugin(self.base, "nocode", {"id": "nocode", "api": 1}, code=None))
        self.assertIn("__init__.py", nocode.problem)

    def test_discover_lists_everything_once(self):
        user = self.base / "user"
        make_plugin(user, "good", {"id": "good", "api": 1})
        make_plugin(user, "broken", "{oops")
        make_plugin(user, "empty", None)
        make_plugin(user, "ai", {"id": "ai", "api": 1})            # 기본 확장 기능과 같은 id
        make_plugin(user, ".hidden", {"id": "hidden", "api": 1})
        found = {info.id: info for info in discover(BUILTIN_DIR, user)}
        self.assertTrue(found["ai"].builtin and not found["ai"].problem)
        self.assertEqual(found["good"].problem, "")
        self.assertTrue(found["broken"].problem and found["empty"].problem)
        self.assertNotIn("hidden", found)
        clash = [info for info in found.values() if info.id.startswith("ai@")]
        self.assertEqual(len(clash), 1)
        self.assertIn("이미 있습니다", clash[0].problem)

    def test_builtin_manifests_are_valid(self):
        for info in discover(BUILTIN_DIR, None):
            self.assertEqual(info.problem, "", info.id)


class SettingsTest(unittest.TestCase):
    def test_old_ai_settings_move_into_the_plugin(self):
        settings = Settings({"volume": 70, "ai_provider": "codex", "ai_model": {"codex": "gpt-x"}, "ai_effort": "high",
                             "ai_auto_ask": True, "ai_panel_width": 512})
        data = settings["plugins"]["ai"]["data"]
        self.assertEqual(data, {"provider": "codex", "model": {"codex": "gpt-x"}, "effort": "high", "auto_ask": True,
                                "panel_width": 512})
        self.assertEqual(settings["volume"], 70)

    def test_migration_keeps_newer_plugin_values(self):
        settings = Settings({"ai_provider": "codex", "plugins": {"ai": {"enabled": False, "data": {"provider": "claude"}}}})
        self.assertEqual(settings["plugins"]["ai"], {"enabled": False, "data": {"provider": "claude"}})

    def test_plugin_settings_defaults(self):
        store = {"model": {"claude": "opus"}}
        view = PluginSettings(store)
        view.set_defaults({"provider": "claude", "model": {"claude": "", "codex": ""}})
        self.assertEqual(store, {"provider": "claude", "model": {"claude": "opus", "codex": ""}})
        view["provider"] = "codex"
        self.assertEqual((view.get("provider"), view.get("none", 3), "model" in view), ("codex", 3, True))

    def test_unserializable_plugin_value_does_not_lose_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            settings = Settings({"volume": 55}, path)
            settings["plugins"]["x"] = {"data": {"where": Path("C:/a")}}
            settings.save()
            self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["volume"], 55)


class PlaybackRuleTest(unittest.TestCase):
    def test_display_sync_rests_on_battery(self):
        from markplayer.video import on_battery, sync_mode

        self.assertEqual(sync_mode(True, False), "display-resample")
        self.assertEqual(sync_mode(True, True), "audio")
        self.assertEqual(sync_mode(False, False), "audio")
        self.assertIsInstance(on_battery(), bool)


class ExamplePluginTest(unittest.TestCase):
    def test_example_plugins_have_valid_manifests(self):
        examples = Path(__file__).resolve().parent.parent / "examples" / "plugins"
        found = discover(None, examples)
        self.assertTrue(found)
        for info in found:
            self.assertEqual(info.problem, "", info.id)


class SingleInstanceTest(unittest.TestCase):
    def test_channel_name_matches_the_launcher_rule(self):
        # tools\launcher.cs 의 ChannelName 과 같은 계산: 전체 경로(끝의 \ 는 뗌)의 SHA-1 앞 16자리
        folder = r"C:\Users\누군가\AppData\Local\MarkPlayer"
        expected = "MarkPlayer-" + hashlib.sha1(folder.encode("utf-8")).hexdigest()[:16]
        self.assertEqual(single.channel_name(folder), expected)
        self.assertEqual(single.channel_name(folder + "\\"), expected)
        self.assertNotEqual(single.channel_name(folder + "2"), expected)

    def test_parse_message(self):
        good = json.dumps({"open": ["C:\\영화\\a b.mkv"]}, ensure_ascii=False).encode("utf-8")
        self.assertEqual(single.parse_message(good), ["C:\\영화\\a b.mkv"])
        self.assertEqual(single.parse_message(b'{"open": []}'), [])
        for bad in (b"", b"not json", b"[]", b'{"open": "x"}', b'{"open": [1]}', b"\xff\xfe"):
            self.assertIsNone(single.parse_message(bad), bad)

    def test_send_without_a_running_player_fails_fast(self):
        import os
        import time

        os.environ["MARKPLAYER_DATA"] = tempfile.mkdtemp()
        try:
            started = time.time()
            self.assertFalse(single.send(["x.mkv"]))
            self.assertLess(time.time() - started, 0.5)
        finally:
            del os.environ["MARKPLAYER_DATA"]


if __name__ == "__main__":
    unittest.main()
