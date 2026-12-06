"""AI 로 묻기: 멈춘 화면을 드래그해 표시하면 옆 패널에서 그 부분을 AI 에게 물어본다."""
from __future__ import annotations

from ...plugin_api import Plugin as BasePlugin
from .panel import AiPanel

DEFAULTS = {
    "provider": "claude",                   # claude | codex
    "model": {"claude": "", "codex": ""},   # 빈 값이면 CLI 기본 모델
    "effort": "low",                        # low | medium | high
    "auto_ask": False,                      # 표시하자마자 바로 묻기
    "panel_width": 400,
}


class Plugin(BasePlugin):
    def activate(self, api) -> None:
        self.api = api
        api.settings.set_defaults(DEFAULTS)
        self.panel = AiPanel(api.settings, api.app_data_dir)
        self.panel.capture_source = lambda: api.capture(use_mark=False)
        self.side = api.add_panel("AI", self.panel, area="right", width=int(api.settings["panel_width"]))
        self.action = api.add_action("AI 패널", self.side.toggle, shortcut="A", menu="AI", checkable=True)
        api.add_action("지금 화면 전체로 묻기", self.ask_full_frame, shortcut="Ctrl+Return", menu="AI")
        self.button = api.add_control_button(
            "AI", "AI 패널 (A)\n영상을 멈추고 화면을 드래그하면 그 부분을 물어볼 수 있습니다", self.side.toggle, checkable=True)
        self.side.on_visibility(self._on_visibility)
        api.on("mark-made", self._on_mark_made)

    def deactivate(self) -> None:
        self.api.settings["panel_width"] = self.side.width
        self.panel.shutdown()

    def _on_visibility(self, visible: bool) -> None:
        self.action.setChecked(visible)
        self.button.setChecked(visible)

    def _on_mark_made(self, _rect) -> None:
        capture = self.api.capture()
        if capture is not None:
            self.side.show()
            self.panel.start_new(capture)

    def ask_full_frame(self) -> None:
        if not self.api.has_video:
            return
        self.api.pause()
        self.api.clear_mark()
        self.side.show()
        self.panel.start_new(self.api.capture(use_mark=False))
