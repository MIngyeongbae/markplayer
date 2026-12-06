"""mpv 엔진(libmpv-2.dll)을 받아 vendor/mpv 에 넣는다.

mpv.io 가 안내하는 Windows 빌드(shinchiro/mpv-winbuild-cmake)의 최신 릴리스에서
x86_64 개발용 묶음을 받아, GitHub 가 알려주는 sha256 과 맞는지 확인한 뒤 DLL 만 꺼낸다.

    .venv\\Scripts\\python.exe -I tools\\fetch_mpv.py
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

REPO = "shinchiro/mpv-winbuild-cmake"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = re.compile(r"^mpv-dev-x86_64-\d{8}-git-[0-9a-f]+\.7z$")
DLL = "libmpv-2.dll"
DEST = Path(__file__).resolve().parent.parent / "vendor" / "mpv"
UA = {"User-Agent": "fetch-mpv", "Accept": "application/vnd.github+json"}


def find_extractor() -> tuple[str, str] | None:
    """7z 를 풀 수 있는 프로그램을 찾는다. (경로, 종류) 를 돌려준다."""
    for name in ("7z", "7za", "7zr"):
        if found := shutil.which(name):
            return found, "7z"
    for path, kind in (
        (r"C:\Program Files\7-Zip\7z.exe", "7z"),
        (r"C:\Program Files (x86)\7-Zip\7z.exe", "7z"),
        (r"C:\Program Files\Bandizip\bz.exe", "bandizip"),
    ):
        if Path(path).is_file():
            return path, kind
    return None


def main() -> int:
    extractor = find_extractor()
    if extractor is None:
        print("7z 를 풀 프로그램이 없습니다. 7-Zip 이나 반디집을 설치한 뒤 다시 실행하세요.", file=sys.stderr)
        return 1
    tool, kind = extractor

    with urllib.request.urlopen(urllib.request.Request(API, headers=UA), timeout=30) as r:
        release = json.load(r)
    asset = next((a for a in release["assets"] if ASSET.match(a["name"])), None)
    if asset is None:
        print("x86_64 개발용 묶음을 찾지 못했습니다.", file=sys.stderr)
        return 1
    digest = (asset.get("digest") or "").removeprefix("sha256:")
    print(f"{release['tag_name']}: {asset['name']} ({asset['size'] / 1e6:.1f} MB)")

    work = Path(tempfile.mkdtemp(prefix="fetch-mpv-"))
    try:
        archive = work / asset["name"]
        sha = hashlib.sha256()
        req = urllib.request.Request(asset["browser_download_url"], headers={"User-Agent": "fetch-mpv"})
        with urllib.request.urlopen(req, timeout=120) as r, open(archive, "wb") as f:
            while chunk := r.read(1 << 20):
                sha.update(chunk)
                f.write(chunk)
        if digest and sha.hexdigest() != digest:
            print(f"sha256 불일치: 받은 것 {sha.hexdigest()}, 기대 {digest}", file=sys.stderr)
            return 1
        print("sha256", "확인됨" if digest else "(릴리스에 값이 없어 확인 못 함)", sha.hexdigest())

        out = work / "out"
        out.mkdir()
        if kind == "bandizip":
            cmd = [tool, "x", "-y", f"-o:{out}", str(archive), DLL]
        else:
            cmd = [tool, "e", "-y", f"-o{out}", str(archive), DLL]
        done = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        if not (out / DLL).is_file():
            print(f"압축 풀기 실패 ({tool}):\n{done.stdout}\n{done.stderr}", file=sys.stderr)
            return 1
        DEST.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / DLL, DEST / DLL)
        (DEST / "VERSION.txt").write_text(
            f"{asset['name']}\n{asset['browser_download_url']}\nsha256 {sha.hexdigest()}\n",
            encoding="utf-8",
        )
        print(f"{DEST / DLL} ({(DEST / DLL).stat().st_size / 1e6:.1f} MB)")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
