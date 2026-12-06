"""AI 연결. API 키가 아니라, 사용자가 직접 로그인해 둔 CLI(claude, codex)를 실행한다.

VS Code 확장이 Claude Code 를 쓰는 것과 같은 방식이다. 플레이어는 CLI 를 뒤에서 실행해
질문과 그림을 넘기고 답을 받아 적을 뿐이고, 로그인 정보는 건드리지 않는다. 그래서 사용량은
사용자의 구독(Claude, ChatGPT)에서 나간다. 구독 대신 API 과금으로 빠지지 않도록, CLI 를
실행할 때 API 키 환경변수는 빼고 넘긴다.
"""
from __future__ import annotations

import base64
import json
import shutil
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, QTimer, Signal

from ...capture import Capture, format_time

# 명령줄 인자로 넘기므로 따옴표나 &|<>^% 같은 문자는 쓰지 않는다 (claude 가 .cmd 로 설치된 경우 대비).
SYSTEM_PROMPT = (
    "You are an assistant built into a video player. The user paused a video and asks about what is on screen, "
    "usually a region they marked by dragging. Answer in the language of the question, Korean by default. "
    "Start with the answer in one or two sentences, then give supporting details only as needed. "
    "Use web search when it helps to identify or verify something, and list the sources you used as links. "
    "Say clearly when something is a guess. To work out who a person is, rely on context such as the file name, "
    "subtitles, on-screen text and search results about the cast, not on the face alone. "
    "Never create or modify files."
)
SYSTEM_PROMPT_KO = (
    "당신은 동영상 플레이어에 붙은 도우미입니다. 질문과 같은 언어(기본은 한국어)로 답하세요. "
    "먼저 한두 문장으로 답하고, 필요한 만큼만 근거를 덧붙이세요. 확인이 필요하면 웹 검색을 하고 "
    "참고한 출처를 링크로 적으세요. 추정이면 추정이라고 밝히세요. 사람이 누구인지는 얼굴만으로 "
    "단정하지 말고 파일 이름, 자막, 화면의 글자, 출연진 검색 결과 같은 맥락으로 판단하세요. "
    "파일을 만들거나 고치지 말고, 명령도 실행하지 마세요."
)
DEFAULT_QUESTION = "표시한 부분이 무엇인지 알려줘."
DEFAULT_QUESTION_FULL = "지금 화면에 무엇이 나오는지 알려줘."
IDLE_MINUTES = 15


def build_first_prompt(capture: Capture | None, question: str) -> str:
    """대화의 첫 질문. 그림이 무엇인지와 영상 정보를 함께 적는다."""
    if capture is None:
        return question
    lines = ["동영상을 보다가 멈추고 묻는 질문입니다."]
    if capture.crop:
        lines.append("첫 번째 그림은 사용자가 드래그해서 표시한 부분이고, 두 번째 그림은 그 순간의 전체 화면입니다 "
                     "(노란 사각형이 표시한 자리).")
    else:
        lines.append("그림은 멈춘 순간의 전체 화면입니다.")
    if capture.title:
        lines.append(f"- 파일 이름: {capture.title}")
    if capture.duration:
        lines.append(f"- 재생 위치: {format_time(capture.position, True)} / {format_time(capture.duration, True)}")
    if capture.subtitle:
        lines.append("- 그 순간의 자막: " + " / ".join(capture.subtitle.splitlines()))
    lines += ["", f"질문: {question}"]
    return "\n".join(lines)


