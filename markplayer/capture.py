"""멈춘 화면과 표시한 부분을 그림 파일로 저장한다. AI 에게 넘길 재료."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw

from .geometry import Rect, norm_to_pixels

CROP_MAX_SIDE = 1568    # 이보다 크면 줄인다
CROP_MIN_SIDE = 320     # 긴 쪽이 이보다 작으면 키운다 (작은 글자, 작은 물건)
FRAME_MAX_SIDE = 1280


@dataclass
class Capture:
    folder: Path
    frame: Path                 # 전체 화면 (표시가 있으면 노란 사각형이 그려져 있다)
    crop: Path | None           # 표시한 부분. 표시 없이 물으면 None
    title: str = ""
    position: float = 0.0
    duration: float = 0.0
    subtitle: str = ""

    @property
    def images(self) -> list[Path]:
        return [self.crop, self.frame] if self.crop else [self.frame]

    @property
    def thumbnail(self) -> Path:
        return self.crop or self.frame


def _fit(image: Image.Image, max_side: int, min_side: int = 0) -> Image.Image:
    longest = max(image.size)
    if longest > max_side:
        scale = max_side / longest
    elif min_side and longest < min_side:
        scale = min(4.0, min_side / longest)
    else:
        return image
    size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
    return image.resize(size, Image.LANCZOS)


def save_capture(base: Path, frame: Image.Image, rect: Rect | None, **meta) -> Capture:
    folder = base / time.strftime("%Y%m%d-%H%M%S")
    suffix = 1
    while folder.exists():
        suffix += 1
        folder = base / f"{time.strftime('%Y%m%d-%H%M%S')}-{suffix}"
    folder.mkdir(parents=True)

    crop_path = None
    context = frame.copy()
    if rect is not None:
        box = norm_to_pixels(rect, frame.width, frame.height)
        crop_path = folder / "crop.png"
        _fit(frame.crop(box), CROP_MAX_SIDE, CROP_MIN_SIDE).save(crop_path)
        width = max(3, frame.width // 320)
        draw = ImageDraw.Draw(context)
        draw.rectangle(box, outline=(0, 0, 0), width=width + 2)
        draw.rectangle(box, outline=(255, 229, 0), width=width)
    frame_path = folder / "frame.jpg"
    _fit(context, FRAME_MAX_SIDE).save(frame_path, quality=88)
    return Capture(folder, frame_path, crop_path, **meta)


def format_time(seconds: float, long: bool | None = None) -> str:
    seconds = max(0, int(seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if long is None:
        long = hours > 0
    return f"{hours}:{minutes:02d}:{secs:02d}" if long else f"{minutes:02d}:{secs:02d}"
