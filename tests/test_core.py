"""화면 없이 도는 시험: SMI 변환, 자막 찾기, 좌표 계산, 캡처 저장.

    .venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image  # noqa: E402

from markplayer import smi, subtitles  # noqa: E402
from markplayer.capture import format_time, save_capture  # noqa: E402
from markplayer.geometry import OsdDims, norm_to_osd, norm_to_pixels, rect_to_norm  # noqa: E402
from markplayer.builtin.ai.llm import build_first_prompt  # noqa: E402

SAMPLE_SMI = """<SAMI>
<HEAD>
<TITLE>시험</TITLE>
<STYLE TYPE="text/css">
<!--
P { margin-left:8pt; font-size:20pt; }
.KRCC { Name:한국어; lang:ko-KR; SAMIType:CC; }
.ENCC { Name:English; lang:en-US; SAMIType:CC; }
-->
</STYLE>
</HEAD>
<BODY>
<SYNC Start=1000><P Class=KRCC>
안녕하세요<br>
반갑습니다
<SYNC Start=1000><P Class=ENCC>Hello<br>Nice to meet you
<SYNC Start=3000><P Class=KRCC>&nbsp;
<SYNC Start=3000><P Class=ENCC>&nbsp;
<SYNC Start=4000><P Class=KRCC><font color="ffff00">노란 글자</font> 와 <b>굵은 글자</b>
<SYNC Start=4000><P Class=ENCC><i>Italic &amp; plain
<SYNC Start=6500><P Class=KRCC>마지막 줄
</BODY>
</SAMI>
"""


class SmiTest(unittest.TestCase):
    def setUp(self):
        self.tracks = {t.cls: t for t in smi.parse(SAMPLE_SMI)}

    def test_splits_languages(self):
        self.assertEqual(list(self.tracks), ["KRCC", "ENCC"])
        self.assertEqual((self.tracks["KRCC"].lang, self.tracks["KRCC"].title), ("ko", "한국어"))
        self.assertEqual((self.tracks["ENCC"].lang, self.tracks["ENCC"].title), ("en", "English"))

    def test_korean_cues(self):
        cues = self.tracks["KRCC"].cues
        self.assertEqual(cues[0], (1000, 3000, "안녕하세요\n반갑습니다"))
        self.assertEqual(cues[1], (4000, 6500, '<font color="#ffff00">노란 글자</font> 와 <b>굵은 글자</b>'))
        self.assertEqual(cues[2][:1] + cues[2][2:], (6500, "마지막 줄"))
        self.assertGreaterEqual(cues[2][1] - cues[2][0], 2000)

    def test_english_cues_close_open_tags_and_unescape(self):
        cues = self.tracks["ENCC"].cues
        self.assertEqual(cues[0], (1000, 3000, "Hello\nNice to meet you"))
        self.assertEqual(cues[1][2], "<i>Italic & plain</i>")

    def test_srt_output(self):
        srt = self.tracks["KRCC"].to_srt()
        self.assertTrue(srt.startswith("1\n00:00:01,000 --> 00:00:03,000\n안녕하세요\n반갑습니다\n"))

    def test_no_class_and_no_clear_marker(self):
        tracks = smi.parse("<SAMI><BODY><SYNC Start=500><P>첫 줄<SYNC Start=1500><P>둘째 줄</BODY></SAMI>")
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].cues[0], (500, 1500, "첫 줄"))

    def test_decode(self):
        self.assertEqual(smi.decode("한글".encode("cp949")), "한글")
        self.assertEqual(smi.decode("한글".encode("utf-8")), "한글")
        self.assertEqual(smi.decode(b"\xef\xbb\xbf" + "한글".encode("utf-8")), "한글")
        self.assertEqual(smi.decode("한글".encode("utf-16")), "한글")


class SubtitleFilesTest(unittest.TestCase):
    def test_find_prepare_and_pick(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            video = folder / "My Movie (2024).mkv"
            video.write_bytes(b"")
            (folder / "My Movie (2024).smi").write_bytes(SAMPLE_SMI.encode("cp949"))
            (folder / "My Movie (2024).en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
            (folder / "Other.srt").write_text("", encoding="utf-8")
            found = subtitles.find_sidecars(video)
            self.assertEqual([p.name for p in found], ["My Movie (2024).smi", "My Movie (2024).en.srt"])
            cache = folder / "cache"
            cache.mkdir()
            sources = []
            for sub in found:
                sources += subtitles.prepare(sub, cache, video.stem)
            self.assertEqual([s.lang for s in sources], ["ko", "en", "en"])
            self.assertIn("안녕하세요", sources[0].path.read_text(encoding="utf-8"))
            self.assertEqual(subtitles.pick_default(sources, "ko"), 0)
            self.assertEqual(subtitles.pick_default(sources, "ja"), 0)
            self.assertEqual(subtitles.pick_default(sources[1:], "ko"), 0)

    def test_natural_order(self):
        names = ["ep10.mkv", "ep2.mkv", "ep1.mkv"]
        self.assertEqual(sorted(names, key=subtitles.natural_key), ["ep1.mkv", "ep2.mkv", "ep10.mkv"])


class GeometryTest(unittest.TestCase):
    def test_letterbox_roundtrip(self):
        dims = OsdDims(960, 600, mt=30, mb=30)          # 16:9 영상이 16:10 창에 위아래 여백과 함께
        rect = rect_to_norm(480, 30, 960, 300, dims)     # 영상의 오른쪽 위 4분의 1
        self.assertEqual(rect, (0.5, 0.0, 1.0, 0.5))
        self.assertEqual(norm_to_osd(rect, dims), (480, 30, 960, 300))
        self.assertEqual(norm_to_pixels(rect, 1280, 720), (640, 0, 1280, 360))

    def test_clamps_outside_video_and_any_drag_direction(self):
        dims = OsdDims(960, 600, mt=30, mb=30)
        self.assertEqual(rect_to_norm(2000, 900, -50, -50, dims), (0.0, 0.0, 1.0, 1.0))

    def test_empty_video_area(self):
        self.assertIsNone(rect_to_norm(0, 0, 10, 10, OsdDims(100, 100, ml=50, mr=50)))
        self.assertIsNone(OsdDims.from_mpv(None))


class CaptureTest(unittest.TestCase):
    def test_saves_crop_and_marked_frame(self):
        frame = Image.new("RGB", (1920, 1080), (10, 10, 10))
        frame.paste((200, 30, 30), (960, 0, 1920, 540))
        with tempfile.TemporaryDirectory() as tmp:
            cap = save_capture(Path(tmp), frame, (0.5, 0.0, 1.0, 0.5), title="a.mkv", position=75.0,
                               duration=3700.0, subtitle="줄 하나\n줄 둘")
            self.assertEqual([p.name for p in cap.images], ["crop.png", "frame.jpg"])
            with Image.open(cap.crop) as crop:
                self.assertEqual(crop.size, (960, 540))
                self.assertEqual(crop.getpixel((480, 270)), (200, 30, 30))
            with Image.open(cap.frame) as context:
                self.assertEqual(max(context.size), 1280)
            prompt = build_first_prompt(cap, "이게 뭐야?")
            self.assertIn("파일 이름: a.mkv", prompt)
            self.assertIn("0:01:15 / 1:01:40", prompt)
            self.assertIn("줄 하나 / 줄 둘", prompt)
            self.assertTrue(prompt.endswith("질문: 이게 뭐야?"))
            full = save_capture(Path(tmp), frame, None)
            self.assertIsNone(full.crop)
            self.assertEqual(full.images, [full.frame])

    def test_small_crop_is_enlarged(self):
        frame = Image.new("RGB", (1920, 1080))
        with tempfile.TemporaryDirectory() as tmp:
            cap = save_capture(Path(tmp), frame, (0.0, 0.0, 0.05, 0.05))
            with Image.open(cap.crop) as crop:
                self.assertEqual(max(crop.size), 320)

    def test_format_time(self):
        self.assertEqual(format_time(75), "01:15")
        self.assertEqual(format_time(3700), "1:01:40")
        self.assertEqual(format_time(75, True), "0:01:15")


if __name__ == "__main__":
    unittest.main()