class Provider(QObject):
    key = ""
    label = ""
    exe = ""
    plan = ""                     # 사용량이 나가는 구독 이름
    login_command = ""
    models: list[tuple[str, str]] = [("", "기본값")]
    strip_env: tuple[str, ...] = ()

    status = Signal(str)          # 진행 상황 한 줄
    text = Signal(str)            # 지금까지 받은 답
    finished = Signal(str, str)   # (답 또는 오류 글, "ok" | "error" | "stopped")
    notice = Signal(str)          # 사용량 안내 등

    def __init__(self, parent=None):
        super().__init__(parent)
        self._proc: QProcess | None = None
        self._buffer = b""
        self._stderr = b""
        self._blocks: list[str] = []
        self._busy = False

    @classmethod
    def find(cls) -> str | None:
        return shutil.which(cls.exe)

    @classmethod
    def environment(cls) -> QProcessEnvironment:
        env = QProcessEnvironment.systemEnvironment()
        for name in cls.strip_env:
            env.remove(name)
        return env

    @classmethod
    def open_login(cls) -> None:
        """새 터미널 창에서 로그인 명령을 실행한다. 로그인은 사용자가 직접 한다."""
        subprocess.Popen(["cmd", "/k", cls.login_command], creationflags=subprocess.CREATE_NEW_CONSOLE)

    def is_busy(self) -> bool:
        return self._busy

    def has_conversation(self) -> bool:
        raise NotImplementedError

    def ask(self, prompt: str, images: list[Path], model: str, effort: str, workdir: Path) -> None:
        raise NotImplementedError

    def reset(self) -> None:
        """대화를 끝낸다. 다음 질문은 새 대화가 된다."""
        raise NotImplementedError

    def stop(self) -> None:
        """답을 받는 중이면 멈춘다."""
        if self._busy:
            self._busy = False
            self.reset()
            self.finished.emit("", "stopped")

    # ---- 공통 처리 ----

    def _start(self, args: list[str], workdir: Path) -> QProcess:
        proc = QProcess(self)
        proc.setProgram(self.find() or self.exe)
        proc.setArguments(args)
        proc.setWorkingDirectory(str(workdir))
        proc.setProcessEnvironment(self.environment())
        proc.readyReadStandardOutput.connect(lambda p=proc: self._read(p))
        proc.readyReadStandardError.connect(lambda p=proc: self._read_err(p))
        proc.finished.connect(lambda code, _status, p=proc: self._exited(p, code))
        proc.errorOccurred.connect(lambda error, p=proc: self._failed(p, error))
        self._buffer = b""
        self._stderr = b""
        proc.start()
        return proc

    def _read(self, proc: QProcess) -> None:
        if proc is not self._proc:
            return
        self._buffer += bytes(proc.readAllStandardOutput())
        while (cut := self._buffer.find(b"\n")) >= 0:
            line, self._buffer = self._buffer[:cut].strip(), self._buffer[cut + 1:]
            if not line:
                continue
            try:
                event = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(event, dict):
                self._handle(event)

    def _read_err(self, proc: QProcess) -> None:
        if proc is self._proc:
            self._stderr = (self._stderr + bytes(proc.readAllStandardError()))[-4000:]

    def _failed(self, proc: QProcess, error) -> None:
        if proc is self._proc and error == QProcess.FailedToStart:
            self._proc = None
            self._finish(f"{self.exe} 를 실행하지 못했습니다. 설치돼 있는지 확인하세요.", "error")

    def _exited(self, proc: QProcess, code: int) -> None:
        if proc is not self._proc:
            return
        self._proc = None
        if self._busy:
            detail = self._stderr.decode("utf-8", "replace").strip()
            self._finish(detail[-600:] or f"{self.exe} 가 답 없이 끝났습니다 (코드 {code}).", "error")

    def _finish(self, text: str, state: str) -> None:
        if not self._busy:
            return
        self._busy = False
        self.finished.emit(text, state)

    def _current_text(self) -> str:
        return "\n\n".join(block.strip() for block in self._blocks if block.strip())

    def _handle(self, event: dict) -> None:
        raise NotImplementedError

    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.state() != QProcess.NotRunning:
            proc.kill()
            proc.waitForFinished(1500)


