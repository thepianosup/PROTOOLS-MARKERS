from __future__ import annotations

import time
from collections import deque
from typing import Tuple, Any

from PySide6 import QtCore, QtGui, QtWidgets


# Margin size for edge resizing (smaller = easier do drag tiny windows)
_RESIZE_MARGIN = 8


class ResizableOverlayMixin:
    """Mixin class to add edge-based resizing to frameless windows."""
    
    def __init_resize__(self):
        """Initialize resize state. Call this in __init__ after super().__init__()."""
        self._resize_edge = None  # Current resize edge
        self._resize_start_geometry = None
        self._resize_start_pos = None
        self.setMouseTracking(True)
    
    def _get_resize_edge(self, pos: QtCore.QPoint) -> str | None:
        """Determine which edge the cursor is near."""
        rect = self.rect()
        margin = _RESIZE_MARGIN
        
        on_left = pos.x() <= margin
        on_right = pos.x() >= rect.width() - margin
        on_top = pos.y() <= margin
        on_bottom = pos.y() >= rect.height() - margin
        
        # Corners first
        if on_bottom and on_right:
            return 'bottom-right'
        if on_bottom and on_left:
            return 'bottom-left'
        if on_top and on_right:
            return 'top-right'
        if on_top and on_left:
            return 'top-left'
        
        # Edges
        if on_bottom:
            return 'bottom'
        if on_right:
            return 'right'
        if on_top:
            return 'top'
        if on_left:
            return 'left'
        
        return None
    
    def _update_cursor_for_edge(self, edge: str | None) -> None:
        """Update cursor based on edge."""
        if edge in ('bottom-right', 'top-left'):
            self.setCursor(QtCore.Qt.CursorShape.SizeFDiagCursor)
        elif edge in ('bottom-left', 'top-right'):
            self.setCursor(QtCore.Qt.CursorShape.SizeBDiagCursor)
        elif edge in ('top', 'bottom'):
            self.setCursor(QtCore.Qt.CursorShape.SizeVerCursor)
        elif edge in ('left', 'right'):
            self.setCursor(QtCore.Qt.CursorShape.SizeHorCursor)
        else:
            self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)


