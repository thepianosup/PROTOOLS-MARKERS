"""
Cue message overlay for displaying messages to the imitator.

Shows large text in the top-right corner of a selected monitor,
fading out after a brief display time.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui, QtWidgets

if TYPE_CHECKING:
    pass

_LOGGER = logging.getLogger(__name__)


class CueMessageOverlay(QtWidgets.QWidget):
    """
    Full-screen transparent overlay that displays a cue message
    in the top-right corner with fade-out animation.
    """
    
    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        
        # Window setup - frameless, always on top, transparent
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        
        # Message label
        self._label = QtWidgets.QLabel(self)
        self._label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignTop)
        self._label.setStyleSheet("""
            QLabel {
                color: #00FF00;
                background-color: rgba(0, 0, 0, 180);
                font-size: 72pt;
                font-weight: bold;
                padding: 20px 40px;
                border-radius: 15px;
            }
        """)
        
        # Layout
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(self._label, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignTop)
        layout.addStretch()
        
        # Opacity effect for fade animation
        self._opacity_effect = QtWidgets.QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._opacity_effect)
        self._opacity_effect.setOpacity(1.0)
        
        # Fade animation
        self._fade_animation = QtCore.QPropertyAnimation(self._opacity_effect, b"opacity")
        self._fade_animation.setDuration(500)  # 500ms fade
        self._fade_animation.setStartValue(1.0)
        self._fade_animation.setEndValue(0.0)
        self._fade_animation.setEasingCurve(QtCore.QEasingCurve.Type.OutQuad)
        self._fade_animation.finished.connect(self.hide)
        
        # Timer for display duration
        self._display_timer = QtCore.QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.timeout.connect(self._start_fade)
        
        self.hide()
    
    def show_message(
        self,
        message: str,
        screen_index: int = 0,
        display_time_ms: int = 1000,
        color: str = "#00FF00"
    ) -> None:
        """
        Display a cue message on the specified screen.
        
        Args:
            message: The text to display
            screen_index: Index of the screen to display on (0 = primary)
            display_time_ms: How long to show the message before fading (ms)
            color: Text color in hex format
        """
        # Stop any running animation/timer
        self._fade_animation.stop()
        self._display_timer.stop()
        
        # Set message and color
        self._label.setText(message)
        self._label.setStyleSheet(f"""
            QLabel {{
                color: {color};
                background-color: rgba(0, 0, 0, 180);
                font-size: 72pt;
                font-weight: bold;
                padding: 20px 40px;
                border-radius: 15px;
            }}
        """)
        
        # Get the target screen
        screens = QtWidgets.QApplication.screens()
        if screen_index < 0 or screen_index >= len(screens):
            screen_index = 0
        
        screen = screens[screen_index]
        screen_geometry = screen.geometry()
        
        # Position in top-right corner of the screen
        self.setGeometry(screen_geometry)
        
        # Reset opacity and show
        self._opacity_effect.setOpacity(1.0)
        self.show()
        self.raise_()
        
        _LOGGER.info(f"Showing cue message '{message}' on screen {screen_index} for {display_time_ms}ms")
        
        # Start display timer
        self._display_timer.start(display_time_ms)
    
    def _start_fade(self) -> None:
        """Start the fade-out animation."""
        self._fade_animation.start()


def get_available_screens() -> list[tuple[int, str]]:
    """
    Get list of available screens with their names.
    
    Returns:
        List of (index, name) tuples for each screen
    """
    screens = QtWidgets.QApplication.screens()
    result = []
    for i, screen in enumerate(screens):
        name = screen.name() or f"Monitor {i + 1}"
        geometry = screen.geometry()
        desc = f"{name} ({geometry.width()}x{geometry.height()})"
        result.append((i, desc))
    return result
