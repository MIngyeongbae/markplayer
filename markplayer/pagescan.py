"""페이지에서 영상 주소를 찾는다. 플레이어가 인터넷 주소를 여는 기본 방법이다 (라이브러리에 기대지 않는다).

    python -m markplayer.pagescan <주소> [--only page|browser] [--show] [--profile 폴더] [--timeout 초]

두 가지 방법을 차례로 쓴다.
  1. 페이지의 글(HTML)을 읽어 <video> 와 스크립트 안의 .m3u8 / .mpd 주소를 찾고, 안에 든 다른 페이지(iframe)도 따라가 본다.
  2. 없으면 PC 에 설치된 Chrome 이나 Edge 를 화면 없이 띄워 페이지를 열고 재생을 눌러 본 뒤, 브라우저가 받아 가는
     영상 주소를 지켜본다. playwright 패키지가 있을 때만 한다.
--only 로 둘 가운데 하나만 할 수 있다 (플레이어는 1 과 2 사이에 yt-dlp 를 써 보기도 해서 따로 부른다).
--show 를 주면 1 을 건너뛰고 브라우저 창을 보이게 띄운다: 로그인하거나 재생 버튼을 직접 눌러야 하는 페이지에 쓴다.

결과는 표준 출력에 한 줄씩 JSON 으로 낸다: {"status": 지금 하는 일} 이 몇 번, 마지막에 {"stream": {...}} 또는 {"error": 이유}.
플레이어와 따로 도는 프로그램이다 (web.PageScan 이 띄운다). 영상을 받지는 않고 주소만 알아낸다.
어느 사이트에나 같은 방법을 쓴다. 특정 사이트만을 위한 처리는 넣지 않는다.
"""
from __future__ import annotations

import argparse
import json
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Safari/537.36")
MAX_PAGE = 3 * 1024 * 1024      # 페이지 하나에서 읽는 양
MAX_PAGES = 8                   # 따라가 보는 페이지 수 (iframe 포함)
MAX_DEPTH = 3
MIN_FILE = 512 * 1024           # 이보다 작은 영상 파일은 광고나 미리보기로 보고 넘긴다
SETTLE = 1.5                    # 브라우저에서 첫 영상 주소를 본 뒤 더 기다리는 시간 (대표 재생 목록이 뒤따라오는 일이 있다)

KIND_BY_EXT = {".m3u8": "hls", ".mpd": "dash", ".mp4": "file", ".webm": "file", ".m4v": "file", ".mov": "file"}
_MANIFEST = re.compile(r"""(?:https?:)?//[^\s"'<>\\()]+?\.(?:m3u8|mpd)(?:\?[^\s"'<>\\()]*)?""", re.IGNORECASE)
_QUOTED = re.compile(r"""["']([^"'\s<>\\]{1,2000}?\.(?:m3u8|mpd)(?:\?[^"'\s<>\\]*)?)["']""", re.IGNORECASE)   # "/hls/a.m3u8" 처럼 앞이 빠진 것
_PLAY = """() => {
  document.querySelectorAll('video').forEach(v => { v.muted = true; if (v.paused) v.play().catch(() => {}); });
  document.querySelectorAll('.vjs-big-play-button, .jw-icon-display, .plyr__control--overlaid, button[aria-label="Play"]')
    .forEach(b => { if (b.getClientRects().length && !b.dataset.markplayerClicked) { b.dataset.markplayerClicked = '1'; b.click(); } });
}"""


class ScanError(Exception):
    pass


@dataclass
class Candidate:
    url: str
    kind: str                   # hls | dash | file
    referer: str = ""
    master: bool = False        # 여러 화질이 든 대표 재생 목록
    size: int = 0               # 파일 크기 (알 때만)
    headers: dict = field(default_factory=dict)


def http_url(url) -> bool:
    try:
        parts = urlsplit(url)
        return parts.scheme in ("http", "https") and bool(parts.hostname)
    except (ValueError, AttributeError):
        return False


def kind_of(url: str, content_type: str = "") -> str | None:
    """주소와 내용 종류(Content-Type)로 영상의 종류를 알아낸다. 영상이 아니면 None."""
    content_type = content_type.lower()
    path = urlsplit(url).path.lower()
    if path.endswith(".m3u8") or "mpegurl" in content_type:
        return "hls"
    if path.endswith(".mpd") or "dash+xml" in content_type:
        return "dash"
    if path.endswith((".ts", ".m4s", ".aac", ".vtt", ".key")) or "mp2t" in content_type:
        return None                                 # 잘게 나뉜 조각. 재생 목록 쪽을 잡아야 한다
    if content_type.startswith("video/") or path.endswith((".mp4", ".webm", ".m4v", ".mov")):
        return "file"
    return None


