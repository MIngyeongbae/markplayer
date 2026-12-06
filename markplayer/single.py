"""창을 하나만 띄운다: 이미 떠 있는 플레이어가 있으면 열 파일을 그쪽으로 넘기고 끝낸다.

같은 데이터 폴더를 쓰는 플레이어끼리만 서로를 찾는다 (사용자마다, 시험마다 따로).
통로는 Windows 의 이름 붙은 파이프이고, MarkPlayer.exe(tools/launcher.cs)도 같은 이름을 계산해
파이썬을 띄우지 않고 바로 넘긴다. 이름을 만드는 방법을 바꾸면 그쪽도 함께 바꿔야 한다.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .settings import data_dir

MAX_MESSAGE = 256 * 1024
ERROR_ALREADY_EXISTS = 183

_mutex = None       # 프로그램이 끝날 때까지 쥐고 있는다


def channel_name(base: Path | str | None = None) -> str:
    text = os.path.abspath(str(base if base is not None else data_dir())).rstrip("\\/")
    return "MarkPlayer-" + hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def claim() -> bool:
    """이 데이터 폴더의 첫 번째 플레이어인지 확인한다. 먼저 뜬(또는 뜨고 있는) 것이 있으면 False."""
    global _mutex
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
    handle = kernel32.CreateMutexW(None, False, "Local\\" + channel_name())
    if not handle:
        return True
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return False
    _mutex = handle
    return True


def _exchange(pipe: str, payload: bytes, answer: list) -> None:
    try:
        with open(pipe, "r+b", buffering=0) as handle:
            handle.write(payload)
            answer.append(handle.read(2))
    except OSError as error:
        answer.append(error)


def send(files: list[str], wait: float = 0.0) -> bool:
    """떠 있는 플레이어에 파일을 넘긴다. 받았다는 답이 오면 True.

    wait 초 동안은 상대가 아직 준비되지 않았어도 다시 시도한다 (막 뜨고 있는 경우).
    """
    pipe = "\\\\.\\pipe\\" + channel_name()
    payload = (json.dumps({"open": [str(f) for f in files]}, ensure_ascii=False) + "\n").encode("utf-8")
    try:    # 받은 쪽이 자기 창을 맨 앞으로 가져올 수 있게 허락한다
        ctypes.windll.user32.AllowSetForegroundWindow(-1)
    except (AttributeError, OSError):
        pass
    deadline = time.monotonic() + wait
    while True:
        answer: list = []
        worker = threading.Thread(target=_exchange, args=(pipe, payload, answer), daemon=True)
        worker.start()
        worker.join(2.0)                # 상대가 멈춰 있으면 기다리지 않고 새 창을 띄운다
        if answer and answer[0] == b"ok":
            return True
        if worker.is_alive() or time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def parse_message(data: bytes) -> list[str] | None:
    """받은 한 줄을 파일 목록으로 바꾼다. 형식이 다르면 None."""
    try:
        message = json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None
    files = message.get("open") if isinstance(message, dict) else None
    if not isinstance(files, list) or len(files) > 200 or not all(isinstance(f, str) for f in files):
        return None
    return files


def make_server(parent=None):
    """파일을 넘겨받는 쪽. received(list) 신호로 파일 목록이 나온다. 열지 못하면 None."""
    from PySide6.QtCore import QObject, QTimer, Signal
    from PySide6.QtNetwork import QLocalServer

    class Server(QObject):
        received = Signal(list)

        def __init__(self, parent=None):
            super().__init__(parent)
            self._buffers: dict = {}
            self._server = QLocalServer(self)
            self._server.setSocketOptions(QLocalServer.UserAccessOption)      # 같은 사용자만 연결할 수 있다
            self._server.newConnection.connect(self._accept)
            self.listening = self._server.listen(channel_name())

        def _accept(self) -> None:
            while True:
                socket = self._server.nextPendingConnection()
                if socket is None:
                    return
                self._buffers[socket] = b""
                socket.readyRead.connect(lambda s=socket: self._read(s))
                socket.disconnected.connect(lambda s=socket: self._drop(s))
                timer = QTimer(socket)                              # 말없이 붙어만 있는 연결은 끊는다
                timer.setSingleShot(True)
                timer.timeout.connect(socket.abort)
                timer.start(3000)

        def _read(self, socket) -> None:
            if socket not in self._buffers:
                return
            data = self._buffers[socket] + bytes(socket.readAll())
            if b"\n" not in data:
                if len(data) > MAX_MESSAGE:
                    socket.abort()
                else:
                    self._buffers[socket] = data
                return
            del self._buffers[socket]
            files = parse_message(data.split(b"\n", 1)[0])
            if files is None:
                socket.abort()
                return
            socket.write(b"ok")
            socket.flush()
            socket.disconnectFromServer()
            self.received.emit(files)

        def _drop(self, socket) -> None:
            self._buffers.pop(socket, None)
            socket.deleteLater()

    server = Server(parent)
    return server if server.listening else None
