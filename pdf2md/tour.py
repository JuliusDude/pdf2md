"""A native walkthrough that highlights controls in the main window."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


@dataclass(frozen=True)
class TourStep:
    target: QWidget
    title: str
    description: str


class Walkthrough(QDialog):
    def __init__(self, host: QWidget, content: QWidget, steps: list[TourStep]):
        super().__init__(host, Qt.Dialog | Qt.FramelessWindowHint)
        self.setWindowTitle("PDF to Markdown walkthrough")
        self.setWindowModality(Qt.WindowModal)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.content = content
        self.steps = steps
        self.index = 0
        self.spotlight = QRect()

        self.card = QFrame(self)
        self.card.setObjectName("walkthroughCard")
        self.card.setStyleSheet(
            "QFrame#walkthroughCard { background: palette(window); "
            "border: 1px solid palette(mid); border-radius: 10px; }"
        )
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        self.title = QLabel()
        font = self.title.font()
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        self.title.setFont(font)
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.PlainText)
        self.description = QLabel()
        self.description.setTextFormat(Qt.PlainText)
        self.description.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.description)

        self.progress = QLabel()
        self.back = QPushButton("Back")
        self.forward = QPushButton("Next")
        self.skip = QPushButton("Skip tour")
        self.back.clicked.connect(lambda: self.show_step(self.index - 1))
        self.forward.clicked.connect(self.advance)
        self.skip.clicked.connect(self.reject)
        actions = QHBoxLayout()
        for button in (self.skip, self.back, self.forward):
            actions.addWidget(button)
        footer = QHBoxLayout()
        footer.addWidget(self.progress)
        footer.addStretch()
        footer.addLayout(actions)
        layout.addLayout(footer)

        for widget in (host, content, *(step.target for step in steps)):
            widget.installEventFilter(self)
        self.show_step(0)

    def show_step(self, index: int) -> None:
        self.index = index
        step = self.steps[index]
        self.title.setText(step.title)
        self.description.setText(step.description)
        self.description.setAccessibleName(step.description)
        self.progress.setText(f"{index + 1} of {len(self.steps)}")
        self.back.setEnabled(index > 0)
        self.forward.setText("Done" if index + 1 == len(self.steps) else "Next")
        self.forward.setDefault(True)
        self.forward.setFocus()
        self.position_card()

    def advance(self) -> None:
        if self.index + 1 == len(self.steps):
            self.accept()
        else:
            self.show_step(self.index + 1)

    def position_card(self) -> None:
        origin = self.content.mapToGlobal(QPoint())
        self.setGeometry(QRect(origin, self.content.size()))
        bounds = self.rect().adjusted(10, 10, -10, -10)
        if bounds.isEmpty():
            return
        target = self.steps[self.index].target
        local = target.mapToGlobal(QPoint()) - origin
        self.spotlight = QRect(local, target.size()).adjusted(-4, -4, 4, 4).intersected(self.rect())
        self.card.setFixedWidth(min(360, bounds.width()))
        self.card.adjustSize()
        width, height = self.card.width(), self.card.height()
        gap = 12
        candidates = (
            QPoint(self.spotlight.right() + gap, self.spotlight.top()),
            QPoint(self.spotlight.left() - width - gap, self.spotlight.top()),
            QPoint(self.spotlight.left(), self.spotlight.bottom() + gap),
            QPoint(self.spotlight.left(), self.spotlight.top() - height - gap),
        )
        placements = []
        for point in candidates:
            x = max(bounds.left(), min(point.x(), bounds.right() - width + 1))
            y = max(bounds.top(), min(point.y(), bounds.bottom() - height + 1))
            placements.append(QRect(x, y, width, height))

        def overlap(rect: QRect) -> int:
            area = rect.intersected(self.spotlight)
            return area.width() * area.height() if not area.isEmpty() else 0

        self.card.move(min(placements, key=overlap).topLeft())
        self.update()

    def eventFilter(self, watched, event) -> bool:
        if self.isVisible() and event.type() in (QEvent.Resize, QEvent.Move, QEvent.LayoutRequest):
            self.position_card()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.position_card()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        backdrop = QPainterPath()
        backdrop.addRect(QRectF(self.rect()))
        opening = QRectF(self.spotlight)
        if not opening.isEmpty():
            backdrop.addRoundedRect(opening, 6, 6)
        painter.fillPath(backdrop, QColor(15, 23, 42, 165))
        if not opening.isEmpty():
            painter.setPen(QPen(self.palette().highlight().color(), 2))
            painter.drawRoundedRect(opening, 6, 6)
