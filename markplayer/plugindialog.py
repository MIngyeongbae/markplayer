"""확장 기능을 켜고 끄는 창."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout

from .plugins import PluginInfo, PluginManager
from .theme import dark_title_bar


class PluginDialog(QDialog):
    def __init__(self, manager: PluginManager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._filling = False
        self.setWindowTitle("확장 기능")
        self.resize(520, 420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        notice = QLabel("확장 기능은 이 PC 에서 프로그램처럼 실행됩니다. 믿을 수 있는 곳에서 받은 것만 켜세요.")
        notice.setObjectName("dim")
        notice.setWordWrap(True)
        layout.addWidget(notice)

        self.list = QListWidget()
        self.list.itemChanged.connect(self._on_item_changed)
        self.list.currentItemChanged.connect(lambda *_: self._show_detail())
        layout.addWidget(self.list, 1)

        self.detail = QLabel()
        self.detail.setObjectName("dim")
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(64)
        self.detail.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.detail)

        buttons = QHBoxLayout()
        folder = QPushButton("확장 기능 폴더 열기")
        folder.setToolTip("이 폴더에 확장 기능의 폴더를 넣은 뒤 '다시 찾기'를 누르면 목록에 나옵니다.")
        folder.clicked.connect(lambda: os.startfile(str(self.manager.user_dir)))
        rescan = QPushButton("다시 찾기")
        rescan.clicked.connect(self._rescan)
        close = QPushButton("닫기")
        close.clicked.connect(self.accept)
        buttons.addWidget(folder)
        buttons.addWidget(rescan)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        # 목록을 누르는 도중에 목록을 다시 만들지 않도록, 바뀌었다는 알림은 한 박자 뒤에 반영한다.
        self._refill = QTimer(self, singleShot=True, interval=0, timeout=self._fill)
        self.manager.changed.connect(self._refill.start)
        self._fill()
        dark_title_bar(self)

    def _status(self, info: PluginInfo) -> str:
        if info.problem:
            return f"쓸 수 없음: {info.problem}"
        if info.error:
            return info.error
        return "켜짐" if info.active else "꺼짐"

    def _fill(self) -> None:
        self._filling = True
        chosen = self.list.currentRow()
        self.list.clear()
        for info in self.manager.plugins:
            title = info.name + (f"  {info.version}" if info.version else "") + ("  (기본)" if info.builtin else "")
            if info.problem or info.error:
                title += "  ⚠"
            item = QListWidgetItem(title)
            item.setData(Qt.UserRole, info.id)
            if info.problem:
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
            else:
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Checked if info.active else Qt.Unchecked)
            self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(min(max(chosen, 0), self.list.count() - 1))
        self._filling = False
        self._show_detail()

    def _show_detail(self) -> None:
        item = self.list.currentItem()
        info = self.manager.get(item.data(Qt.UserRole)) if item else None
        if info is None:
            self.detail.setText("확장 기능이 없습니다." if not self.list.count() else "")
            return
        lines = [info.description or "(설명 없음)"]
        if info.author:
            lines.append(f"만든 이: {info.author}")
        lines.append(f"상태: {self._status(info)}")
        if not info.builtin:
            lines.append(f"폴더: {info.folder}")
        self.detail.setText("\n".join(lines))

    def _on_item_changed(self, item: QListWidgetItem) -> None:
        if self._filling:
            return
        self.manager.set_enabled(item.data(Qt.UserRole), item.checkState() == Qt.Checked)

    def _rescan(self) -> None:
        """폴더를 다시 읽어 새로 넣거나 고친 확장 기능을 목록에 올린다. 켜져 있는 것은 그대로 둔다."""
        self.manager.rescan()
