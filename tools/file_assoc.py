"""Windows 의 '연결 프로그램' 목록에 MarkPlayer 를 올리거나 내린다.

    .venv\\Scripts\\python.exe tools\\file_assoc.py            # 올리기
    .venv\\Scripts\\python.exe tools\\file_assoc.py --remove   # 내리기

지금 로그인한 사용자에게만 적용되고 (레지스트리 HKEY_CURRENT_USER) 관리자 권한이 필요 없다.
기본 프로그램은 바꾸지 않는다. Windows 가 프로그램이 기본 앱을 바꾸는 것을 막아 두었으므로,
기본으로 쓰려면 영상 파일 우클릭 → 연결 프로그램 → 다른 앱 선택에서 직접 고른다.
프로그램 폴더를 옮기면 다시 실행해야 한다 (실행 파일의 전체 경로를 적어 두기 때문).
"""
import argparse
import ctypes
import sys
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from markplayer.subtitles import MEDIA_EXTS, VIDEO_EXTS  # noqa: E402

APP = "MarkPlayer"
EXE = ROOT / "MarkPlayer.exe"
HKCU = winreg.HKEY_CURRENT_USER
CLASSES = r"Software\Classes"
APP_KEY = rf"{CLASSES}\Applications\{EXE.name}"
CAPABILITIES = rf"Software\{APP}\Capabilities"
REGISTERED = r"Software\RegisteredApplications"
MENU_EXTS = sorted(VIDEO_EXTS - {".ts"})    # .ts 는 TypeScript 소스와 겹쳐서 메뉴에 바로 올리지 않는다


def progid(ext: str) -> str:
    return APP + ext                        # MarkPlayer.mkv


def set_value(path: str, name: str, value, kind=winreg.REG_SZ) -> None:
    with winreg.CreateKeyEx(HKCU, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, name, 0, kind, value)


def delete_value(path: str, name: str) -> None:
    try:
        with winreg.OpenKey(HKCU, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def delete_tree(path: str) -> None:
    try:
        with winreg.OpenKey(HKCU, path, 0, winreg.KEY_READ) as key:
            children = [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]
    except FileNotFoundError:
        return
    for child in children:
        delete_tree(rf"{path}\{child}")
    winreg.DeleteKey(HKCU, path)


def delete_if_empty(path: str) -> None:
    try:
        with winreg.OpenKey(HKCU, path, 0, winreg.KEY_READ) as key:
            subkeys, values, _ = winreg.QueryInfoKey(key)
    except FileNotFoundError:
        return
    if not subkeys and not values:
        winreg.DeleteKey(HKCU, path)


def register() -> None:
    if not EXE.exists():
        raise SystemExit(f"{EXE} 가 없습니다. 먼저 tools\\build_launcher.py 를 실행해 주세요.")
    command = f'"{EXE}" "%1"'

    # '다른 앱 선택' 의 전체 목록에 나오는 이름과 실행 명령
    set_value(APP_KEY, "FriendlyAppName", APP)
    set_value(rf"{APP_KEY}\shell\open\command", "", command)
    for ext in sorted(MEDIA_EXTS):
        set_value(rf"{APP_KEY}\SupportedTypes", ext, "")

    # 설정 → 기본 앱에 나오게 하는 등록
    set_value(CAPABILITIES, "ApplicationName", APP)
    set_value(CAPABILITIES, "ApplicationDescription", "광고 없는 동영상 플레이어")
    set_value(REGISTERED, APP, CAPABILITIES)

    # 확장자마다: 파일 종류 하나를 만들고, 그 확장자의 '연결 프로그램' 후보에 더한다 (기본값은 건드리지 않는다)
    for ext in MENU_EXTS:
        kind = rf"{CLASSES}\{progid(ext)}"
        set_value(kind, "", f"{ext[1:].upper()} 동영상")
        set_value(rf"{kind}\DefaultIcon", "", f'"{EXE}",0')
        set_value(rf"{kind}\shell\open", "FriendlyAppName", APP)
        set_value(rf"{kind}\shell\open\command", "", command)
        set_value(rf"{CLASSES}\{ext}\OpenWithProgids", progid(ext), None, winreg.REG_NONE)
        set_value(rf"{CAPABILITIES}\FileAssociations", ext, progid(ext))


def unregister() -> None:
    for ext in MENU_EXTS:
        delete_value(rf"{CLASSES}\{ext}\OpenWithProgids", progid(ext))
        delete_if_empty(rf"{CLASSES}\{ext}\OpenWithProgids")
        delete_if_empty(rf"{CLASSES}\{ext}")
        delete_tree(rf"{CLASSES}\{progid(ext)}")
    delete_value(REGISTERED, APP)
    delete_tree(rf"Software\{APP}")
    delete_tree(APP_KEY)


def main() -> int:
    parser = argparse.ArgumentParser(description="'연결 프로그램' 목록에 MarkPlayer 를 올리거나 내린다.")
    parser.add_argument("--remove", action="store_true", help="등록한 것을 지운다")
    opts = parser.parse_args()
    if opts.remove:
        unregister()
        print("'연결 프로그램' 목록에서 내렸습니다.")
    else:
        register()
        print(f"'연결 프로그램' 목록에 올렸습니다: {', '.join(MENU_EXTS)}")
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)     # 탐색기에 연결이 바뀌었다고 알린다
    return 0


if __name__ == "__main__":
    sys.exit(main())
