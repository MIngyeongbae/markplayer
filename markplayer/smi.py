"""SMI(SAMI) 자막을 언어별 SRT 로 바꾼다.

mpv 가 쓰는 FFmpeg 은 한 파일에 여러 언어가 든 SMI 를 한 덩어리로 읽어 언어가 겹쳐 나온다.
그래서 직접 읽어 언어(Class)별로 나눈 뒤 SRT 로 넘긴다.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_SYNC = re.compile(r"<\s*SYNC\b[^>]*?\bStart\s*=\s*[\"']?\s*(-?\d+)[^>]*>", re.I)
_P = re.compile(r"<\s*P\b([^>]*)>", re.I)
_CLASS_ATTR = re.compile(r"\bclass\s*=\s*[\"']?\s*([\w\-]+)", re.I)
_STYLE_CLASS = re.compile(r"\.([\w\-]+)\s*\{([^}]*)\}", re.S)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BR = re.compile(r"<\s*br\s*/?\s*>", re.I)
_TAG = re.compile(r"<\s*(/?)\s*([a-zA-Z][\w]*)\b([^>]*)>")
_COLOR_ATTR = re.compile(r"\bcolor\s*=\s*[\"']?\s*(#?[\w]+)", re.I)
_RT = re.compile(r"<\s*rt\b[^>]*>.*?<\s*/\s*rt\s*>", re.I | re.S)

_LANG_BY_CLASS = {
    "KRCC": "ko", "KOCC": "ko", "KRCC1": "ko",
    "ENCC": "en", "EGCC": "en", "ENUSCC": "en", "ENGCC": "en",
    "JPCC": "ja", "JACC": "ja",
    "CNCC": "zh", "ZHCC": "zh", "CHCC": "zh",
}
_TITLE_BY_LANG = {"ko": "한국어", "en": "English", "ja": "日本語", "zh": "中文"}
_KEEP = {"b", "i", "u"}


@dataclass
class SmiTrack:
    cls: str
    lang: str = ""
    title: str = ""
    cues: list[tuple[int, int, str]] = field(default_factory=list)  # (시작 ms, 끝 ms, 글)

    def to_srt(self) -> str:
        out = []
        for index, (start, end, text) in enumerate(self.cues, 1):
            out.append(f"{index}\n{_stamp(start)} --> {_stamp(end)}\n{text}\n")
        return "\n".join(out)


def decode(data: bytes, fallback: str = "cp949") -> str:
    """자막 파일의 글자 인코딩을 판별해 읽는다. BOM, UTF-8, 그다음 한국어(CP949) 순서."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data[3:].decode("utf-8", "replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", "replace")
    head = data[:400]
    if head and head.count(b"\x00") > len(head) // 4:  # BOM 없는 UTF-16
        return data.decode("utf-16-le" if head[1:2] == b"\x00" else "utf-16-be", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    try:
        return data.decode(fallback)
    except (UnicodeDecodeError, LookupError):
        return data.decode("cp949", "replace")


def looks_like_smi(text: str) -> bool:
    head = text[:4000].lower()
    return "<sami" in head or "<sync" in head


def parse(text: str) -> list[SmiTrack]:
    syncs = list(_SYNC.finditer(text))
    if not syncs:
        return []
    tracks: dict[str, SmiTrack] = {}
    for match in _STYLE_CLASS.finditer(text[: syncs[0].start()]):
        name = match.group(1).upper()
        props = _props(match.group(2))
        if "lang" not in props and "name" not in props and name not in _LANG_BY_CLASS:
            continue  # 자막 언어가 아닌 일반 CSS 클래스
        lang = props.get("lang", "")[:2].lower() or _LANG_BY_CLASS.get(name, "")
        tracks[name] = SmiTrack(name, lang, props.get("name", ""))
    default_cls = next(iter(tracks), "SUB")

    entries: dict[str, list[tuple[int, str]]] = {}
    for index, sync in enumerate(syncs):
        start = int(sync.group(1))
        end = syncs[index + 1].start() if index + 1 < len(syncs) else len(text)
        chunk = _COMMENT.sub("", text[sync.end():end])
        for cls, body in _split_paragraphs(chunk, default_cls):
            entries.setdefault(cls, []).append((start, _clean(body)))

    result = []
    for cls in [*tracks, *(c for c in entries if c not in tracks)]:
        track = tracks.get(cls) or SmiTrack(cls, _LANG_BY_CLASS.get(cls, ""))
        track.cues = _build_cues(entries.get(cls, []))
        if not track.cues:
            continue
        track.title = track.title or _TITLE_BY_LANG.get(track.lang, "") or cls
        result.append(track)
    return result


def _props(block: str) -> dict[str, str]:
    props = {}
    for item in block.split(";"):
        key, sep, value = item.partition(":")
        if sep:
            props[key.strip().lower()] = value.strip().strip("\"'")
    return props


def _split_paragraphs(chunk: str, default_cls: str) -> list[tuple[str, str]]:
    paragraphs = list(_P.finditer(chunk))
    if not paragraphs:
        return [(default_cls, chunk)]
    parts = []
    lead = chunk[: paragraphs[0].start()]
    if _clean(lead):
        parts.append((default_cls, lead))
    for index, para in enumerate(paragraphs):
        found = _CLASS_ATTR.search(para.group(1))
        cls = found.group(1).upper() if found else default_cls
        end = paragraphs[index + 1].start() if index + 1 < len(paragraphs) else len(chunk)
        parts.append((cls, chunk[para.end():end]))
    return parts


def _clean(body: str) -> str:
    """한 대사의 HTML 을 SRT 에 넣을 글로 바꾼다. 굵게/기울임/밑줄/글자색만 남긴다."""
    body = _RT.sub("", body)
    body = re.sub(r"[\r\n\t]+", " ", body)
    body = _BR.sub("\n", body)
    open_tags: list[tuple[str, bool]] = []  # (태그 이름, SRT 로 내보냈는지)

    def convert(match: re.Match) -> str:
        closing, name, attrs = match.group(1), match.group(2).lower(), match.group(3)
        if name not in _KEEP and name != "font":
            return ""
        if closing:
            for i in range(len(open_tags) - 1, -1, -1):
                if open_tags[i][0] == name:
                    emitted = open_tags.pop(i)[1]
                    return f"</{name}>" if emitted else ""
            return ""
        if name == "font":
            color = _COLOR_ATTR.search(attrs)
            if not color:
                open_tags.append((name, False))
                return ""
            value = color.group(1)
            if re.fullmatch(r"[0-9a-fA-F]{6}", value):
                value = "#" + value
            open_tags.append((name, True))
            return f'<font color="{value}">'
        open_tags.append((name, True))
        return f"<{name}>"

    body = _TAG.sub(convert, body)
    body = html.unescape(body).replace("\xa0", " ")
    lines = [re.sub(r" {2,}", " ", line).strip() for line in body.split("\n")]
    text = "\n".join(line for line in lines if line)
    if not re.sub(r"<[^>]*>", "", text).strip():
        return ""
    for name, emitted in reversed(open_tags):
        if emitted:
            text += f"</{name}>"
    return text


def _build_cues(entries: list[tuple[int, str]]) -> list[tuple[int, int, str]]:
    """(시작, 글) 목록을 (시작, 끝, 글) 로. 끝은 같은 언어의 다음 SYNC 시각이다. 빈 글은 '지우기' 표시."""
    merged: list[list] = []
    for start, text in sorted(entries, key=lambda item: item[0]):
        if merged and merged[-1][0] == start:
            if text:
                merged[-1][1] = f"{merged[-1][1]}\n{text}" if merged[-1][1] else text
        else:
            merged.append([start, text])
    cues = []
    for index, (start, text) in enumerate(merged):
        if not text:
            continue
        if index + 1 < len(merged):
            end = merged[index + 1][0]
        else:
            end = start + min(6000, max(2000, 1500 + 70 * len(text)))
        start = max(0, start)
        if end > start:
            cues.append((start, end, text))
    return cues


def _stamp(ms: int) -> str:
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, millis = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"
