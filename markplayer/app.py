"""프로그램 시작점.

    MarkPlayer.exe [파일...] [--new-window]

이미 떠 있는 창이 있으면 파일을 그 창으로 넘기고 끝낸다 (설정의 single_instance, 기본 켜짐).
--new-window 를 주면 창을 하나 더 띄운다.
"""
from __future__ import annotations

import ctypes
import locale
import os
import sys
import time
import traceback
from pathlib import Path

from . import single
from .settings import APP_NAME, Settings, data_dir, prune, sub_dir
from .theme import STYLE, apply_theme  # noqa: F401  (시험 코드가 여기서 가져다 쓴다)


def _log_exception(kind, value, trace) -> None:
    text = "".join(traceback.format_exception(kind, value, trace))
    try:
        with open(data_dir() / "error.log", "a", encoding="utf-8") as handle:
            handle.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n{text}\n")
    except OSError:
        pass
    if sys.stderr is not None:
        sys.stderr.write(text)


def _file_arguments(argv: list[str]) -> list[str]:
    """명령줄에서 받은 파일. 상대 경로는 지금 폴더 기준의 전체 경로로 바꾼다 (다른 창으로 넘겨도 통하게)."""
    files = []
    for arg in argv[1:]:
        if arg.startswith("--"):
            continue
        files.append(os.path.abspath(arg) if os.path.exists(arg) else arg)
    return files


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    sys.excepthook = _log_exception
    files = _file_arguments(argv)
    settings = Settings.load()

    # 창을 띄우기 전에, 떠 있는 창이 있는지부터 본다 (있으면 0.1초 안에 끝난다)
    share_window = bool(settings["single_instance"]) and "--new-window" not in argv
    first = True
    if share_window:
        if single.send(files):
            return 0
        first = single.claim()
        if not first and single.send(files, wait=5.0):     # 다른 창이 막 뜨는 중이면 준비될 때까지 기다린다
            return 0

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    try:    # 작업 표시줄에 파이썬 아이콘 대신 이 프로그램의 아이콘이 나오게 한다
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
    except (AttributeError, OSError):
        pass
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(QIcon(str(Path(__file__).parent / "assets" / "markplayer.ico")))
    apply_theme(app)
    locale.setlocale(locale.LC_NUMERIC, "C")    # mpv 는 숫자를 '.' 소수점으로 읽어야 한다

    try:
        from .mainwindow import MainWindow
    except OSError as exc:
        QMessageBox.critical(None, APP_NAME, "재생 엔진(libmpv-2.dll)을 불러오지 못했습니다.\n"
                             f"tools\\fetch_mpv.py 를 실행해 받아 주세요.\n\n{exc}")
        return 1

    prune(sub_dir("captures"), keep=30)
    prune(sub_dir("subcache"), max_age_days=14)

    window = MainWindow(settings)
    server = single.make_server(app) if share_window and first else None    # 이 함수가 끝날 때까지 살아 있다
    if server is not None:
        server.received.connect(window.receive_files)
    window.show()
    if files:
        QTimer.singleShot(0, lambda: window.open_paths(files))
    return app.exec()