# ---- 1. 페이지의 글에서 찾기 ---------------------------------------------------

class _PageParser(HTMLParser):
    """<video>, <source>, og:video 의 주소와 <iframe>, 제목을 모은다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.media: list[str] = []
        self.frames: list[str] = []
        self.title = ""
        self.og_title = ""
        self._in_title = False
        self._in_video = 0

    def handle_starttag(self, tag, attrs):
        values = {key: (value or "") for key, value in attrs}
        if tag == "title":
            self._in_title = True
        elif tag == "video":
            self._in_video += 1
            if values.get("src"):
                self.media.append(values["src"])
        elif tag == "source":
            kind = values.get("type", "").lower()
            if values.get("src") and (self._in_video or kind.startswith("video/") or "mpegurl" in kind or "dash" in kind):
                self.media.append(values["src"])
        elif tag == "iframe":
            source = values.get("src") or values.get("data-src")
            if source:
                self.frames.append(source)
        elif tag == "meta":
            name = (values.get("property") or values.get("name") or "").lower()
            if name in ("og:video", "og:video:url", "og:video:secure_url") and values.get("content"):
                self.media.append(values["content"])
            elif name == "og:title" and values.get("content"):
                self.og_title = values["content"].strip()

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False
        elif tag == "video" and self._in_video:
            self._in_video -= 1

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def scan_html(html: str, base_url: str) -> tuple[list[Candidate], list[str], str]:
    """페이지의 글에서 (영상 후보, 안에 든 페이지의 주소, 제목) 을 뽑는다.

    영상 태그에 적힌 것은 종류를 가리지 않고 받는다. 스크립트 안의 글에서는 재생 목록(.m3u8, .mpd)만 받는다:
    그냥 .mp4 주소는 광고나 미리보기인 일이 많다.
    """
    parser = _PageParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception:           # 깨진 HTML. 모은 데까지만 쓴다
        pass
    found: dict[str, Candidate] = {}

    def add(raw: str) -> None:
        url = urljoin(base_url, raw.strip())
        kind = KIND_BY_EXT.get(Path(urlsplit(url).path).suffix.lower())
        if kind and http_url(url) and url not in found:
            found[url] = Candidate(url, kind, base_url)

    for raw in parser.media:
        add(raw)
    plain = html.replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
    for match in _MANIFEST.finditer(plain):
        add(match.group(0))
    for match in _QUOTED.finditer(plain):
        add(match.group(1))
    frames = list(dict.fromkeys(url for url in (urljoin(base_url, raw.strip()) for raw in parser.frames) if http_url(url)))
    title = " ".join((parser.og_title or parser.title).split())
    order = {"hls": 0, "dash": 1, "file": 2}
    return sorted(found.values(), key=lambda c: order[c.kind]), frames, title


def _ssl_context() -> ssl.SSLContext:
    context = ssl.create_default_context()
    try:    # Windows 의 인증서 저장소에는 써 본 적 있는 발급 기관만 들어 있다 (web.ca_bundle 의 설명)
        import certifi
        context.load_verify_locations(certifi.where())
    except Exception:
        pass
    return context


class _Fetcher:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_ssl_context()),
                                                  urllib.request.HTTPCookieProcessor())

    def get(self, url: str, referer: str = "", limit: int = MAX_PAGE, byte_range: str = "") -> tuple[str, str, bytes, dict]:
        """(마지막 주소, 내용 종류, 내용, 응답 헤더). 실패하면 OSError."""
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Language": "ko,en;q=0.8"}
        if referer:
            headers["Referer"] = referer
        if byte_range:
            headers["Range"] = byte_range
        try:
            with self.opener.open(urllib.request.Request(url, headers=headers), timeout=15) as response:
                return (response.geturl(), response.headers.get("Content-Type", ""), response.read(limit),
                        dict(response.headers.items()))
        except (ValueError, urllib.error.URLError) as error:
            raise OSError(str(error)) from None


def _text(body: bytes, content_type: str) -> str:
    match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
    for encoding in ((match.group(1),) if match else ()) + ("utf-8", "cp949"):
        try:
            return body.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("utf-8", "replace")


def _confirm(fetcher: _Fetcher, candidate: Candidate) -> bool:
    """후보가 정말 재생할 수 있는 영상인지 조금만 받아 확인한다."""
    try:
        if candidate.kind == "file":
            _url, content_type, _body, headers = fetcher.get(candidate.url, candidate.referer, 1024, "bytes=0-1023")
            total = (headers.get("Content-Range") or "").rpartition("/")[2]
            candidate.size = int(total) if total.isdigit() else 0
            okay = content_type.lower().startswith(("video/", "application/octet-stream"))
            return okay and (candidate.size == 0 or candidate.size >= MIN_FILE)
        _url, content_type, body, _headers = fetcher.get(candidate.url, candidate.referer, 64 * 1024)
        text = _text(body, content_type)
        if candidate.kind == "hls":
            candidate.master = "#EXT-X-STREAM-INF" in text
            return text.lstrip().startswith("#EXTM3U")
        return "<MPD" in text
    except OSError:
        return False


def find_in_page(url: str, say=lambda text: None) -> tuple[Candidate | None, str]:
    """페이지의 글과 안에 든 페이지들에서 영상을 찾는다. (찾은 것 또는 None, 페이지 제목)."""
    fetcher = _Fetcher()
    seen: set[str] = set()
    queue = [(url, "", 0)]
    title = ""
    while queue and len(seen) < MAX_PAGES:
        page, referer, depth = queue.pop(0)
        if page in seen:
            continue
        seen.add(page)
        try:
            final, content_type, body, _headers = fetcher.get(page, referer)
        except OSError:
            if depth == 0:
                raise
            continue
        kind = kind_of(final, content_type)
        if kind in ("hls", "dash") or (kind == "file" and depth > 0):     # 주소 자체가 영상이었다
            return Candidate(final, kind, referer), title
        if kind == "file":      # 처음 받은 주소가 영상 파일인데 엔진이 열지 못했다. 페이지가 아니므로 뒤져 볼 것이 없다
            return None, title
        candidates, frames, page_title = scan_html(_text(body, content_type), final)
        title = title or page_title
        for candidate in candidates:
            if _confirm(fetcher, candidate):
                return candidate, title
        if depth < MAX_DEPTH:
            queue += [(frame, final, depth + 1) for frame in frames if frame not in seen]
    return None, title


# ---- 2. 브라우저로 찾기 --------------------------------------------------------

def pick(candidates: list[Candidate]) -> Candidate | None:
    """브라우저가 받아 간 것들 가운데 재생할 것을 고른다: 대표 재생 목록, 재생 목록, 가장 큰 영상 파일 순."""
    for test in (lambda c: c.kind == "hls" and c.master, lambda c: c.kind == "hls", lambda c: c.kind == "dash"):
        chosen = next((c for c in candidates if test(c)), None)
        if chosen is not None:
            return chosen
    files = [c for c in candidates if c.kind == "file" and (c.size == 0 or c.size >= MIN_FILE)]
    return max(files, key=lambda c: c.size) if files else None


def find_in_browser(url: str, profile: Path, show: bool, timeout: float, say=lambda text: None) -> tuple[Candidate | None, str]:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise ScanError("브라우저로 찾으려면 playwright 가 필요합니다 (pip install playwright)") from None

    seen: list[Candidate] = []

    def on_response(response) -> None:
        try:
            if response.status >= 400:
                return
            kind = kind_of(response.url, response.headers.get("content-type", ""))
            if kind is None or not http_url(response.url) or any(c.url == response.url for c in seen):
                return
            sent = response.request.all_headers()
            names = {"referer": "Referer", "origin": "Origin", "user-agent": "User-Agent", "cookie": "Cookie"}
            candidate = Candidate(response.url, kind, headers={names[k]: v for k, v in sent.items() if k in names})
            if kind == "file":
                total = response.headers.get("content-range", "").rpartition("/")[2] or response.headers.get("content-length", "")
                candidate.size = int(total) if total.isdigit() else 0
            elif kind == "hls":
                try:
                    candidate.master = "#EXT-X-STREAM-INF" in response.text()
                except Exception:
                    pass
            seen.append(candidate)
        except Exception:       # 닫힌 프레임의 응답 등. 찾는 일을 멈출 이유는 아니다
            return

    profile.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        context = None
        for channel in ("chrome", "msedge", None):      # 설치된 Chrome, Edge, 없으면 playwright 가 받아 둔 것
            try:
                context = playwright.chromium.launch_persistent_context(
                    str(profile), channel=channel, headless=not show, no_viewport=show, accept_downloads=False,
                    args=["--mute-audio", "--autoplay-policy=no-user-gesture-required"])
                break
            except Exception:
                continue
        if context is None:
            raise ScanError("Chrome 이나 Edge 를 실행하지 못했습니다 (다른 찾기가 아직 돌고 있을 수도 있습니다)")
        try:
            context.on("response", on_response)
            page = context.pages[0] if context.pages else context.new_page()
            say("열린 브라우저 창에서 영상을 재생해 주세요" if show else "브라우저로 페이지를 여는 중")
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception:
                if not show:        # 보이는 창에서는 사용자가 주소를 고치거나 새로 고칠 수 있다
                    raise ScanError("브라우저에서 페이지를 열지 못했습니다") from None
            title = ""
            deadline = time.monotonic() + timeout
            first_seen = 0.0
            next_play = 0.0
            while time.monotonic() < deadline and context.pages:
                page = context.pages[0]
                now = time.monotonic()
                if seen and not first_seen:
                    first_seen = now
                if first_seen and now - first_seen >= SETTLE and pick(seen) is not None:
                    break
                if not show and now >= next_play:       # 보이는 창에서는 사용자가 직접 누른다
                    next_play = now + 2
                    for frame in page.frames:
                        try:
                            frame.evaluate(_PLAY)
                        except Exception:
                            pass
                try:
                    title = page.title() or title
                    page.wait_for_timeout(250)          # 브라우저의 일(응답 알림 포함)을 처리한다
                except Exception:
                    break
            return pick(seen), " ".join(title.split())
        finally:
            try:
                context.close()
            except Exception:
                pass


# ---- 실행 -------------------------------------------------------------------

def find(url: str, profile: Path, show: bool = False, timeout: float = 25.0, say=lambda text: None, only: str = "") -> dict:
    """영상을 찾아 {"url", "kind", "headers", "title", "via"} 를 돌려준다. 못 찾으면 ScanError.

    only: "page" 면 페이지의 글만 읽고, "browser" 면 브라우저로만 찾는다. 비우면 차례로 둘 다.
    """
    if not http_url(url):
        raise ScanError("http 나 https 로 시작하는 주소가 아닙니다")
    title = ""
    reason = "페이지에서 영상을 찾지 못했습니다"
    if not show and only != "browser":
        say("페이지를 읽는 중")
        try:
            candidate, title = find_in_page(url, say)
        except OSError as error:
            candidate, reason = None, f"페이지를 읽지 못했습니다: {error}"
        if candidate is not None:
            headers = {"User-Agent": USER_AGENT}
            if candidate.referer:
                headers["Referer"] = candidate.referer
            return {"url": candidate.url, "kind": candidate.kind, "headers": headers, "title": title, "via": "page"}
        if only == "page":
            raise ScanError(reason)
    try:
        candidate, browser_title = find_in_browser(url, profile, show, timeout, say)
    except ScanError as error:
        raise ScanError(f"{reason} ({error})" if not show and not only else str(error)) from None
    if candidate is None:
        raise ScanError("브라우저 창에서 영상이 재생되지 않았습니다" if show else reason)
    return {"url": candidate.url, "kind": candidate.kind, "headers": candidate.headers, "title": browser_title or title,
            "via": "browser"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="페이지에서 영상 주소를 찾는다.")
    parser.add_argument("url")
    parser.add_argument("--show", action="store_true", help="브라우저 창을 보이게 띄운다")
    parser.add_argument("--only", choices=["page", "browser"], default="", help="한 가지 방법만 쓴다")
    parser.add_argument("--profile", default="", help="브라우저의 로그인 정보를 둘 폴더")
    parser.add_argument("--timeout", type=float, default=0.0, help="브라우저에서 영상을 기다리는 시간 (초)")
    options = parser.parse_args(argv)

    def emit(message: dict) -> None:
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    profile = Path(options.profile) if options.profile else Path.home() / ".markplayer-browser"
    timeout = options.timeout or (300.0 if options.show else 25.0)
    try:
        emit({"stream": find(options.url, profile, options.show, timeout, lambda text: emit({"status": text}), options.only)})
        return 0
    except ScanError as error:
        emit({"error": str(error)})
    except Exception as error:      # 예상하지 못한 오류도 이유를 알리고 끝낸다
        emit({"error": f"{type(error).__name__}: {error}"})
    return 1


if __name__ == "__main__":
    sys.exit(main())
