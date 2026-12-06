"""AI 패널. 표시한 부분의 그림, 질문 입력, 답을 보여준다."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices, QGuiApplication, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel, QMenu, QPlainTextEdit, QPushButton, QTextBrowser, QToolButton, QVBoxLayout,
    QWidget,
)

from ...capture import Capture
from .llm import DEFAULT_QUESTION, DEFAULT_QUESTION_FULL, PROVIDERS, LoginCheck, Provider, build_first_prompt

QUICK_QUESTIONS = [
    ("이게 뭐야?", "표시한 부분이 무엇인지 알려줘."),
    ("글자 읽기·번역", "여기 보이는 글자를 그대로 읽어 주고, 한국어가 아니면 한국어로 번역해줘."),
    ("여기 어디야?", "여기가 어디인지 알려줘. 실제 장소라면 위치도 알려줘."),
]
EFFORTS = [("low", "빠르게"), ("medium", "보통"), ("high", "깊게")]
INSTALL_HELP = (
    "AI 를 쓰려면 **Claude Code** 나 **Codex** 가 설치돼 있어야 합니다.\n\n"
    "- Claude 구독: 터미널에서 `claude` 를 설치하고 `claude auth login`\n"
    "- ChatGPT 구독: 터미널에서 `codex` 를 설치하고 `codex login`\n\n"
    "설치한 뒤 플레이어를 다시 실행하세요. 로그인은 각 프로그램에서 직접 하고, 사용량은 그 구독에서 나갑니다."
)


class PromptEdit(QPlainTextEdit):
    submitted = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not event.modifiers() & Qt.ShiftModifier:
            self.submitted.emit()
            return
        super().keyPressEvent(event)

    def event(self, event) -> bool:
        # 글을 쓰는 동안에는 플레이어 단축키(Space, 방향키 등)가 먹지 않게 한다. Esc 는 그대로 둔다.
        if event.type() == QEvent.ShortcutOverride:
            plain = not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
            if plain and event.key() != Qt.Key_Escape:
                event.accept()
                return True
        return super().event(event)


class AiPanel(QWidget):
    def __init__(self, settings, workdir, parent=None):
        super().__init__(parent)
        self.settings = settings        # 이 확장 기능의 설정 (plugin_api.PluginSettings)
        self.workdir = workdir          # CLI 를 실행할 폴더. 캡처한 그림이 이 아래에 있다
        self.capture: Capture | None = None
        self.capture_source: Callable[[], Capture | None] | None = None  # 표시 없이 물을 때 전체 화면을 받아 오는 함수
        self.providers: dict[str, Provider] = {key: cls(self) for key, cls in PROVIDERS.items() if cls.find()}
        self._login: dict[str, tuple[bool, str]] = {}
        self._checks: list[LoginCheck] = []
        self._turns: list[list[str]] = []     # [역할, 글]
        self._notice = ""
        self._render_timer = QTimer(self, interval=80, singleShot=True, timeout=self._render)

        self._build()
        for provider in self.providers.values():
            provider.status.connect(self._on_status)
            provider.text.connect(self._on_text)
            provider.finished.connect(self._on_finished)
            provider.notice.connect(self._on_notice)
        self.refresh_login()
        self._update_state()
        self._render()

    # ---- 화면 구성 -----------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        top = QHBoxLayout()
        self.provider_box = QComboBox()
        self.provider_box.setFocusPolicy(Qt.NoFocus)
        for key, provider in self.providers.items():
            self.provider_box.addItem(provider.label, key)
        index = self.provider_box.findData(self.settings["provider"])
        self.provider_box.setCurrentIndex(max(0, index))
        self.provider_box.currentIndexChanged.connect(self._on_provider_changed)
        self.provider_box.setEnabled(bool(self.providers))
        top.addWidget(self.provider_box, 1)
        self.option_button = QToolButton()
        self.option_button.setText("설정")
        self.option_button.setPopupMode(QToolButton.InstantPopup)
        self.option_button.setFocusPolicy(Qt.NoFocus)
        self.option_menu = QMenu(self)
        self.option_menu.aboutToShow.connect(self._fill_options)
        self.option_button.setMenu(self.option_menu)
        top.addWidget(self.option_button)
        self.new_button = QToolButton()
        self.new_button.setText("새 대화")
        self.new_button.setToolTip("대화를 비웁니다. 다음 질문은 지금 화면으로 새로 시작합니다.")
        self.new_button.setFocusPolicy(Qt.NoFocus)
        self.new_button.clicked.connect(lambda: self.start_new(None))
        top.addWidget(self.new_button)
        layout.addLayout(top)

        login_row = QHBoxLayout()
        self.login_label = QLabel()
        self.login_label.setObjectName("dim")
        self.login_label.setWordWrap(True)
        login_row.addWidget(self.login_label, 1)
        self.login_button = QPushButton("로그인")
        self.login_button.setFocusPolicy(Qt.NoFocus)
        self.login_button.clicked.connect(self._open_login)
        self.login_button.hide()
        login_row.addWidget(self.login_button)
        layout.addLayout(login_row)

        self.thumb = QLabel("영상을 멈추고 화면을 드래그하면\n그 부분이 여기에 표시됩니다.")
        self.thumb.setObjectName("thumb")
        self.thumb.setAlignment(Qt.AlignCenter)
        self.thumb.setMinimumHeight(90)
        self.thumb.setMaximumHeight(170)
        layout.addWidget(self.thumb)

        quick = QHBoxLayout()
        quick.setSpacing(6)
        self.quick_buttons = []
        for label, question in QUICK_QUESTIONS:
            button = QPushButton(label)
            button.setFocusPolicy(Qt.NoFocus)
            button.clicked.connect(lambda _checked=False, q=question: self.ask(q))
            quick.addWidget(button)
            self.quick_buttons.append(button)
        layout.addLayout(quick)

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setFocusPolicy(Qt.ClickFocus)
        layout.addWidget(self.view, 1)

        self.status_label = QLabel()
        self.status_label.setObjectName("dim")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        bottom = QHBoxLayout()
        self.input = PromptEdit()
        self.input.setPlaceholderText("질문을 쓰고 Enter (비워 두면 '이게 뭐야?')")
        self.input.setFixedHeight(58)
        self.input.submitted.connect(self.ask)
        bottom.addWidget(self.input, 1)
        self.send_button = QPushButton("묻기")
        self.send_button.setFixedHeight(58)
        self.send_button.setFocusPolicy(Qt.NoFocus)
        self.send_button.clicked.connect(self._send_or_stop)
        bottom.addWidget(self.send_button)
        layout.addLayout(bottom)

        extra = QHBoxLayout()
        self.copy_button = QPushButton("그림 복사")
        self.copy_button.setToolTip("표시한 부분을 클립보드에 복사합니다. 다른 프로그램에 Ctrl+V 로 붙여넣을 수 있습니다.")
        self.copy_button.clicked.connect(self.copy_image)
        self.lens_button = QPushButton("Google Lens 로 찾기")
        self.lens_button.setToolTip("그림을 복사하고 브라우저에서 Google Lens 를 엽니다. 열린 화면에 Ctrl+V 로 붙여넣으세요.\n"
                                    "얼굴처럼 AI 가 답하지 않는 것은 이쪽이 낫습니다.")
        self.lens_button.clicked.connect(self.open_lens)
        for button in (self.copy_button, self.lens_button):
            button.setFocusPolicy(Qt.NoFocus)
            extra.addWidget(button)
        extra.addStretch(1)
        layout.addLayout(extra)

    def _fill_options(self) -> None:
        menu = self.option_menu
        menu.clear()
        provider = self.current_provider()
        if provider is not None:
            models = menu.addMenu("모델")
            group = QActionGroup(models)
            current = self.settings["model"].get(provider.key, "")
            entries = list(provider.models)
            if current and current not in [value for value, _ in entries]:
                entries.append((current, current))
            for value, label in entries:
                action = models.addAction(label)
                action.setCheckable(True)
                action.setChecked(value == current)
                action.triggered.connect(lambda _c=False, v=value, k=provider.key: self._set_model(k, v))
                group.addAction(action)
        efforts = menu.addMenu("답의 깊이")
        group = QActionGroup(efforts)
        for value, label in EFFORTS:
            action = efforts.addAction(label)
            action.setCheckable(True)
            action.setChecked(value == self.settings["effort"])
            action.triggered.connect(lambda _c=False, v=value: self._set_effort(v))
            group.addAction(action)
        auto = QAction("표시하면 바로 묻기", menu)
        auto.setCheckable(True)
        auto.setChecked(bool(self.settings["auto_ask"]))
        auto.triggered.connect(lambda checked: self.settings.__setitem__("auto_ask", bool(checked)))
        menu.addAction(auto)
        menu.addSeparator()
        menu.addAction("로그인 상태 다시 확인", self.refresh_login)

    def _set_model(self, key: str, value: str) -> None:
        self.settings["model"][key] = value
        self._reset_conversation()      # 모델은 대화를 시작할 때 정해진다

    def _set_effort(self, value: str) -> None:
        self.settings["effort"] = value
        self._reset_conversation()

    # ---- 상태 ----------------------------------------------------------------

    def current_provider(self) -> Provider | None:
        return self.providers.get(self.provider_box.currentData())

    def is_busy(self) -> bool:
        provider = self.current_provider()
        return bool(provider and provider.is_busy())

    def refresh_login(self) -> None:
        self._checks = [LoginCheck(type(provider), self) for provider in self.providers.values()]
        for check in self._checks:
            check.done.connect(self._on_login_checked)

    def _on_login_checked(self, key: str, logged_in: bool, description: str) -> None:
        self._login[key] = (logged_in, description)
        self._update_state()

    def _open_login(self) -> None:
        provider = self.current_provider()
        if provider is not None:
            provider.open_login()
            self.status_label.setText("열린 터미널 창에서 로그인한 뒤, 설정 → '로그인 상태 다시 확인'을 누르세요.")

    def _on_provider_changed(self, _index: int) -> None:
        self.settings["provider"] = self.provider_box.currentData() or "claude"
        for provider in self.providers.values():
            provider.reset()
        self._turns.clear()
        self._notice = ""
        self._render()
        self._update_state()

    def _update_state(self) -> None:
        provider = self.current_provider()
        busy = self.is_busy()
        self.send_button.setText("중지" if busy else "묻기")
        self.send_button.setEnabled(provider is not None)
        self.input.setEnabled(provider is not None)
        for button in self.quick_buttons:
            button.setEnabled(provider is not None and not busy)
        self.copy_button.setEnabled(self.capture is not None)
        self.lens_button.setEnabled(self.capture is not None)
        if provider is None:
            self.login_label.setText("claude, codex 를 찾지 못했습니다.")
            self.login_button.hide()
            return
        logged_in, description = self._login.get(provider.key, (True, "로그인 확인 중…"))
        text = f"{provider.plan} 사용 · {description}"
        if self._notice:
            text += f"\n{self._notice}"
        self.login_label.setText(text)
        self.login_button.setVisible(not logged_in)

    # ---- 대화 ----------------------------------------------------------------

    def start_new(self, capture: Capture | None) -> None:
        """새 표시가 생겼을 때. 이전 대화를 끝내고 이 그림으로 다시 시작한다."""
        self._reset_conversation()
        self.capture = capture
        self._turns.clear()
        self._render()
        self._show_thumbnail()
        self.status_label.clear()
        self._update_state()
        if capture is not None and capture.crop and self.settings["auto_ask"] and self.current_provider():
            self.ask(DEFAULT_QUESTION)
        elif capture is not None:
            self.input.setFocus()

    def _reset_conversation(self) -> None:
        for provider in self.providers.values():
            if provider.is_busy():
                provider.stop()
            provider.reset()

    def _show_thumbnail(self) -> None:
        if self.capture is None:
            self.thumb.setPixmap(QPixmap())
            self.thumb.setText("영상을 멈추고 화면을 드래그하면\n그 부분이 여기에 표시됩니다.")
            return
        pixmap = QPixmap(str(self.capture.thumbnail))
        width = max(120, self.thumb.width() - 8)
        self.thumb.setPixmap(pixmap.scaled(width, 160, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.capture is not None:
            self._show_thumbnail()

    def _send_or_stop(self) -> None:
        provider = self.current_provider()
        if provider is not None and provider.is_busy():
            provider.stop()
        else:
            self.ask()

    def ask(self, question: str | None = None) -> None:
        provider = self.current_provider()
        if provider is None or provider.is_busy():
            return
        typed = question if isinstance(question, str) else self.input.toPlainText()
        typed = typed.strip()
        first = not provider.has_conversation()
        if first:
            if self.capture is None and self.capture_source is not None:
                self.capture = self.capture_source()
                self._show_thumbnail()
            if not typed:
                typed = DEFAULT_QUESTION if self.capture and self.capture.crop else DEFAULT_QUESTION_FULL
            prompt = build_first_prompt(self.capture, typed)
            images = self.capture.images if self.capture else []
        else:
            if not typed:
                return
            prompt, images = typed, []
        self.input.clear()
        self._turns.append(["user", typed])
        self._turns.append(["assistant", ""])
        self._render()
        model = self.settings["model"].get(provider.key, "")
        provider.ask(prompt, images, model, self.settings["effort"], self.workdir)
        self._update_state()

    def _on_status(self, text: str) -> None:
        if self.sender() is self.current_provider():
            self.status_label.setText(text)

    def _on_notice(self, text: str) -> None:
        if self.sender() is self.current_provider():
            self._notice = text
            self._update_state()

    def _on_text(self, text: str) -> None:
        if self.sender() is self.current_provider() and self._turns:
            self._turns[-1][1] = text
            if not self._render_timer.isActive():
                self._render_timer.start()

    def _on_finished(self, text: str, state: str) -> None:
        if self.sender() is not self.current_provider():
            return
        if self._turns and self._turns[-1][0] == "assistant":
            if state == "ok":
                self._turns[-1][1] = text or "(답이 비어 있습니다)"
            elif state == "stopped":
                self._turns[-1][1] = (self._turns[-1][1] + "\n\n" if self._turns[-1][1] else "") + "*(중지했습니다)*"
            else:
                self._turns[-1][1] = self._describe_error(text)
        self.status_label.clear()
        self._render()
        self._update_state()

    def _describe_error(self, text: str) -> str:
        provider = self.current_provider()
        message = f"**답을 받지 못했습니다.**\n\n{text.strip() or '원인을 알 수 없습니다.'}"
        lowered = text.lower()
        if provider and any(word in lowered for word in ("login", "log in", "logged", "auth", "credential", "401")):
            message += f"\n\n로그인이 필요해 보입니다. 위의 **로그인** 버튼을 누르거나 터미널에서 `{provider.login_command}` 를 실행하세요."
            self._login[provider.key] = (False, "로그인 필요")
        elif provider and any(word in lowered for word in ("limit", "quota", "429")):
            message += f"\n\n{provider.plan} 사용 한도에 걸린 것으로 보입니다. 시간이 지난 뒤 다시 시도하세요."
        return message

    def _render(self) -> None:
        if not self.providers and not self._turns:
            self.view.setMarkdown(INSTALL_HELP)
            return
        parts = []
        for role, text in self._turns:
            if role == "user":
                parts.append("> " + text.replace("\n", "\n> "))
            else:
                parts.append(text or "…")
        self.view.setMarkdown("\n\n".join(parts))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def transcript(self) -> list[tuple[str, str]]:
        return [(role, text) for role, text in self._turns]

    # ---- 다른 프로그램으로 넘기기 ----------------------------------------------

    def copy_image(self) -> bool:
        if self.capture is None:
            return False
        QGuiApplication.clipboard().setImage(QImage(str(self.capture.thumbnail)))
        self.status_label.setText("그림을 복사했습니다. 다른 프로그램에 Ctrl+V 로 붙여넣으세요.")
        return True

    def open_lens(self) -> None:
        if self.copy_image():
            QDesktopServices.openUrl(QUrl("https://lens.google.com/"))
            self.status_label.setText("그림을 복사했습니다. 열린 브라우저 화면에 Ctrl+V 로 붙여넣으세요.")

    def shutdown(self) -> None:
        for provider in self.providers.values():
            provider.reset()
