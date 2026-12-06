"""MarkPlayer: 광고 없는 동영상 플레이어. 부가 기능은 확장 기능(플러그인)으로 붙는다."""
import os
from pathlib import Path

__version__ = "0.2.0"

# mpv 엔진(libmpv-2.dll)은 vendor/mpv 에 둔다. `import mpv` 가 PATH 에서 찾으므로 먼저 넣어 둔다.
_vendor = Path(__file__).resolve().parent.parent / "vendor" / "mpv"
if _vendor.is_dir():
    os.environ["PATH"] = str(_vendor) + os.pathsep + os.environ.get("PATH", "")
