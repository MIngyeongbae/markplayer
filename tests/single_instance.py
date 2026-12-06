"""창을 하나만 띄우는지 확인하는 시험. 진짜 MarkPlayer.exe 를 여러 번 실행해 본다.

    .venv\\Scripts\\python.exe tests\\single_instance.py <영상> <작업 폴더>

설정과 통로는 작업 폴더 안에 따로 두므로, 평소 쓰는 플레이어가 떠 있어도 서로 섞이지 않는다.
소리는 끄고 돌린다. 창이 몇 번 떴다 닫힌다.
"""
import ctypes
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE = ROOT / "MarkPlayer.exe"
PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"

source, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
data = work / "data"
shutil.rmtree(data, ignore_errors=True)
data.mkdir(parents=True)
(data / "settings.json").write_text('{"mute": true}', encoding="ascii")
one, two = work / "하나 one.mp4", work / "둘 two.mp4"          # 한글과 공백이 든 이름이 그대로 넘어가는지도 본다
for target in (one, two):
    if not target.exists():
        shutil.copyfile(source, target)
env = dict(os.environ, MARKPLAYER_DATA=str(data))

user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.IsIconic.argtypes = [wintypes.HWND]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
failures = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


def windows() -> dict:
    """이 시험의 영상 이름이 제목에 든 플레이어 창: {hwnd: 제목}."""
    found = {}

    def visit(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            buffer = ctypes.create_unicode_buffer(300)
            user32.GetWindowTextW(hwnd, buffer, 300)
            if buffer.value in (f"{one.name} - MarkPlayer", f"{two.name} - MarkPlayer"):
                found[hwnd] = buffer.value
        return True

    user32.EnumWindows(ENUM(visit), 0)
    return found


def wait(condition, timeout=15.0):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def titles() -> list:
    return sorted(windows().values())


def launch(*args, exe=True):
    command = [str(EXE), *map(str, args)] if exe else [str(PYTHON), str(ROOT / "run.py"), *map(str, args)]
    return subprocess.Popen(command, env=env, cwd=str(work))


try:
    # ---- 1. 처음 실행 ----
    started = time.time()
    launch(one)
    check("처음 실행하면 창이 뜸", wait(lambda: titles() == [f"{one.name} - MarkPlayer"]), f"{time.time() - started:.2f}초")
    first = next(iter(windows()))
    time.sleep(1.0)

    # ---- 2. 떠 있는 동안 다른 파일을 연다 (탐색기에서 더블클릭한 것과 같다) ----
    started = time.time()
    second = launch(two)
    changed = wait(lambda: titles() == [f"{two.name} - MarkPlayer"], 10)
    took = time.time() - started
    check("다른 파일을 열면 떠 있는 창의 영상이 바뀜", changed and list(windows()) == [first], f"{took:.2f}초, 창 {titles()}")
    check("넘겨준 쪽은 바로 끝남", wait(lambda: second.poll() is not None, 5) and second.returncode == 0,
          f"끝난 코드 {second.returncode}")
    time.sleep(1.5)
    check("창은 여전히 하나", len(windows()) == 1, str(titles()))

    # ---- 3. MarkPlayer.exe 를 거치지 않고 파이썬으로 실행해도 넘어간다 ----
    started = time.time()
    third = launch(one, exe=False)
    changed = wait(lambda: titles() == [f"{one.name} - MarkPlayer"], 10)
    check("파이썬으로 직접 실행해도 떠 있는 창으로 넘어감", changed and list(windows()) == [first],
          f"{time.time() - started:.2f}초")
    check("그 프로세스도 끝남", wait(lambda: third.poll() is not None, 8) and third.returncode == 0)

    # ---- 4. 작업 폴더 기준의 상대 경로 ----
    launch(two.name)
    check("상대 경로로 열어도 넘어감", wait(lambda: titles() == [f"{two.name} - MarkPlayer"], 10), str(titles()))

    # ---- 5. 최소화해 둔 창으로 넘기면 다시 나타난다 ----
    user32.ShowWindow(first, 6)      # SW_MINIMIZE
    wait(lambda: bool(user32.IsIconic(first)), 3)
    launch(one)
    restored = wait(lambda: not user32.IsIconic(first) and titles() == [f"{one.name} - MarkPlayer"], 10)
    check("최소화해 둔 창이 다시 나타남", restored)
    time.sleep(0.5)
    front = user32.GetForegroundWindow() == first
    print(("PASS " if front else "참고 ") + "넘겨받은 창이 맨 앞으로 옴" + ("" if front else
          "  [맨 앞으로 오지 못함: 다른 프로그램을 쓰는 중이면 Windows 가 막는다. 작업 표시줄에서 깜빡인다]"), flush=True)

    # ---- 6. 파일 없이 한 번 더 실행하면 떠 있는 창만 앞으로 온다 ----
    fourth = launch()
    check("파일 없이 실행하면 새 창이 뜨지 않음", wait(lambda: fourth.poll() is not None, 5) and len(windows()) == 1)

    # ---- 7. 일부러 새 창 ----
    launch("--new-window", two)
    check("--new-window 를 주면 창이 하나 더 뜸", wait(lambda: titles() == [f"{two.name} - MarkPlayer", f"{one.name} - MarkPlayer"]
                                              or len(windows()) == 2, 15), str(titles()))
finally:
    for hwnd in list(windows()):
        user32.PostMessageW(hwnd, 0x0010, 0, 0)      # WM_CLOSE
    closed = wait(lambda: not windows(), 10)
    check("창을 닫으면 모두 끝남", closed, str(titles()))

# ---- 8. 떠 있는 창이 없을 때 여러 파일을 한꺼번에 연다 (탐색기에서 여러 개를 골라 연 것과 같다) ----
time.sleep(1.0)
try:
    for target in (one, two, one):
        launch(target)
    wait(lambda: len(windows()) >= 1, 15)
    time.sleep(6.0)
    check("동시에 여러 번 실행해도 창은 하나", len(windows()) == 1, str(titles()))
finally:
    for hwnd in list(windows()):
        user32.PostMessageW(hwnd, 0x0010, 0, 0)
    wait(lambda: not windows(), 10)

print(f"\n{'실패 ' + str(len(failures)) + '건: ' + ', '.join(failures) if failures else '모두 통과'}")
sys.exit(1 if failures else 0)
