from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets


# Margin size for edge resizing (smaller = easier do drag tiny windows)
_RESIZE_MARGIN = 8


class StatusWindow(QtWidgets.QWidget):
    """Transparent overlay window showing recording/playback status and preroll countdown."""
    
    window_closed = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        
        # Window flags for frameless, always-on-top, transparent background
        self.setWindowFlags(
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)  # Enable mouse tracking for cursor changes
        
        # Initial size and position (top-right corner)
        self.resize(300, 60)
        self.setMinimumSize(50, 20)
        
        # Restore saved geometry or position at top-right
        settings = QtCore.QSettings("MarkerAnalysisTool", "StatusWindow")
        saved_geometry = settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        else:
            self._position_top_right()
        
        # State
        self._state = "idle"  # idle, playing, recording, preroll
        self._progress = 0.0  # 0.0 to 1.0 for preroll
        self._transparency = 0.8  # Default transparency
        self._flash_white = False  # Flash mode for 3-second highlight
        
        # Resize state
        self._resize_edge = None
        self._resize_start_geometry = None
        self._resize_start_pos = None
        self._drag_pos = None
    
    def _get_resize_edge(self, pos: QtCore.QPoint) -> str | None:
        """Determine which edge the cursor is near."""
        rect = self.rect()
        margin = _RESIZE_MARGIN
        
        on_left = pos.x() <= margin
        on_right = pos.x() >= rect.width() - margin
        on_top = pos.y() <= margin
        on_bottom = pos.y() >= rect.height() - margin
        
        if on_bottom and on_right:
            return 'bottom-right'
        if on_bottom and on_left:
            return 'bottom-left'
        if on_top and on_right:
            return 'top-right'
        if on_top and on_left:
            return 'top-left'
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
    
    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        settings = QtCore.QSettings("MarkerAnalysisTool", "StatusWindow")
        settings.setValue("geometry", self.saveGeometry())
        self.window_closed.emit()
        super().closeEvent(event)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        # Save geometry on resize
        settings = QtCore.QSettings("MarkerAnalysisTool", "StatusWindow")
        settings.setValue("geometry", self.saveGeometry())

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            edge = self._get_resize_edge(event.position().toPoint())
            if edge:
                self._resize_edge = edge
                self._resize_start_geometry = self.geometry()
                self._resize_start_pos = event.globalPosition().toPoint()
                event.accept()
            else:
                self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                event.accept()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            if self._resize_edge and self._resize_start_geometry and self._resize_start_pos:
                # Handle resize
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                geom = QtCore.QRect(self._resize_start_geometry)
                min_w, min_h = 80, 30
                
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
            elif self._drag_pos is not None:
                self.move(event.globalPosition().toPoint() - self._drag_pos)
                event.accept()
        else:
            # Update cursor on hover
            edge = self._get_resize_edge(event.position().toPoint())
            self._update_cursor_for_edge(edge)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        # Save geometry after drag/resize
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._resize_edge = None
            self._resize_start_geometry = None
            self._resize_start_pos = None
            self._drag_pos = None
            settings = QtCore.QSettings("MarkerAnalysisTool", "StatusWindow")
            settings.setValue("geometry", self.saveGeometry())
        super().mouseReleaseEvent(event)
    
    def _position_top_right(self) -> None:
        """Position window at top-right corner of the screen."""
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen:
            geometry = screen.availableGeometry()
            self.move(geometry.right() - self.width() - 20, geometry.top() + 20)
    
    def set_state(self, state: str) -> None:
        """Set the transport state: 'idle', 'playing', 'recording', 'preroll'."""
        if self._state != state:
            self._state = state
            self.update()
            
            if state != "idle" and not self.isVisible():
                self.show()
    
    def set_progress(self, value: float) -> None:
        """Set progress for preroll (0.0 to 1.0)."""
        self._progress = max(0.0, min(1.0, value))
        if self._state == "preroll":
            self.update()

    def set_transparency(self, value: float) -> None:
        """Set window transparency (0.0 to 1.0)."""
        self._transparency = max(0.2, min(1.0, value))
        self.update()
    
    def set_flash_white(self, flash: bool) -> None:
        """Enable/disable white flash mode."""
        self._flash_white = flash
        self.update()  # Trigger repaint
    
    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        """Custom paint event for rounded corners and status colors."""
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        
        rect = self.rect()
        
        # Flash mode - white background
        if self._flash_white:
            path = QtGui.QPainterPath()
            path.addRoundedRect(QtCore.QRectF(rect), 10, 10)
            painter.fillPath(path, QtGui.QColor(255, 255, 255, 255))
            painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0), 2))
            painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            return
        
        # Apply transparency factor
        alpha = int(255 * self._transparency)
        
        # Determine colors based on state
        if self._state == "recording":
            # Pastel Red
            bg_color = QtGui.QColor(255, 105, 97, min(200, alpha))
            border_color = QtGui.QColor(255, 255, 255, alpha)
        elif self._state == "playing":
            # Pastel Green
            bg_color = QtGui.QColor(119, 221, 119, min(200, alpha))
            border_color = QtGui.QColor(255, 255, 255, alpha)
        elif self._state == "preroll":
            # Dark background for preroll
            bg_color = QtGui.QColor(0, 0, 0, min(150, alpha))
            border_color = QtGui.QColor(255, 255, 255, min(200, alpha))
        else:
            # Idle - transparent
            bg_color = QtGui.QColor(0, 0, 0, min(20, alpha // 10))
            border_color = QtGui.QColor(255, 255, 255, min(50, alpha // 5))
        
        # Draw background
        path = QtGui.QPainterPath()
        path.addRoundedRect(QtCore.QRectF(rect), 10, 10)
        
        painter.fillPath(path, bg_color)
        
        # Draw Preroll Progress Bar
        if self._state == "preroll":
            # Clip to rounded rect
            painter.setClipPath(path)
            
            # Draw white bar
            bar_width = rect.width() * self._progress
            bar_rect = QtCore.QRectF(0, 0, bar_width, rect.height())
            painter.fillRect(bar_rect, QtGui.QColor(255, 255, 255, 200))
            
            # Reset clipping
            painter.setClipping(False)
        
        # Draw border
        painter.setPen(QtGui.QPen(border_color, 1 if self._state == "idle" else 2))
        painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

