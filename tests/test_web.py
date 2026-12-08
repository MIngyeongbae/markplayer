"""화면 없이 도는 시험: 인터넷 주소 알아보기, 페이지에서 영상 찾기, 내려받기의 인자와 진행 상황 읽기.

    .venv\\Scripts\\python.exe -m unittest discover -s tests -v

실제로 주소를 열어 재생하고 내려받는 것은 tests\\smoke_web.py 에서 본다.
"""
import http.server
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from markplayer import pagescan, web  # noqa: E402
from markplayer.builtin.download import job  # noqa: E402
from markplayer.plugin_api import EVENTS  # noqa: E402
from markplayer.settings import Settings  # noqa: E402
from markplayer.video import ass_text  # noqa: E402


class UrlTest(unittest.TestCase):
    def test_is_url(self):
        for good in ("https://youtu.be/abc", "http://127.0.0.1:8000/a.mp4", "HTTPS://Example.com/영상?x=1&y=2"):
            self.assertTrue(web.is_url(good), good)
        for bad in ("", None, "C:\\영화\\a.mkv", "movie.mp4", "file:///C:/a.mp4", "edl://x", "memory://x", "https://",
                    "https://a b.com/", "https://example.com/\n", "ytdl://abc", "javascript:alert(1)", "https://x/" + "a" * 9000):
            self.assertFalse(web.is_url(bad), repr(bad)[:40])

    def test_find_url_in_pasted_text(self):
        self.assertEqual(web.find_url("이거 봐 https://example.com/watch?v=1&t=3. 재밌어"), "https://example.com/watch?v=1&t=3")
        self.assertEqual(web.find_url('<a href="https://example.com/a">'), "https://example.com/a")
        self.assertEqual(web.find_url("https://ko.wikipedia.org/wiki/영화_(동음이의)"), "https://ko.wikipedia.org/wiki/영화_(동음이의)")
        self.assertIsNone(web.find_url("주소가 없는 글 example.com"))
        self.assertIsNone(web.find_url(None))

    def test_clean_url_accepts_what_people_type(self):
        self.assertEqual(web.clean_url("  https://example.com/a  "), "https://example.com/a")
        self.assertEqual(web.clean_url("youtube.com/watch?v=abc"), "https://youtube.com/watch?v=abc")
        self.assertEqual(web.clean_url('"www.example.co.kr"'), "https://www.example.co.kr")
        self.assertEqual(web.clean_url("localhost.test:8080/a.m3u8"), "https://localhost.test:8080/a.m3u8")
        for bad in ("", "영화 제목", "movie.mp4 정말", "C:\\a\\b.mp4", "file:///C:/a.mp4"):
            self.assertIsNone(web.clean_url(bad), bad)

    def test_short(self):
        self.assertEqual(web.short("https://www.youtube.com/watch?v=abc"), "youtube.com/watch?v=abc")
        long = web.short("https://example.com/" + "a" * 200, 40)
        self.assertEqual(len(long), 40)
        self.assertTrue(long.endswith("…"))

    def test_engine_options(self):
        self.assertEqual(web.ytdl_format("best"), "")
        self.assertEqual(web.ytdl_format("720"), "bestvideo*[height<=?720]+bestaudio/best[height<=?720]/best")
        self.assertEqual(web.ytdl_format("이상한 값"), "")
        # 차례: 플레이어가 직접 찾는 것(page)이 yt-dlp 보다 먼저다
        self.assertEqual(web.STAGES, ("direct", "page", "yt-dlp", "browser"))
        # 길이는 글자 수가 아니라 바이트 수다 (한글 사용자 이름이 든 경로)
        self.assertEqual(web.script_opts({"ytdl_hook-ytdl_path": "C:\\사용자\\a,b\\yt-dlp.exe"}),
                         "ytdl_hook-ytdl_path=%27%C:\\사용자\\a,b\\yt-dlp.exe")      # 한글 3자가 9바이트

    def test_ca_bundle_has_certifi_and_is_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = web.ca_bundle(Path(tmp))
            if first is None:
                self.skipTest("certifi 가 없음")
            text = Path(first).read_text(encoding="utf-8")
            self.assertGreater(text.count("BEGIN CERTIFICATE"), 100)
            stamp = Path(first).stat().st_mtime_ns
            self.assertEqual(web.ca_bundle(Path(tmp)), first)
            self.assertEqual(Path(first).stat().st_mtime_ns, stamp)     # 바뀐 것이 없으면 다시 쓰지 않는다

    def test_notice_text_is_escaped(self):
        self.assertEqual(ass_text("여는 중\n{x}"), "여는 중\\N\\{x\\}")
        self.assertNotIn("\\n", ass_text("C:\\new\\name"))       # 경로의 \\n 이 줄바꿈으로 읽히면 안 된다

    def test_recent_keeps_titles_only_for_listed_urls(self):
        settings = Settings()
        settings.add_recent("https://a.example/1", title="첫 영상")
        settings.add_recent("C:\\a.mkv")
        self.assertEqual(settings["web_titles"], {"https://a.example/1": "첫 영상"})
        for index in range(12):
            settings.add_recent(f"C:\\{index}.mkv")
        self.assertEqual(settings["web_titles"], {})
        self.assertIn("url-loaded", EVENTS)


