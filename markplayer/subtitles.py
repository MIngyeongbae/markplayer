"""영상 옆의 자막 파일을 찾고, mpv 에 넘길 수 있는 형태로 준비한다."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from . import smi

SUB_EXTS = {".srt", ".ass", ".ssa", ".smi", ".sami", ".vtt", ".sub", ".idx", ".sup"}
VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts", ".m2ts", ".mts",
    ".mpg", ".mpeg", ".3gp", ".ogv", ".rmvb", ".rm", ".asf", ".vob", ".divx",
}
AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".wma"}
MEDIA_EXTS = VIDEO_EXTS | AUDIO_EXTS

_LANG_WORDS = {
    "ko": "ko", "kor": "ko", "kr": "ko", "korean": "ko", "한국어": "ko", "한글": "ko",
    "en": "en", "eng": "en", "english": "en", "영어": "en", "영문": "en",
    "ja": "ja", "jpn": "ja", "jp": "ja", "japanese": "ja", "일본어": "ja",
    "zh": "zh", "chi": "zh", "chs": "zh", "cht": "zh", "chinese": "zh", "중국어": "zh",
}


@dataclass
class SubSource:
    path: Path      # mpv 에 넘길 파일
    title: str
    lang: str = ""


def natural_key(name: str) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", name)]


def find_sidecars(video: Path) -> list[Path]:
    """영상과 이름이 같은 자막 파일들. 'movie.srt', 'movie.ko.srt' 둘 다 찾는다."""
    stem = video.stem.lower()
    found = []
    try:
        for item in video.parent.iterdir():
            if item.suffix.lower() not in SUB_EXTS or not item.is_file():
                continue
            name = item.stem.lower()
            if name == stem or name.startswith(stem + "."):
                found.append(item)
    except OSError:
        return []
    idx_stems = {p.stem.lower() for p in found if p.suffix.lower() == ".idx"}
    found = [p for p in found if not (p.suffix.lower() == ".sub" and p.stem.lower() in idx_stems)]
    return sorted(found, key=lambda p: (p.stem.lower() != stem, natural_key(p.name)))


def lang_from_name(sub: Path, video_stem: str = "") -> str:
    """'movie.ko.srt' 처럼 파일 이름 끝에 붙은 언어 표시를 읽는다."""
    stem = sub.stem
    if video_stem and stem.lower().startswith(video_stem.lower()):
        stem = stem[len(video_stem):]
    for token in reversed(re.split(r"[.\-_ \[\]()]+", stem)):
        if token.lower() in _LANG_WORDS:
            return _LANG_WORDS[token.lower()]
    return ""


def prepare(sub: Path, cache_dir: Path, video_stem: str = "", codepage: str = "cp949") -> list[SubSource]:
    """자막 파일 하나를 mpv 에 넘길 목록으로 바꾼다. SMI 는 언어별 SRT 로 변환한다."""
    if sub.suffix.lower() in (".smi", ".sami"):
        try:
            data = sub.read_bytes()
        except OSError:
            return []
        tracks = smi.parse(smi.decode(data, codepage))
        if tracks:
            stat = sub.stat()
            tag = hashlib.sha1(f"{sub}|{stat.st_mtime_ns}|{stat.st_size}".encode()).hexdigest()[:12]
            sources = []
            for track in tracks:
                out = cache_dir / f"{tag}.{track.cls}.srt"
                out.write_text(track.to_srt(), encoding="utf-8")
                sources.append(SubSource(out, f"{track.title} ({sub.name})", track.lang))
            return sources
    return [SubSource(sub, sub.name, lang_from_name(sub, video_stem))]


def pick_default(sources: list[SubSource], preferred: str) -> int:
    """먼저 보여줄 자막의 번호. 원하는 언어가 있으면 그것, 없으면 첫 번째."""
    for index, source in enumerate(sources):
        if preferred and source.lang == preferred:
            return index
    return 0 if sources else -1


def siblings(media: Path) -> list[Path]:
    """같은 폴더의 영상/음악 파일을 이름 순서로."""
    try:
        files = [p for p in media.parent.iterdir() if p.suffix.lower() in MEDIA_EXTS and p.is_file()]
    except OSError:
        return [media]
    return sorted(files, key=lambda p: natural_key(p.name)) or [media]