class ClaudeProvider(Provider):
    """Claude Code CLI. 대화 하나 동안 프로세스를 띄워 두고 질문을 한 줄씩 보낸다."""

    key = "claude"
    label = "Claude"
    exe = "claude"
    plan = "Claude 구독"
    login_command = "claude auth login"
    models = [("", "기본값"), ("fable", "Fable"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku")]
    strip_env = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
                 "CLAUDE_CODE_SSE_PORT")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._idle = QTimer(self, interval=IDLE_MINUTES * 60_000, singleShot=True, timeout=self.reset)

    def has_conversation(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.NotRunning

    def reset(self) -> None:
        self._idle.stop()
        self._kill()

    def ask(self, prompt, images, model, effort, workdir) -> None:
        if self._busy:
            return
        if not self.has_conversation():
            args = [
                "-p",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--safe-mode",                 # 사용자 설정의 플러그인, 훅, MCP 서버를 싣지 않는다
                "--strict-mcp-config",
                "--disable-slash-commands",
                "--tools", "WebSearch,WebFetch",
                "--allowedTools", "WebSearch,WebFetch",
                "--permission-mode", "dontAsk",
                "--no-session-persistence",
                "--effort", effort or "low",
                "--system-prompt", SYSTEM_PROMPT,
            ]
            if model:
                args += ["--model", model]
            self._proc = self._start(args, workdir)
            self.status.emit("Claude 를 시작하는 중…")
        content = []
        for image in images:
            media = "image/png" if image.suffix.lower() == ".png" else "image/jpeg"
            data = base64.b64encode(image.read_bytes()).decode("ascii")
            content.append({"type": "image", "source": {"type": "base64", "media_type": media, "data": data}})
        content.append({"type": "text", "text": prompt})
        message = {"type": "user", "message": {"role": "user", "content": content}}
        self._blocks = []
        self._busy = True
        self._idle.stop()
        self._proc.write(json.dumps(message, ensure_ascii=False).encode("utf-8") + b"\n")

    def _handle(self, event: dict) -> None:
        kind = event.get("type")
        if kind == "stream_event":
            inner = event.get("event") or {}
            inner_kind = inner.get("type")
            if inner_kind == "content_block_start":
                block = inner.get("content_block") or {}
                if block.get("type") == "text":
                    self._blocks.append("")
                    self.status.emit("답을 쓰는 중…")
                elif block.get("type") in ("tool_use", "server_tool_use"):
                    self.status.emit("웹 페이지를 읽는 중…" if block.get("name") == "WebFetch" else "웹 검색 중…")
                elif block.get("type") == "thinking":
                    self.status.emit("생각하는 중…")
            elif inner_kind == "content_block_delta":
                delta = inner.get("delta") or {}
                if delta.get("type") == "text_delta" and self._blocks:
                    self._blocks[-1] += delta.get("text", "")
                    self.text.emit(self._current_text())
        elif kind == "assistant":
            for block in (event.get("message") or {}).get("content") or []:
                if block.get("type") in ("tool_use", "server_tool_use"):
                    params = block.get("input") or {}
                    if params.get("query"):
                        self.status.emit(f"웹 검색 중: {params['query']}")
                    elif params.get("url"):
                        self.status.emit(f"웹 페이지를 읽는 중: {urlparse(params['url']).netloc}")
        elif kind == "system" and event.get("subtype") == "init":
            if event.get("apiKeySource") not in (None, "none"):
                self.notice.emit("주의: 구독이 아니라 API 키로 연결됐습니다.")
        elif kind == "rate_limit_event":
            info = event.get("rate_limit_info") or {}
            if isinstance(info.get("utilization"), (int, float)):
                window = {"seven_day": "7일", "five_hour": "5시간"}.get(info.get("rateLimitType"), "")
                self.notice.emit(f"구독 사용량: {window} 한도의 {round(info['utilization'] * 100)}%")
        elif kind == "result":
            answer = self._current_text() or str(event.get("result") or "")
            self._idle.start()
            self._finish(answer, "error" if event.get("is_error") else "ok")


class CodexProvider(Provider):
    """Codex CLI (ChatGPT 로그인). 질문마다 한 번 실행하고, 이어 묻기는 resume 으로 한다."""

    key = "codex"
    label = "ChatGPT (Codex)"
    exe = "codex"
    plan = "ChatGPT 구독"
    login_command = "codex login"
    strip_env = ("OPENAI_API_KEY",)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread_id = ""

    def has_conversation(self) -> bool:
        return bool(self._thread_id)

    def reset(self) -> None:
        self._thread_id = ""
        self._kill()

    def ask(self, prompt, images, model, effort, workdir) -> None:
        if self._busy:
            return
        # 묻고 답하기만 하도록 명령 실행 도구를 끄고, 사용자 설정의 플러그인과 MCP 서버도 싣지 않는다.
        common = ["--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
                  "--disable", "shell_tool", "--disable", "unified_exec",
                  "--disable", "apps", "--disable", "plugins",
                  "-c", 'web_search="live"',
                  "-c", f'model_reasoning_effort="{effort or "low"}"',
                  "-c", 'sandbox_mode="read-only"']
        if model:
            common += ["-m", model]
        if self._thread_id:
            args = ["exec", "resume", self._thread_id, *common]
        else:
            args = ["exec", *common]
            prompt = f"{SYSTEM_PROMPT_KO}\n\n{prompt}"
        for image in images:
            args += ["-i", str(image)]
        args.append("-")                     # 질문은 표준 입력으로 넘긴다
        self._blocks = []
        self._busy = True
        self._proc = self._start(args, workdir)
        self.status.emit("ChatGPT 에 묻는 중…")
        self._proc.write(prompt.encode("utf-8"))
        self._proc.closeWriteChannel()

    def _handle(self, event: dict) -> None:
        kind = event.get("type")
        item = event.get("item") or {}
        if kind == "thread.started":
            self._thread_id = event.get("thread_id", "")
        elif kind == "item.started" and item.get("type") == "web_search":
            self.status.emit("웹 검색 중…")
        elif kind == "item.completed":
            if item.get("type") == "web_search" and item.get("query"):
                self.status.emit(f"웹 검색 중: {item['query']}")
            elif item.get("type") == "reasoning":
                self.status.emit("생각하는 중…")
            elif item.get("type") == "agent_message" and item.get("text"):
                self._blocks.append(item["text"])
                self.text.emit(self._current_text())
                self.status.emit("답을 쓰는 중…")
        elif kind == "turn.completed":
            self._finish(self._current_text(), "ok")
        elif kind in ("turn.failed", "error"):
            error = event.get("error")
            message = (error.get("message") if isinstance(error, dict) else None) or event.get("message")
            self._finish(str(message or "ChatGPT 가 답하지 못했습니다."), "error")


PROVIDERS: dict[str, type[Provider]] = {ClaudeProvider.key: ClaudeProvider, CodexProvider.key: CodexProvider}


class LoginCheck(QObject):
    """CLI 가 로그인돼 있는지, 구독으로 로그인했는지 알아본다."""

    done = Signal(str, bool, str)   # (제공자 key, 로그인 여부, 한 줄 설명)

    def __init__(self, provider: type[Provider], parent=None):
        super().__init__(parent)
        self._provider = provider
        self._proc = QProcess(self)
        self._proc.setProcessEnvironment(provider.environment())
        self._proc.finished.connect(self._finished)
        self._proc.errorOccurred.connect(lambda _e: self.done.emit(provider.key, False, "확인하지 못함"))
        args = ["auth", "status"] if provider.key == "claude" else ["login", "status"]
        self._proc.start(provider.find() or provider.exe, args)

    def _finished(self, _code: int, _status) -> None:
        out = bytes(self._proc.readAllStandardOutput()).decode("utf-8", "replace")
        err = bytes(self._proc.readAllStandardError()).decode("utf-8", "replace")
        self.done.emit(self._provider.key, *self._describe(out, err))

    def _describe(self, out: str, err: str) -> tuple[bool, str]:
        if self._provider.key == "claude":
            try:
                info = json.loads(out)
            except ValueError:
                return False, "로그인 안 됨"
            if not info.get("loggedIn"):
                return False, "로그인 안 됨"
            if info.get("authMethod") == "claude.ai":
                plan = str(info.get("subscriptionType") or "").capitalize()
                return True, f"{plan} 구독으로 로그인됨".strip()
            return True, "API 키로 로그인됨 (구독 아님, 사용한 만큼 과금)"
        text = (out + err).lower()
        if "chatgpt" in text:
            return True, "ChatGPT 구독으로 로그인됨"
        if "api key" in text and "not logged" not in text:
            return True, "API 키로 로그인됨 (구독 아님, 사용한 만큼 과금)"
        return False, "로그인 안 됨"