PAGE = """<html><head><title> 시험
  페이지 </title><meta property="og:video" content="/v/og.mp4"></head><body>
<video poster="p.jpg"><source src="a.mp4" type="video/mp4"></video>
<iframe src="//embed.example/e/1"></iframe><iframe data-src="/lazy/2"></iframe>
<a href="other.mp4">링크</a>
<script>player.setup({file:"https:\\/\\/cdn.example\\/hls\\/master.m3u8?t=1\\u0026k=2",
  preview:"https://cdn.example/p/preview.mp4", alt:'/rel/x.mpd'})</script></body></html>"""


class ScanHtmlTest(unittest.TestCase):
    def test_finds_media_frames_and_title(self):
        candidates, frames, title = pagescan.scan_html(PAGE, "https://site.example/watch/1")
        self.assertEqual([(c.kind, c.url) for c in candidates], [
            ("hls", "https://cdn.example/hls/master.m3u8?t=1&k=2"),      # 재생 목록이 먼저
            ("dash", "https://site.example/rel/x.mpd"),
            ("file", "https://site.example/v/og.mp4"),
            ("file", "https://site.example/watch/a.mp4"),
        ])
        # 스크립트 안의 그냥 .mp4 (미리보기)와 링크는 영상으로 치지 않는다
        self.assertNotIn("preview", " ".join(c.url for c in candidates))
        self.assertEqual(frames, ["https://embed.example/e/1", "https://site.example/lazy/2"])
        self.assertEqual(title, "시험 페이지")
        self.assertTrue(all(c.referer == "https://site.example/watch/1" for c in candidates))

    def test_broken_or_empty_html(self):
        self.assertEqual(pagescan.scan_html("", "https://a.example/"), ([], [], ""))
        candidates, _frames, _title = pagescan.scan_html("<video src='x.m3u8'><<<", "https://a.example/p/")
        self.assertEqual([c.url for c in candidates], ["https://a.example/p/x.m3u8"])

    def test_kind_of(self):
        self.assertEqual(pagescan.kind_of("https://a/x.m3u8?t=1"), "hls")
        self.assertEqual(pagescan.kind_of("https://a/play", "application/vnd.apple.mpegurl"), "hls")
        self.assertEqual(pagescan.kind_of("https://a/x.mpd"), "dash")
        self.assertEqual(pagescan.kind_of("https://a/x", "video/mp4"), "file")
        self.assertIsNone(pagescan.kind_of("https://a/seg-1.ts", "video/mp2t"))     # 조각은 영상으로 치지 않는다
        self.assertIsNone(pagescan.kind_of("https://a/seg-1.m4s", "video/mp4"))
        self.assertIsNone(pagescan.kind_of("https://a/page.html", "text/html"))

    def test_pick_prefers_master_playlist_then_biggest_file(self):
        make = pagescan.Candidate
        small, big = make("https://a/ad.mp4", "file", size=600_000), make("https://a/movie.mp4", "file", size=90_000_000)
        tiny = make("https://a/blip.mp4", "file", size=20_000)
        media, master = make("https://a/720.m3u8", "hls"), make("https://a/master.m3u8", "hls", master=True)
        self.assertIs(pagescan.pick([small, media, big, master]), master)
        self.assertIs(pagescan.pick([small, media, big]), media)
        self.assertIs(pagescan.pick([small, big, tiny]), big)
        self.assertIsNone(pagescan.pick([tiny]))
        self.assertIsNone(pagescan.pick([]))


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class FindInPageTest(unittest.TestCase):
    """이 PC 안에 띄운 작은 서버로, 페이지와 그 안의 페이지(iframe)를 따라가 영상을 찾는지 본다."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        (root / "hls").mkdir()
        (root / "hls" / "index.m3u8").write_text("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\nlow.m3u8\n", encoding="utf-8")
        (root / "fake.m3u8").write_text("<html>404</html>", encoding="utf-8")
        (root / "outer.html").write_text('<title>바깥</title><iframe src="inner.html"></iframe>', encoding="utf-8")
        (root / "inner.html").write_text('<script>var s = {"file": "/hls/index.m3u8"}</script>', encoding="utf-8")
        (root / "fake.html").write_text('<title>가짜</title><video src="fake.m3u8"></video>', encoding="utf-8")
        (root / "empty.html").write_text("<title>없음</title><p>영상이 없는 페이지</p>", encoding="utf-8")
        handler = lambda *args: _Quiet(*args, directory=str(root))     # noqa: E731
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def test_follows_iframe_and_confirms_playlist(self):
        found, title = pagescan.find_in_page(f"{self.base}/outer.html")
        self.assertIsNotNone(found)
        self.assertEqual((found.url, found.kind, found.master), (f"{self.base}/hls/index.m3u8", "hls", True))
        self.assertEqual(found.referer, f"{self.base}/inner.html")
        self.assertEqual(title, "바깥")

    def test_rejects_what_is_not_really_a_playlist(self):
        self.assertEqual(pagescan.find_in_page(f"{self.base}/fake.html"), (None, "가짜"))
        self.assertEqual(pagescan.find_in_page(f"{self.base}/empty.html"), (None, "없음"))

    def test_only_page_reads_without_a_browser(self):
        profile = Path(self.tmp.name) / "profile"
        found = pagescan.find(f"{self.base}/outer.html", profile, only="page")
        self.assertEqual((found["url"], found["via"], found["title"]), (f"{self.base}/hls/index.m3u8", "page", "바깥"))
        self.assertEqual(found["headers"]["Referer"], f"{self.base}/inner.html")
        with self.assertRaises(pagescan.ScanError):        # 없으면 브라우저로 넘어가지 않고 바로 끝난다
            pagescan.find(f"{self.base}/empty.html", profile, only="page")
        self.assertFalse(profile.exists())

    def test_unreachable_page_is_an_error(self):
        with self.assertRaises(OSError):
            pagescan.find_in_page(f"{self.base}/no-such-page.html")
        with self.assertRaises(pagescan.ScanError):
            pagescan.find("file:///C:/Windows/win.ini", Path(self.tmp.name) / "profile")


class DownloadJobTest(unittest.TestCase):
    def test_arguments_for_a_page_yt_dlp_knows(self):
        args = job.build_arguments(job.Target("https://youtu.be/abc"), Path("D:/받은 영상"), "720", Path("done.txt"), merge=True)
        self.assertEqual(args[:2], ["-m", "yt_dlp"])
        self.assertEqual(args[-2:], ["--", "https://youtu.be/abc"])
        self.assertEqual(args[args.index("--format") + 1], "bv*+ba/b")
        self.assertEqual(args[args.index("--format-sort") + 1], "res:720,ext:mp4:m4a")
        self.assertEqual(args[args.index("--output") + 1], "%(title).100B [%(id)s].%(ext)s")
        self.assertEqual(args[args.index("--paths") + 1], str(Path("D:/받은 영상")))
        self.assertIn("--no-playlist", args)
        self.assertNotIn("--add-header", args)

    def test_arguments_for_a_stream_found_in_a_page(self):
        target = job.Target("https://cdn.example/m.m3u8?token=1", {"Referer": "https://site.example/", "User-Agent": "UA"},
                            'a/b: 100% "제목"?  ', job.page_key("https://site.example/watch/1"))
        args = job.build_arguments(target, Path("D:/v"), "best", Path("done.txt"), merge=False)
        self.assertEqual(args[args.index("--format") + 1], "b")           # ffmpeg 가 없으면 합쳐진 것만
        self.assertEqual(args[args.index("--format-sort") + 1], "res,ext:mp4:m4a")
        self.assertEqual(args[args.index("--output") + 1], f"a b 100%% 제목 [{target.key}].%(ext)s")
        headers = [args[i + 1] for i, a in enumerate(args) if a == "--add-header"]
        self.assertEqual(headers, ["Referer:https://site.example/", "User-Agent:UA"])
        self.assertEqual(len(target.key), 10)
        self.assertEqual(target.key, job.page_key("https://site.example/watch/1"))      # 같은 페이지면 같은 이름: 이어받기

    def test_ffmpeg_is_used_without_yt_dlp(self):
        target = job.Target("https://cdn.example/m.m3u8", {"Referer": "https://site.example/", "User-Agent": "UA", "Cookie": "a=1"},
                            "제목: 1/2", job.page_key("https://site.example/watch/1"))
        args = job.ffmpeg_arguments(target, Path("D:/v/out.mp4.part"))
        self.assertLess(args.index("-referer"), args.index("-i"))         # 받는 쪽 설정은 주소보다 앞에 온다
        self.assertEqual(args[args.index("-referer") + 1], "https://site.example/")
        self.assertEqual(args[args.index("-user_agent") + 1], "UA")
        self.assertEqual(args[args.index("-headers") + 1], "Cookie: a=1\r\n")
        self.assertEqual(args[args.index("-i") + 1], "https://cdn.example/m.m3u8")
        self.assertEqual(args[args.index("-c") + 1], "copy")              # 다시 만들지 않는다
        self.assertEqual(args[-1], str(Path("D:/v/out.mp4.part")))
        self.assertNotIn("-headers", job.ffmpeg_arguments(job.Target("https://a.example/v.mp4"), Path("out")))
        self.assertEqual(job.file_name(target), f"제목 1 2 [{target.key}].mp4")
        plain = job.Target("https://a.example/v/%EC%98%81%ED%99%94.mp4?t=1")
        self.assertEqual(job.file_name(plain), f"영화 [{job.page_key(plain.url)}].mp4")

    def test_ffmpeg_progress_is_counted_in_time(self):
        progress = job.Progress()
        self.assertFalse(progress.feed_ffmpeg("frame=120", 40.0))
        self.assertTrue(progress.feed_ffmpeg("out_time_us=10000000", 40.0))
        self.assertEqual((progress.short(), progress.long()), ("25%", "받는 중 25%"))
        self.assertTrue(progress.feed_ffmpeg("out_time_ms=99000000", 40.0))
        self.assertEqual(progress.short(), "100%")
        unknown = job.Progress()
        unknown.feed_ffmpeg("out_time_us=10000000", 0.0)       # 길이를 모르는 영상 (실시간 방송 등)
        self.assertEqual((unknown.short(), unknown.long()), ("…", "받는 중"))
        self.assertTrue(unknown.feed_ffmpeg("progress=end", 0.0))
        self.assertEqual(unknown.short(), "100%")

    def test_safe_name(self):
        self.assertEqual(job.safe_name('  영화: "제목" <1/2>...  '), "영화 제목 1 2")
        self.assertEqual(job.safe_name("???"), "video")
        self.assertLessEqual(len(job.safe_name("가" * 300)), 90)

    def test_progress_of_separate_video_and_audio(self):
        progress = job.Progress()
        self.assertEqual((progress.short(), progress.long()), ("…", "준비 중"))
        self.assertTrue(progress.feed("[info] abc: Downloading 1 format(s): 401+251"))
        self.assertTrue(progress.feed("[download] Destination: D:\\v\\a.f401.mp4"))
        self.assertTrue(progress.feed("MPDL|downloading|500|1000|NA|NA|NA|2097152.0"))
        self.assertEqual((progress.short(), progress.long()), ("25%", "받는 중 25% (1/2) · 2.0MB/s"))
        progress.feed("MPDL|finished|1000|1000|NA|NA|NA|NA")
        progress.feed("[download] Destination: D:\\v\\a.f251.webm")
        progress.feed("MPDL|downloading|250|1000|NA|NA|NA|NA")
        self.assertEqual(progress.short(), "62%")
        progress.feed("MPDL|finished|1000|1000|NA|NA|NA|NA")
        self.assertEqual(progress.short(), "100%")
        self.assertTrue(progress.feed("MPPP|started|Merger"))
        self.assertEqual((progress.short(), progress.long()), ("합침", "합치는 중"))
        self.assertFalse(progress.feed("MPPP|finished|Merger"))
        self.assertFalse(progress.feed("[youtube] abc: Downloading webpage"))

    def test_progress_of_fragments_and_unknown_size(self):
        progress = job.Progress()
        progress.feed("[download] Destination: D:\\v\\a.mp4")
        progress.feed("MPDL|downloading|4000|NA|9000|3|12|1024.0")        # 조각 수가 추정 크기보다 믿을 만하다
        self.assertEqual((progress.short(), progress.long()), ("25%", "받는 중 25% · 1.0KB/s"))
        unknown = job.Progress()
        unknown.feed("MPDL|downloading|4000|NA|NA|NA|NA|NA")
        self.assertEqual((unknown.short(), unknown.long()), ("…", "받는 중"))
        again = job.Progress()
        self.assertTrue(again.feed("[download] D:\\v\\a.mp4 has already been downloaded"))
        self.assertTrue(again.already)
        self.assertFalse(job.Progress().feed("MPDL|broken"))


if __name__ == "__main__":
    unittest.main()
