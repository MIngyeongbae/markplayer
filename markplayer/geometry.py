"""화면 좌표와 영상 좌표 사이의 변환.

mpv 의 osd-dimensions 는 창 크기(w, h)와 영상 바깥 여백(ml, mr, mt, mb)을 알려준다.
표시(드래그한 사각형)는 영상 기준 0~1 비율로 보관한다. 그래야 창 크기가 바뀌어도 같은 자리를 가리킨다.
"""
from __future__ import annotations

from dataclasses import dataclass

Rect = tuple[float, float, float, float]


@dataclass(frozen=True)
class OsdDims:
    w: int
    h: int
    ml: int = 0
    mr: int = 0
    mt: int = 0
    mb: int = 0

    @classmethod
    def from_mpv(cls, value) -> "OsdDims | None":
        if not isinstance(value, dict) or not value.get("w") or not value.get("h"):
            return None
        return cls(*(int(value.get(k) or 0) for k in ("w", "h", "ml", "mr", "mt", "mb")))

    @property
    def video(self) -> Rect:
        """영상이 그려지는 자리 (x, y, 너비, 높이). 확대 중이면 창 밖으로 나갈 수 있다."""
        return (self.ml, self.mt, self.w - self.ml - self.mr, self.h - self.mt - self.mb)


def _clamp01(value: float) -> float:
    return min(1.0, max(0.0, value))


def rect_to_norm(x1: float, y1: float, x2: float, y2: float, dims: OsdDims) -> Rect | None:
    """창 픽셀 좌표의 두 점을 영상 기준 비율 사각형으로 바꾼다. 영상 밖은 잘라낸다."""
    vx, vy, vw, vh = dims.video
    if vw <= 0 or vh <= 0:
        return None
    u1, u2 = sorted((_clamp01((x1 - vx) / vw), _clamp01((x2 - vx) / vw)))
    v1, v2 = sorted((_clamp01((y1 - vy) / vh), _clamp01((y2 - vy) / vh)))
    return (u1, v1, u2, v2)


def norm_to_osd(rect: Rect, dims: OsdDims) -> tuple[int, int, int, int]:
    vx, vy, vw, vh = dims.video
    u1, v1, u2, v2 = rect
    return (round(vx + u1 * vw), round(vy + v1 * vh), round(vx + u2 * vw), round(vy + v2 * vh))


def norm_to_pixels(rect: Rect, width: int, height: int) -> tuple[int, int, int, int]:
    """비율 사각형을 그림의 픽셀 상자로 바꾼다."""
    u1, v1, u2, v2 = rect
    left, top = int(u1 * width), int(v1 * height)
    right, bottom = round(u2 * width), round(v2 * height)
    return (left, top, max(left + 1, min(width, right)), max(top + 1, min(height, bottom)))
