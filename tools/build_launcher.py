"""MarkPlayer.exe (실행 파일) 와 아이콘을 만든다.

    .venv\\Scripts\\python.exe tools\\build_launcher.py

MarkPlayer.exe 는 같은 폴더의 .venv 로 run.py 를 실행해 주는 작은 프로그램이다 (tools\\launcher.cs).
Windows 에 들어 있는 C# 컴파일러로 만들므로 따로 설치할 것은 없다.
Windows 의 '연결 프로그램' 목록에는 .bat 이 아니라 .exe 만 올라가기 때문에 필요하다.
"""
import os
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
ICON = ROOT / "markplayer" / "assets" / "markplayer.ico"
SOURCE = ROOT / "tools" / "launcher.cs"
EXE = ROOT / "MarkPlayer.exe"


def draw_icon(path: Path) -> None:
    """어두운 바탕에 재생 삼각형, 그 둘레에 노란 표시 테두리의 네 모서리."""
    s = 4                                           # 크게 그린 뒤 줄여서 가장자리를 매끄럽게
    image = Image.new("RGBA", (256 * s, 256 * s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((8 * s, 8 * s, 248 * s, 248 * s), radius=52 * s, fill=(30, 32, 38, 255))
    draw.polygon([(102 * s, 78 * s), (102 * s, 178 * s), (186 * s, 128 * s)], fill=(255, 255, 255, 255))
    near, far, arm = 46 * s, 210 * s, 44 * s
    for x, y, dx, dy in ((near, near, 1, 1), (far, near, -1, 1), (near, far, 1, -1), (far, far, -1, -1)):
        draw.line([(x + dx * arm, y), (x, y), (x, y + dy * arm)], fill=(255, 212, 0, 255), width=16 * s, joint="curve")
    path.parent.mkdir(parents=True, exist_ok=True)
    image.resize((256, 256), Image.LANCZOS).save(
        path, format="ICO", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


def find_compiler() -> Path:
    windows = Path(os.environ.get("WINDIR", r"C:\Windows"))
    for folder in ("Framework64", "Framework"):
        csc = windows / "Microsoft.NET" / folder / "v4.0.30319" / "csc.exe"
        if csc.exists():
            return csc
    raise SystemExit("C# 컴파일러(csc.exe)를 찾지 못했습니다. .NET Framework 4 가 필요합니다.")


def main() -> int:
    draw_icon(ICON)
    result = subprocess.run([str(find_compiler()), "/nologo", "/target:winexe", "/optimize+", "/codepage:65001",
                             f"/win32icon:{ICON}", f"/out:{EXE}", str(SOURCE)])
    if result.returncode:
        return result.returncode
    print(f"만들었습니다: {EXE} ({EXE.stat().st_size // 1024}KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