class MarkerCountOverlay(QtWidgets.QWidget, ResizableOverlayMixin):
    """Floating window that displays the current marker count and disappearance rate."""
    
    window_closed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        flags = QtCore.Qt.WindowType.Window | QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint
        super().__init__(parent, flags)
        self.__init_resize__()  # Initialize resizable mixin
        self.setWindowTitle("Licznik markerów")
        self._current_opacity = 0.5
        self._flash_white = False  # Flash mode for blinking highlight
        self._count_font_size = 24
        self._rate_font_size = 14
        self.setWindowOpacity(self._current_opacity)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        
        # Load saved geometry or use defaults
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerCountOverlay")
        saved_geometry = settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        else:
            self.resize(180, 120)
        
        self._show_rate = settings.value("show_rate", True, type=bool)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        # Marker count label (top)
        self._count_label = QtWidgets.QLabel("0")
        count_font = self._count_label.font()
        count_font.setPointSize(count_font.pointSize() + 4)
        count_font.setBold(True)
        self._count_label.setFont(count_font)
        self._count_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._count_label.setStyleSheet("color: white;")
        layout.addWidget(self._count_label)

        # Disappearance rate label (bottom)
        self._rate_label = QtWidgets.QLabel("0/h")
        rate_font = self._rate_label.font()
        rate_font.setPointSize(rate_font.pointSize() + 2)
        self._rate_label.setFont(rate_font)
        self._rate_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._rate_label.setStyleSheet("color: #FFA500;")  # Orange color
        layout.addWidget(self._rate_label)
        
        self._rate_label.setVisible(self._show_rate)

        layout.addStretch(1)

        self._drag_position: QtCore.QPoint | None = None
        
        # History: (timestamp, count) — rolling buffer, one entry per set_marker_count call.
        # maxlen=4000 comfortably holds hours of 500ms-interval samples.
        self._history: deque[Tuple[float, int]] = deque(maxlen=4000)
        self._count_color_normal = "white"
        self._rate_color_normal = "#FFA500"
        self._count_color_flash = "#111111"
        self._rate_color_flash = "#333333"

        # Timer to refresh the rate label every 30 seconds
        self._rate_refresh_timer = QtCore.QTimer(self)
        self._rate_refresh_timer.setInterval(30_000)
        self._rate_refresh_timer.timeout.connect(self._refresh_rate_label)
        self._rate_refresh_timer.start()

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        menu = QtWidgets.QMenu(self)
        toggle_rate_action = menu.addAction("Pokaż prędkość")
        toggle_rate_action.setCheckable(True)
        toggle_rate_action.setChecked(self._show_rate)
        toggle_rate_action.triggered.connect(self._toggle_rate)
        menu.exec(event.globalPos())

    def _toggle_rate(self, checked: bool) -> None:
        self._show_rate = checked
        self._rate_label.setVisible(checked)
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerCountOverlay")
        settings.setValue("show_rate", checked)
        self.adjustSize()

    def set_marker_count(self, count: int) -> None:
        """Update marker count. Rate label is refreshed separately every 30 s."""
        current_time = time.time()
        self._history.append((current_time, count))
        self._count_label.setText(str(count))

    def _refresh_rate_label(self) -> None:
        """Recalculate and display the disappearance rate. Called every 30 s.

        Skipped when the overlay window is hidden or the rate row is off.
        """
        if not self.isVisible() or not self._show_rate:
            return

        rate_per_hour = self._calculate_disappearance_rate()

        if rate_per_hour is None:
            self._rate_label.setText("--/h")
            color = self._rate_color_normal  # default orange while no data
        elif rate_per_hour > 500:
            self._rate_label.setText(">500/h")
            color = "#4488FF"  # blue
        else:
            self._rate_label.setText(f"{rate_per_hour:.0f}/h")
            if rate_per_hour <= 20:
                color = "#FF4444"   # red
            elif rate_per_hour <= 40:
                color = "#FFFF00"   # yellow
            elif rate_per_hour <= 60:
                color = "#44FF44"   # green
            else:
                color = "#4488FF"   # blue (61+)

        # Always update the "normal" color so paintEvent/_apply_label_styles stay in sync.
        self._rate_color_normal = color
        if not self._flash_white:
            self._apply_label_styles()

    def reset_history(self) -> None:
        self._history.clear()

    def _calculate_disappearance_rate(self) -> float | None:
        """Calculate markers disappearing per hour using a rolling 30-minute window.

        The window always ends NOW and starts 30 minutes ago, so at 12:03 it
        covers 11:33–12:03 (not a fixed 30-min block).

        Returns:
            Rate per hour (float), or None if there is not enough data yet.
        """
        if len(self._history) < 2:
            return None

        now = time.time()
        window_start = now - 1800.0  # exactly 30 minutes ago

        # Find the oldest sample inside the rolling window.
        # Walk from the left of the deque (oldest) until we find one >= window_start.
        recent: list[Tuple[float, int]] = [
            (t, c) for t, c in self._history if t >= window_start
        ]

        if len(recent) < 2:
            return None

        oldest_time, oldest_count = recent[0]
        _,           newest_count = recent[-1]

        # Use time from the OLDEST sample to NOW as the denominator.
        # This way the rate grows gradually: if the program just started and
        # 2 markers vanished in 5 s, the rate is measured over the full elapsed
        # observation time (e.g. 1 min), not just the 5 s between the two events.
        time_diff_hours = (now - oldest_time) / 3600.0
        if time_diff_hours < (30 / 3600.0):  # need at least 30 seconds of data
            return None

        markers_changed = newest_count - oldest_count  # negative = disappeared
        if markers_changed >= 0:
            return 0.0

        return abs(markers_changed) / time_diff_hours

    def set_transparency(self, value: float) -> None:
        clamped = max(0.2, min(1.0, value))
        self._current_opacity = clamped
        self.setWindowOpacity(clamped)
    
    def set_flash_white(self, flash: bool) -> None:
        """Enable/disable white flash mode."""
        self._flash_white = flash
        self.update()  # Trigger repaint

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            edge = self._get_resize_edge(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start_geometry = self.geometry()
                self._resize_start_pos = event.globalPosition().toPoint()
                event.accept()
            else:
                self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            if self._resize_edge and self._resize_start_geometry and self._resize_start_pos:
                # Handle resize
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                geom = QtCore.QRect(self._resize_start_geometry)
                min_w, min_h = 80, 40
                
                if 'right' in self._resize_edge:
                    geom.setWidth(max(min_w, self._resize_start_geometry.width() + delta.x()))
                if 'bottom' in self._resize_edge:
                    geom.setHeight(max(min_h, self._resize_start_geometry.height() + delta.y()))
                if 'left' in self._resize_edge:
                    new_left = self._resize_start_geometry.left() + delta.x()
                    new_width = self._resize_start_geometry.width() - delta.x()
                    if new_width >= min_w:
                        geom.setLeft(new_left)
                        geom.setWidth(new_width)
                if 'top' in self._resize_edge:
                    new_top = self._resize_start_geometry.top() + delta.y()
                    new_height = self._resize_start_geometry.height() - delta.y()
                    if new_height >= min_h:
                        geom.setTop(new_top)
                        geom.setHeight(new_height)
                
                self.setGeometry(geom)
                event.accept()
            elif self._drag_position is not None:
                self.move(event.globalPosition().toPoint() - self._drag_position)
                event.accept()
        else:
            # Update cursor on hover
            edge = self._get_resize_edge(event.position().toPoint())
            self._update_cursor_for_edge(edge)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._resize_edge = None
            self._resize_start_geometry = None
            self._resize_start_pos = None
            self._drag_position = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)
    
    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Save window geometry before closing."""
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerCountOverlay")
        settings.setValue("geometry", self.saveGeometry())
        self.window_closed.emit()
        super().closeEvent(event)
    
    def moveEvent(self, event: QtGui.QMoveEvent) -> None:
        """Save geometry when moved."""
        super().moveEvent(event)
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerCountOverlay")
        settings.setValue("geometry", self.saveGeometry())
    
    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        """Save geometry when resized and adjust fonts."""
        super().resizeEvent(event)
        self._adjust_font_size()
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerCountOverlay")
        settings.setValue("geometry", self.saveGeometry())
    
    def _adjust_font_size(self) -> None:
        """Adjust font size based on window size."""
        width = self.width()
        height = self.height()
        
        # Calculate font size - larger for count
        count_size = max(16, min(int(height / 3), int(width / 4)))
        rate_size = max(12, int(count_size * 0.6))
        
        self._count_font_size = count_size
        self._rate_font_size = rate_size
        self._apply_label_styles()

    def _apply_label_styles(self) -> None:
        """Apply current colors/font sizes to labels."""
        count_color = self._count_color_flash if self._flash_white else self._count_color_normal
        rate_color = self._rate_color_flash if self._flash_white else self._rate_color_normal
        self._count_label.setStyleSheet(
            f"color: {count_color}; font-size: {self._count_font_size}pt; font-weight: bold;"
        )
        self._rate_label.setStyleSheet(
            f"color: {rate_color}; font-size: {self._rate_font_size}pt;"
        )

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        
        # Draw rounded background
        rect = self.rect()
        
        if self._flash_white:
            # White background during flash
            painter.setBrush(QtGui.QColor(255, 255, 255, 255))
        else:
            # Normal dark background
            bg_alpha = 255 if self._current_opacity >= 1.0 else 230
            painter.setBrush(QtGui.QColor(30, 30, 30, bg_alpha))
        self._apply_label_styles()
        
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 10, 10)


class TopCategoriesWindow(QtWidgets.QWidget, ResizableOverlayMixin):
    """Floating window that displays the top 3 categories."""
    
    window_closed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        flags = QtCore.Qt.WindowType.Window | QtCore.Qt.WindowType.FramelessWindowHint | QtCore.Qt.WindowType.WindowStaysOnTopHint
        super().__init__(parent, flags)
        self.__init_resize__()  # Initialize resizable mixin
        self.setWindowTitle("Top Kategorie")
        self._current_opacity = 0.8
        self._flash_white = False  # Flash mode for 3-second highlight
        self.setWindowOpacity(self._current_opacity)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        
        # Load saved geometry or use defaults
        settings = QtCore.QSettings("MarkerAnalysisTool", "TopCategoriesWindow")
        saved_geometry = settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        else:
            self.resize(200, 100)
            
        self._horizontal_layout = settings.value("horizontal_layout", True, type=bool)

        self._layout = QtWidgets.QBoxLayout(
            QtWidgets.QBoxLayout.Direction.LeftToRight if self._horizontal_layout else QtWidgets.QBoxLayout.Direction.TopToBottom,
            self
        )
        self._layout.setContentsMargins(5, 5, 5, 5)
        self._layout.setSpacing(8)

        self._current_font_size = 14
        self._labels = []
        for _ in range(3):
            label = QtWidgets.QLabel()
            font = label.font()
            font.setPointSize(12)
            font.setBold(True)
            label.setFont(font)
            label.setStyleSheet("color: white;")
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self._layout.addWidget(label)
            self._labels.append(label)

        self._layout.addStretch(1)

        self._drag_position: QtCore.QPoint | None = None

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        menu = QtWidgets.QMenu(self)
        
        layout_action = menu.addAction("Układ poziomy")
        layout_action.setCheckable(True)
        layout_action.setChecked(self._horizontal_layout)
        layout_action.triggered.connect(self._toggle_layout)
        
        menu.exec(event.globalPos())

    def _toggle_layout(self, checked: bool) -> None:
        self._horizontal_layout = checked
        direction = QtWidgets.QBoxLayout.Direction.LeftToRight if checked else QtWidgets.QBoxLayout.Direction.TopToBottom
        self._layout.setDirection(direction)
        
        settings = QtCore.QSettings("MarkerAnalysisTool", "TopCategoriesWindow")
        settings.setValue("horizontal_layout", checked)
        self.adjustSize()
        self._adjust_font_size()

    def _adjust_font_size(self) -> None:
        """Adjust font size based on window size."""
        width = self.width()
        height = self.height()
        
        if self._horizontal_layout:
            # Horizontal: constrained by height mostly - make font bigger
            font_size = max(14, min(int(height * 0.5), int(width / 25)))
        else:
            # Vertical: constrained by height (3 items) - make font bigger
            font_size = max(14, min(int(height / 6), int(width / 10)))
        self._current_font_size = font_size
        self._apply_label_styles()

    def _apply_label_styles(self) -> None:
        color = "#111111" if self._flash_white else "white"
        for label in self._labels:
            label.setStyleSheet(f"color: {color}; font-size: {self._current_font_size}pt; font-weight: bold;")
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        
        rect = self.rect()
        
        if self._flash_white:
            # White background during flash
            painter.setBrush(QtGui.QColor(255, 255, 255, 255))
        else:
            # Normal dark background
            bg_alpha = 255 if self._current_opacity >= 1.0 else 200
            painter.setBrush(QtGui.QColor(40, 40, 40, bg_alpha))
        self._apply_label_styles()
        
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 10, 10)

    def set_flash_white(self, flash: bool) -> None:
        """Enable/disable white flash mode."""
        if self._flash_white == flash:
            return
        self._flash_white = flash
        self._apply_label_styles()
        self.update()  # Trigger repaint

    def update_categories(self, categories: list[Tuple[str, int, float]]) -> None:
        """Update the displayed categories.
        
        Args:
            categories: List of (name, count, percentage) tuples.
        """
        for i, label in enumerate(self._labels):
            if i < len(categories):
                name, count, pct = categories[i]
                # Only show name and count, no numbering — uppercase
                label.setText(f"{name.upper()}: {count}")
                label.show()
            else:
                label.hide()
        # Adjust font size after updating
        self._adjust_font_size()

    def set_transparency(self, value: float) -> None:
        clamped = max(0.2, min(1.0, value))
        self._current_opacity = clamped
        self.setWindowOpacity(clamped)
        self.update()  # Refresh paintEvent to update background alpha

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            edge = self._get_resize_edge(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start_geometry = self.geometry()
                self._resize_start_pos = event.globalPosition().toPoint()
                event.accept()
            else:
                self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            if self._resize_edge and self._resize_start_geometry and self._resize_start_pos:
                # Handle resize
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                geom = QtCore.QRect(self._resize_start_geometry)
                min_w, min_h = 100, 40
                
                if 'right' in self._resize_edge:
                    geom.setWidth(max(min_w, self._resize_start_geometry.width() + delta.x()))
                if 'bottom' in self._resize_edge:
                    geom.setHeight(max(min_h, self._resize_start_geometry.height() + delta.y()))
                if 'left' in self._resize_edge:
                    new_left = self._resize_start_geometry.left() + delta.x()
                    new_width = self._resize_start_geometry.width() - delta.x()
                    if new_width >= min_w:
                        geom.setLeft(new_left)
                        geom.setWidth(new_width)
                if 'top' in self._resize_edge:
                    new_top = self._resize_start_geometry.top() + delta.y()
                    new_height = self._resize_start_geometry.height() - delta.y()
                    if new_height >= min_h:
                        geom.setTop(new_top)
                        geom.setHeight(new_height)
                
                self.setGeometry(geom)
                event.accept()
            elif self._drag_position is not None:
                self.move(event.globalPosition().toPoint() - self._drag_position)
                event.accept()
        else:
            # Update cursor on hover
            edge = self._get_resize_edge(event.position().toPoint())
            self._update_cursor_for_edge(edge)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._resize_edge = None
            self._resize_start_geometry = None
            self._resize_start_pos = None
            self._drag_position = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)
    
    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        settings = QtCore.QSettings("MarkerAnalysisTool", "TopCategoriesWindow")
        settings.setValue("geometry", self.saveGeometry())
        self.window_closed.emit()
        super().closeEvent(event)
    
    def moveEvent(self, event: QtGui.QMoveEvent) -> None:
        super().moveEvent(event)
        settings = QtCore.QSettings("MarkerAnalysisTool", "TopCategoriesWindow")
        settings.setValue("geometry", self.saveGeometry())
    
    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._adjust_font_size()
        settings = QtCore.QSettings("MarkerAnalysisTool", "TopCategoriesWindow")
        settings.setValue("geometry", self.saveGeometry())


class PlannerInfoOverlay(QtWidgets.QWidget, ResizableOverlayMixin):
    """Floating overlay that displays the current planner step list with marker counts."""
    
    window_closed = QtCore.Signal()

    _MAX_VISIBLE_STEPS = 8

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        flags = (
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        super().__init__(parent, flags)
        self.__init_resize__()
        self.setWindowTitle("Planer Info")
        self._current_opacity = 0.85
        self._flash_white = False
        self.setWindowOpacity(self._current_opacity)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)

        settings = QtCore.QSettings("MarkerAnalysisTool", "PlannerInfoOverlay")
        saved_geometry = settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        else:
            self.resize(220, 160)

        self._horizontal_layout: bool = bool(settings.value("horizontal_layout", False, type=bool))

        self._box = QtWidgets.QBoxLayout(
            QtWidgets.QBoxLayout.Direction.LeftToRight if self._horizontal_layout
            else QtWidgets.QBoxLayout.Direction.TopToBottom,
            self,
        )
        self._box.setContentsMargins(6, 6, 6, 6)
        self._box.setSpacing(2)

        # Step labels (up to _MAX_VISIBLE_STEPS)
        self._current_font_size = 9
        self._step_labels: list[QtWidgets.QLabel] = []
        for _ in range(self._MAX_VISIBLE_STEPS):
            lbl = QtWidgets.QLabel()
            lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
            lbl.setStyleSheet(f"color: #ccc; font-size: {self._current_font_size}pt;")
            lbl.hide()
            self._box.addWidget(lbl)
            self._step_labels.append(lbl)

        # Arrow labels between steps
        self._arrow_labels: list[QtWidgets.QLabel] = []
        for _ in range(self._MAX_VISIBLE_STEPS - 1):
            arrow = QtWidgets.QLabel("→")
            arrow.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            arrow.setStyleSheet(f"color: #888; font-size: {self._current_font_size}pt;")
            arrow.hide()
            self._arrow_labels.append(arrow)

        # We'll rebuild widget order in update_plan
        self._box.addStretch(1)

        self._drag_position: QtCore.QPoint | None = None
        self._current_step_index: int = -1

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update_plan(
        self,
        steps: list[dict[str, Any]],
        current_step_index: int = -1,
        marker_counts: dict[str, int] | None = None,
    ) -> None:
        """Refresh the overlay with current plan data.

        Args:
            steps: List of plan step dicts (key ``keywords``: list of keyword strings).
            current_step_index: Index of the currently active step (highlighted).
            marker_counts: Mapping *category → remaining marker count*.
        """
        self._current_step_index = current_step_index
        marker_counts = marker_counts or {}

        # Remove all widgets from layout first
        while self._box.count():
            item = self._box.takeAt(0)
            w = item.widget()
            if w:
                w.setParent(None)

        visible_count = 0
        for i, lbl in enumerate(self._step_labels):
            if i < len(steps):
                step = steps[i]
                keywords = step.get("keywords", [])

                # Build label text: keyword(count) + keyword(count) ...
                # Steps can carry override_counts for search mode
                step_counts = step.get("override_counts", None)
                parts = []
                for kw in keywords:
                    if step_counts and kw in step_counts:
                        cnt = step_counts[kw]
                    else:
                        cnt = marker_counts.get(kw.lower(), marker_counts.get(kw, 0))
                    parts.append(f"{kw}({cnt})")
                # In vertical layout, wrap after each '+' for readability
                if self._horizontal_layout:
                    text = "+".join(parts)
                else:
                    text = "+\n".join(parts)

                prefix = "▶ " if i == current_step_index else ""
                lbl.setText(f"{prefix}{text}")
                lbl.setWordWrap(not self._horizontal_layout)

                # A step with 0 remaining markers is always shown as done (strikethrough),
                # regardless of whether it's before or after the current step.
                total_remaining = sum(
                    (step_counts.get(kw, 0) if step_counts else 0)
                    or marker_counts.get(kw.lower(), marker_counts.get(kw, 0))
                    for kw in keywords
                )
                step_exhausted = (total_remaining == 0 and len(keywords) > 0)

                if i == current_step_index and not step_exhausted:
                    lbl.setStyleSheet(
                        f"color: #FFD700; font-size: {self._current_font_size}pt; font-weight: bold;"
                    )
                elif i < current_step_index or step_exhausted:
                    lbl.setStyleSheet(
                        f"color: #666; font-size: {self._current_font_size}pt; text-decoration: line-through;"
                    )
                else:
                    lbl.setStyleSheet(
                        f"color: #ccc; font-size: {self._current_font_size}pt;"
                    )
                lbl.show()

                # Add arrow before step (if not first)
                if visible_count > 0 and (visible_count - 1) < len(self._arrow_labels):
                    arrow = self._arrow_labels[visible_count - 1]
                    arrow_char = "→" if self._horizontal_layout else "↓"
                    arrow.setText(arrow_char)
                    arrow.setStyleSheet(f"color: #888; font-size: {self._current_font_size}pt;")
                    arrow.show()
                    self._box.addWidget(arrow)

                self._box.addWidget(lbl)
                visible_count += 1
            else:
                lbl.hide()

        # Hide unused arrows
        for j in range(visible_count - 1, len(self._arrow_labels)):
            if j >= 0:
                self._arrow_labels[j].hide()

        self._box.addStretch(1)

    def set_transparency(self, value: float) -> None:
        clamped = max(0.2, min(1.0, value))
        self._current_opacity = clamped
        self.setWindowOpacity(clamped)
        self.update()

    def set_flash_white(self, flash: bool) -> None:
        if self._flash_white == flash:
            return
        self._flash_white = flash
        self.update()

    # ------------------------------------------------------------------
    # Context menu — horizontal/vertical toggle
    # ------------------------------------------------------------------

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        menu = QtWidgets.QMenu(self)
        layout_action = menu.addAction("Układ poziomy")
        layout_action.setCheckable(True)
        layout_action.setChecked(self._horizontal_layout)
        layout_action.triggered.connect(self._toggle_layout)
        menu.exec(event.globalPos())

    def _toggle_layout(self, checked: bool) -> None:
        self._horizontal_layout = checked
        direction = (
            QtWidgets.QBoxLayout.Direction.LeftToRight if checked
            else QtWidgets.QBoxLayout.Direction.TopToBottom
        )
        self._box.setDirection(direction)
        # Update arrow characters to match new direction
        arrow_char = "→" if checked else "↓"
        for arrow in self._arrow_labels:
            if arrow.isVisible():
                arrow.setText(arrow_char)
        settings = QtCore.QSettings("MarkerAnalysisTool", "PlannerInfoOverlay")
        settings.setValue("horizontal_layout", checked)
        self.adjustSize()
        self._adjust_font_size()

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        if self._flash_white:
            painter.setBrush(QtGui.QColor(255, 255, 255, 255))
        else:
            bg_alpha = 255 if self._current_opacity >= 1.0 else 220
            painter.setBrush(QtGui.QColor(35, 35, 35, bg_alpha))
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.drawRoundedRect(rect, 10, 10)

    def _adjust_font_size(self) -> None:
        width = self.width()
        height = self.height()
        visible = sum(1 for l in self._step_labels if l.isVisible()) or 1
        if self._horizontal_layout:
            font_size = max(10, min(int(height * 0.35), int(width / (visible * 6 + 2)), 16))
        else:
            font_size = max(12, min(int(height / (visible * 2 + 1) * 0.7), int(width / 8), 18))
        self._current_font_size = font_size
        # Re-apply styles at new size — preserve strikethrough for exhausted steps
        for i, lbl in enumerate(self._step_labels):
            if lbl.isVisible():
                already_done = "line-through" in lbl.styleSheet()
                step_done = i < self._current_step_index or already_done
                if i == self._current_step_index and not already_done:
                    lbl.setStyleSheet(
                        f"color: #FFD700; font-size: {font_size}pt; font-weight: bold;"
                    )
                elif step_done:
                    lbl.setStyleSheet(
                        f"color: #666; font-size: {font_size}pt; text-decoration: line-through;"
                    )
                else:
                    lbl.setStyleSheet(
                        f"color: #ccc; font-size: {font_size}pt;"
                    )
        for arrow in self._arrow_labels:
            if arrow.isVisible():
                arrow.setStyleSheet(f"color: #888; font-size: {font_size}pt;")

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            edge = self._get_resize_edge(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start_geometry = self.geometry()
                self._resize_start_pos = event.globalPosition().toPoint()
            else:
                self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            if self._resize_edge and self._resize_start_geometry and self._resize_start_pos:
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                geom = QtCore.QRect(self._resize_start_geometry)
                min_w, min_h = 140, 80
                if "right" in self._resize_edge:
                    geom.setWidth(max(min_w, self._resize_start_geometry.width() + delta.x()))
                if "bottom" in self._resize_edge:
                    geom.setHeight(max(min_h, self._resize_start_geometry.height() + delta.y()))
                if "left" in self._resize_edge:
                    nw = self._resize_start_geometry.width() - delta.x()
                    if nw >= min_w:
                        geom.setLeft(self._resize_start_geometry.left() + delta.x())
                        geom.setWidth(nw)
                if "top" in self._resize_edge:
                    nh = self._resize_start_geometry.height() - delta.y()
                    if nh >= min_h:
                        geom.setTop(self._resize_start_geometry.top() + delta.y())
                        geom.setHeight(nh)
                self.setGeometry(geom)
                event.accept()
            elif self._drag_position is not None:
                self.move(event.globalPosition().toPoint() - self._drag_position)
                event.accept()
        else:
            edge = self._get_resize_edge(event.position().toPoint())
            self._update_cursor_for_edge(edge)
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._resize_edge = None
            self._resize_start_geometry = None
            self._resize_start_pos = None
            self._drag_position = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        settings = QtCore.QSettings("MarkerAnalysisTool", "PlannerInfoOverlay")
        settings.setValue("geometry", self.saveGeometry())
        self.window_closed.emit()
        super().closeEvent(event)

    def moveEvent(self, event: QtGui.QMoveEvent) -> None:
        super().moveEvent(event)
        settings = QtCore.QSettings("MarkerAnalysisTool", "PlannerInfoOverlay")
        settings.setValue("geometry", self.saveGeometry())

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        self._adjust_font_size()
        settings = QtCore.QSettings("MarkerAnalysisTool", "PlannerInfoOverlay")
        settings.setValue("geometry", self.saveGeometry())
