"""Planner Window – visual drag-and-drop marker category sequencer.

Blocks represent marker categories.  The user builds a *plan* (sequence) by
arranging blocks in rows:

* Blocks **stacked vertically** (one row after another) mean the categories
  are played **sequentially** – first all markers of row 1, then row 2, etc.
* Blocks **placed side-by-side** in the same row mean those categories are
  searched **together** (combined / OR search).

Example:
    Row 0:  [długopis]  [papier]      ← search both together first
    Row 1:  [okulary]                  ← then search okulary after the above
"""

from __future__ import annotations

import copy
import json
import logging
from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

_LOGGER = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Persistence helpers
# ---------------------------------------------------------------------------

_CONFIG_DIR = Path.home() / ".marker_analysis_tool"
_PLANS_FILE = _CONFIG_DIR / "planner_plans.json"


def _load_plans() -> dict[str, list[list[str]]]:
    """Load saved plans from disk."""
    if not _PLANS_FILE.exists():
        return {}
    try:
        with open(_PLANS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception as exc:
        _LOGGER.warning("Cannot load planner plans: %s", exc)
    return {}


def _save_plans(plans: dict[str, list[list[str]]]) -> None:
    _CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        with open(_PLANS_FILE, "w", encoding="utf-8") as fh:
            json.dump(plans, fh, indent=2, ensure_ascii=False)
    except Exception as exc:
        _LOGGER.warning("Cannot save planner plans: %s", exc)


# ---------------------------------------------------------------------------
# Block widget – a single draggable category chip
# ---------------------------------------------------------------------------

class CategoryBlock(QtWidgets.QFrame):
    """A single draggable block representing a marker category keyword."""

    # Emitted when the user clicks the small × button.
    remove_requested = QtCore.Signal(object)  # self

    # Colours for consecutive blocks for visual clarity
    PALETTE = [
        "#2979FF", "#00C853", "#FF6D00", "#D500F9",
        "#FF1744", "#00B8D4", "#FFD600", "#64DD17",
        "#AA00FF", "#FF3D00", "#1DE9B6", "#F50057",
    ]
    _color_index = 0

    def __init__(self, keyword: str, color: str | None = None, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.keyword = keyword
        self.color = color or self._next_color()
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        self.setAcceptDrops(False)
        self.setToolTip(f"Kategoria: {keyword}\nPrzeciągnij, aby zmienić kolejność")

        self.setFixedHeight(34)
        self.setMinimumWidth(60)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 4, 2)
        layout.setSpacing(4)

        self._label = QtWidgets.QLabel(keyword.upper())
        self._label.setStyleSheet("color: white; font-weight: bold; font-size: 11pt; background: transparent;")
        layout.addWidget(self._label, stretch=1)

        remove_btn = QtWidgets.QPushButton("×")
        remove_btn.setFixedSize(20, 20)
        remove_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        remove_btn.setStyleSheet(
            "QPushButton { background: transparent; color: rgba(255,255,255,0.6); font-size: 14px; border: none; }"
            "QPushButton:hover { color: white; }"
        )
        remove_btn.clicked.connect(lambda: self.remove_requested.emit(self))
        layout.addWidget(remove_btn)

        self._apply_style()

    def _apply_style(self) -> None:
        self.setStyleSheet(
            f"CategoryBlock {{ background-color: {self.color}; border-radius: 6px; border: 1px solid rgba(255,255,255,0.2); }}"
        )

    @classmethod
    def _next_color(cls) -> str:
        c = cls.PALETTE[cls._color_index % len(cls.PALETTE)]
        cls._color_index += 1
        return c

    # -- Drag support --

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.buttons() & QtCore.Qt.MouseButton.LeftButton:
            drag = QtGui.QDrag(self)
            mime = QtCore.QMimeData()
            mime.setText(self.keyword)
            mime.setData("application/x-planner-block", self.keyword.encode("utf-8"))
            drag.setMimeData(mime)

            # Create a translucent pixmap of the block
            pixmap = self.grab()
            painter = QtGui.QPainter(pixmap)
            painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.fillRect(pixmap.rect(), QtGui.QColor(0, 0, 0, 180))
            painter.end()
            drag.setPixmap(pixmap)
            drag.setHotSpot(event.pos())

            drag.exec(QtCore.Qt.DropAction.MoveAction)
        else:
            super().mouseMoveEvent(event)


# ---------------------------------------------------------------------------
# Row widget – a horizontal group of blocks (searched together)
# ---------------------------------------------------------------------------

class PlannerRow(QtWidgets.QFrame):
    """One horizontal row in the plan.  All blocks in this row are searched
    together (combined / OR).  Accepts drops to append or reorder blocks."""

    # Emitted when row becomes empty (so parent can remove it).
    became_empty = QtCore.Signal(object)  # self
    # Emitted on any structural change (add/remove/reorder).
    changed = QtCore.Signal()

    def __init__(self, row_index: int = 0, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.row_index = row_index
        self.setAcceptDrops(True)
        self.setMinimumHeight(38)
        self.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._apply_style(False)

        self._layout = QtWidgets.QHBoxLayout(self)
        self._layout.setContentsMargins(6, 3, 6, 3)
        self._layout.setSpacing(6)

        # Row label
        self._row_label = QtWidgets.QLabel(f"{row_index + 1}.")
        self._row_label.setFixedWidth(22)
        self._row_label.setStyleSheet("color: #888; font-weight: bold; font-size: 11pt; background: transparent;")
        self._row_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._layout.addWidget(self._row_label)

        # Plus icon to show merge hint
        self._hint_label = QtWidgets.QLabel("  ← przeciągnij bloczki tutaj")
        self._hint_label.setStyleSheet("color: #555; font-size: 9pt; font-style: italic; background: transparent;")
        self._layout.addWidget(self._hint_label)

        self._layout.addStretch(1)

        self._blocks: list[CategoryBlock] = []

    def set_row_index(self, idx: int) -> None:
        self.row_index = idx
        self._row_label.setText(f"{idx + 1}.")

    def _apply_style(self, highlight: bool) -> None:
        if highlight:
            self.setStyleSheet(
                "PlannerRow { background-color: rgba(41, 121, 255, 0.15); border: 1px dashed #2979FF; border-radius: 6px; }"
            )
        else:
            self.setStyleSheet(
                "PlannerRow { background-color: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.06); border-radius: 6px; }"
            )

    @property
    def keywords(self) -> list[str]:
        return [b.keyword for b in self._blocks]

    def add_block(self, keyword: str, color: str | None = None) -> CategoryBlock:
        block = CategoryBlock(keyword, color)
        block.remove_requested.connect(self._on_block_remove)
        self._blocks.append(block)
        # Insert before the stretch
        self._layout.insertWidget(self._layout.count() - 1, block)
        self._hint_label.hide()
        self.changed.emit()
        return block

    def remove_block(self, block: CategoryBlock) -> None:
        if block in self._blocks:
            self._blocks.remove(block)
            self._layout.removeWidget(block)
            block.deleteLater()
            self.changed.emit()
            if not self._blocks:
                self._hint_label.show()
                self.became_empty.emit(self)

    def _on_block_remove(self, block: CategoryBlock) -> None:
        self.remove_block(block)

    def contains_keyword(self, keyword: str) -> bool:
        return any(b.keyword == keyword for b in self._blocks)

    # -- Drop support --

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasFormat("application/x-planner-block"):
            event.acceptProposedAction()
            self._apply_style(True)

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self._apply_style(False)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self._apply_style(False)
        raw = event.mimeData().data("application/x-planner-block")
        keyword: str = raw.toStdString() if not raw.isEmpty() else ""
        if not keyword:
            return

        # Capture source info before modifying anything
        source = event.source()
        source_row: PlannerRow | None = None
        source_block: CategoryBlock | None = None
        if isinstance(source, CategoryBlock):
            parent_row = source.parent()
            if isinstance(parent_row, PlannerRow) and parent_row is not self:
                source_row = parent_row
                source_block = source

        # Don't add duplicate in same row
        if not self.contains_keyword(keyword):
            self.add_block(keyword)
            # Defer removal so source row cleanup doesn't interfere
            if source_row is not None and source_block is not None:
                QtCore.QTimer.singleShot(0, lambda r=source_row, b=source_block: r.remove_block(b))
        event.acceptProposedAction()


# ---------------------------------------------------------------------------
# Drop zone between rows (for creating new rows via drag)
# ---------------------------------------------------------------------------

class RowDropZone(QtWidgets.QFrame):
    """Thin drop area between rows.  Dropping a block here creates a new row."""

    block_dropped = QtCore.Signal(str, int)  # keyword, insert_position

    def __init__(self, insert_position: int, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.insert_position = insert_position
        self.setAcceptDrops(True)
        self.setFixedHeight(6)
        self.setStyleSheet("background: transparent;")

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if event.mimeData().hasFormat("application/x-planner-block"):
            event.acceptProposedAction()
            self.setStyleSheet("background: rgba(41, 121, 255, 0.3); border-radius: 4px;")

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        self.setStyleSheet("background: transparent;")

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self.setStyleSheet("background: transparent;")
        raw = event.mimeData().data("application/x-planner-block")
        keyword: str = raw.toStdString() if not raw.isEmpty() else ""
        if keyword:
            # Capture source info BEFORE emitting (drop zone may be rebuilt)
            source = event.source()
            source_row: PlannerRow | None = None
            source_block: CategoryBlock | None = None
            if isinstance(source, CategoryBlock):
                parent_row = source.parent()
                if isinstance(parent_row, PlannerRow):
                    source_row = parent_row
                    source_block = source
            # Emit first to create the new row, then remove from source
            # Use QTimer to defer removal so drop zone isn't destroyed mid-operation
            self.block_dropped.emit(keyword, self.insert_position)
            if source_row is not None and source_block is not None:
                QtCore.QTimer.singleShot(0, lambda r=source_row, b=source_block: r.remove_block(b))
            event.acceptProposedAction()


# ---------------------------------------------------------------------------
# Palette list with custom drag MIME
# ---------------------------------------------------------------------------

class PaletteCategoryList(QtWidgets.QListWidget):
    """List widget that produces the right MIME format when dragging items."""

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setDefaultDropAction(QtCore.Qt.DropAction.CopyAction)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)

    def startDrag(self, supported_actions: QtCore.Qt.DropAction) -> None:  # type: ignore[override]
        items = self.selectedItems()
        if not items:
            return
        keyword = items[0].data(QtCore.Qt.ItemDataRole.UserRole) or items[0].text()

        drag = QtGui.QDrag(self)
        mime = QtCore.QMimeData()
        mime.setText(keyword)
        mime.setData("application/x-planner-block", keyword.encode("utf-8"))
        drag.setMimeData(mime)
        drag.exec(QtCore.Qt.DropAction.CopyAction | QtCore.Qt.DropAction.MoveAction)


# ---------------------------------------------------------------------------
# Main Planner Window
# ---------------------------------------------------------------------------

class PlannerWindow(QtWidgets.QDialog):
    """Drag-and-drop marker category planner.

    Signals
    -------
    plan_execute_requested(list[list[str]])
        Emitted when user clicks "Wykonaj".  Payload is a list of rows,
        each row being a list of keyword strings.
    """

    plan_execute_requested = QtCore.Signal(list)  # list[list[str]]
    closed = QtCore.Signal()

    def __init__(self, categories: list[str] | None = None, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("📋 Planator – Kolejność Markerów")
        self.resize(680, 560)
        self.setMinimumSize(500, 400)
        self.setStyleSheet("background-color: #1e1e1e; color: #e0e0e0;")

        self._all_categories: list[str] = list(categories or [])
        self._category_counts: dict[str, int] = {}  # Store marker counts
        self._rows: list[PlannerRow] = []
        self._saved_plans: dict[str, list[list[str]]] = _load_plans()

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(8)

        # -- Top toolbar --
        toolbar = QtWidgets.QHBoxLayout()
        toolbar.setSpacing(8)

        toolbar_btn_style = (
            "QPushButton { background-color: #404040; color: #e0e0e0; border: 1px solid #555;"
            "border-radius: 5px; padding: 5px 12px; font-size: 11pt; }"
            "QPushButton:hover { background-color: #505050; }"
            "QPushButton:pressed { background-color: #353535; }"
            "QPushButton:disabled { color: #666; }"
        )

        # Saved plan selector
        self._plan_combo = QtWidgets.QComboBox()
        self._plan_combo.setMinimumWidth(140)
        self._plan_combo.setStyleSheet(
            "QComboBox { padding: 4px 8px; font-size: 11pt; background: #353535; color: #e0e0e0; border: 1px solid #555; border-radius: 4px; }"
        )
        self._plan_combo.addItem("— nowy plan —")
        for name in sorted(self._saved_plans.keys()):
            self._plan_combo.addItem(name)
        self._plan_combo.currentTextChanged.connect(self._on_plan_selected)
        toolbar.addWidget(QtWidgets.QLabel("Plan:"))
        toolbar.addWidget(self._plan_combo)

        self._save_plan_btn = QtWidgets.QPushButton("💾 Zapisz")
        self._save_plan_btn.setStyleSheet(toolbar_btn_style)
        self._save_plan_btn.setToolTip("Zapisz obecny plan pod nazwą")
        self._save_plan_btn.clicked.connect(self._save_current_plan)
        toolbar.addWidget(self._save_plan_btn)

        self._delete_plan_btn = QtWidgets.QPushButton("🗑 Usuń")
        self._delete_plan_btn.setStyleSheet(toolbar_btn_style)
        self._delete_plan_btn.setToolTip("Usuń wybrany plan")
        self._delete_plan_btn.clicked.connect(self._delete_current_plan)
        toolbar.addWidget(self._delete_plan_btn)

        toolbar.addStretch(1)

        self._clear_btn = QtWidgets.QPushButton("🧹 Wyczyść")
        self._clear_btn.setStyleSheet(toolbar_btn_style)
        self._clear_btn.setToolTip("Usuń wszystkie wiersze z planu")
        self._clear_btn.clicked.connect(self._clear_plan)
        toolbar.addWidget(self._clear_btn)

        main_layout.addLayout(toolbar)

        # -- Info / legend --
        legend = QtWidgets.QLabel(
            "⬇ Bloczki jeden pod drugim = odtwarzaj po kolei   |   "
            "➡ Bloczki obok siebie = szukaj razem (łączone)"
        )
        legend.setWordWrap(True)
        legend.setStyleSheet("color: #888; font-size: 9pt; padding: 2px 4px;")
        main_layout.addWidget(legend)

        # -- Splitter: available categories (left) | plan area (right) --
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setHandleWidth(6)

        # Left panel: palette of available categories
        palette_widget = QtWidgets.QWidget()
        palette_layout = QtWidgets.QVBoxLayout(palette_widget)
        palette_layout.setContentsMargins(4, 4, 4, 4)
        palette_layout.setSpacing(4)

        palette_header = QtWidgets.QLabel("📦 Dostępne kategorie")
        palette_header.setStyleSheet("color: #aaa; font-weight: bold; font-size: 10pt;")
        palette_layout.addWidget(palette_header)

        # Search/filter in palette
        self._palette_filter = QtWidgets.QLineEdit()
        self._palette_filter.setPlaceholderText("🔍 Filtruj...")
        self._palette_filter.setStyleSheet(
            "QLineEdit { background: #303030; border: 1px solid #555; padding: 4px; color: #e0e0e0; border-radius: 4px; font-size: 10pt; }"
        )
        self._palette_filter.textChanged.connect(self._filter_palette)
        palette_layout.addWidget(self._palette_filter)

        self._palette_list = PaletteCategoryList()
        self._palette_list.setStyleSheet(
            "QListWidget { background: #2b2b2b; border: 1px solid #444; border-radius: 4px; }"
            "QListWidget::item { padding: 6px; color: #e0e0e0; font-size: 11pt; }"
            "QListWidget::item:hover { background: #3a3a3a; }"
            "QListWidget::item:selected { background: #0078d4; color: white; }"
        )
        # Double-click to add to new row
        self._palette_list.itemDoubleClicked.connect(self._on_palette_double_click)
        palette_layout.addWidget(self._palette_list, stretch=1)

        # Quick-add button
        self._add_btn = QtWidgets.QPushButton("➕ Dodaj do nowego wiersza")
        self._add_btn.setStyleSheet(toolbar_btn_style)
        self._add_btn.clicked.connect(self._add_selected_to_new_row)
        palette_layout.addWidget(self._add_btn)

        # Custom keyword input
        custom_layout = QtWidgets.QHBoxLayout()
        self._custom_input = QtWidgets.QLineEdit()
        self._custom_input.setPlaceholderText("Własne słowo kluczowe...")
        self._custom_input.setStyleSheet(
            "QLineEdit { background: #303030; border: 1px solid #555; padding: 4px; color: #e0e0e0; border-radius: 4px; font-size: 10pt; }"
        )
        self._custom_input.returnPressed.connect(self._add_custom_keyword)
        custom_layout.addWidget(self._custom_input, stretch=1)
        self._custom_add_btn = QtWidgets.QPushButton("+")
        self._custom_add_btn.setFixedSize(30, 28)
        self._custom_add_btn.setStyleSheet(toolbar_btn_style)
        self._custom_add_btn.clicked.connect(self._add_custom_keyword)
        custom_layout.addWidget(self._custom_add_btn)
        palette_layout.addLayout(custom_layout)

        splitter.addWidget(palette_widget)

        # Right panel: plan canvas (scrollable rows)
        plan_panel = QtWidgets.QWidget()
        plan_panel_layout = QtWidgets.QVBoxLayout(plan_panel)
        plan_panel_layout.setContentsMargins(4, 4, 4, 4)
        plan_panel_layout.setSpacing(0)

        plan_header = QtWidgets.QLabel("🎯 Plan wykonania")
        plan_header.setStyleSheet("color: #aaa; font-weight: bold; font-size: 10pt;")
        plan_panel_layout.addWidget(plan_header)

        self._plan_scroll = QtWidgets.QScrollArea()
        self._plan_scroll.setWidgetResizable(True)
        self._plan_scroll.setAcceptDrops(True)
        self._plan_scroll.setStyleSheet(
            "QScrollArea { border: 1px solid #444; border-radius: 4px; background: #252525; }"
        )

        self._plan_container = QtWidgets.QWidget()
        self._plan_container.setAcceptDrops(True)
        self._plan_layout = QtWidgets.QVBoxLayout(self._plan_container)
        self._plan_layout.setContentsMargins(6, 6, 6, 6)
        self._plan_layout.setSpacing(2)
        self._plan_layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

        self._plan_scroll.setWidget(self._plan_container)
        plan_panel_layout.addWidget(self._plan_scroll, stretch=1)

        # Total marker count (big, prominent)
        self._total_label = QtWidgets.QLabel("")
        self._total_label.setStyleSheet(
            "color: #2979FF; font-size: 16pt; font-weight: bold; padding: 4px 6px;"
        )
        self._total_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        plan_panel_layout.addWidget(self._total_label)

        # Plan summary (step details)
        self._summary_label = QtWidgets.QLabel("")
        self._summary_label.setStyleSheet("color: #aaa; font-size: 10pt; padding: 2px 6px;")
        self._summary_label.setWordWrap(True)
        plan_panel_layout.addWidget(self._summary_label)

        splitter.addWidget(plan_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)

        main_layout.addWidget(splitter, stretch=1)

        # -- Bottom buttons --
        bottom = QtWidgets.QHBoxLayout()
        bottom.setSpacing(10)

        self._reverse_btn = QtWidgets.QPushButton("🔄 Odwróć kolejność")
        self._reverse_btn.setStyleSheet(toolbar_btn_style)
        self._reverse_btn.setToolTip("Odwróć kolejność wierszy")
        self._reverse_btn.clicked.connect(self._reverse_plan)
        bottom.addWidget(self._reverse_btn)

        self._duplicate_btn = QtWidgets.QPushButton("📑 Duplikuj wiersz")
        self._duplicate_btn.setStyleSheet(toolbar_btn_style)
        self._duplicate_btn.setToolTip("Duplikuj ostatni wiersz")
        self._duplicate_btn.clicked.connect(self._duplicate_last_row)
        bottom.addWidget(self._duplicate_btn)

        bottom.addStretch(1)

        self._execute_btn = QtWidgets.QPushButton("▶  Wykonaj plan")
        self._execute_btn.setStyleSheet(
            "QPushButton { background-color: #0078d4; color: white; border: none; border-radius: 6px;"
            "padding: 8px 24px; font-size: 12pt; font-weight: bold; }"
            "QPushButton:hover { background-color: #1084e0; }"
            "QPushButton:pressed { background-color: #005a9e; }"
            "QPushButton:disabled { background-color: #444; color: #888; }"
        )
        self._execute_btn.clicked.connect(self._execute_plan)
        bottom.addWidget(self._execute_btn)

        main_layout.addLayout(bottom)

        # Populate palette
        self._populate_palette()
        self._update_summary()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_categories(self, categories: list[str], category_counts: dict[str, int] | None = None) -> None:
        """Update available categories in the palette.
        
        Args:
            categories: List of category keywords
            category_counts: Optional dict mapping category to marker count (for sorting)
        """
        self._category_counts = category_counts or {}
        # Sort categories by count (descending), then alphabetically
        self._all_categories = sorted(
            categories,
            key=lambda c: (-self._category_counts.get(c, 0), c.lower())
        )
        self._populate_palette()
        self._refresh_palette_visibility()

    def get_plan(self) -> list[list[str]]:
        """Return current plan as list of rows, each row is list of keywords."""
        return [row.keywords for row in self._rows if row.keywords]

    def load_plan(self, plan: list[list[str]]) -> None:
        """Load a plan programmatically."""
        self._clear_plan()
        for keywords in plan:
            if keywords:
                row = self._add_row()
                for kw in keywords:
                    row.add_block(kw)
        self._rebuild_drop_zones()
        self._update_summary()
        self._refresh_palette_visibility()

    # ------------------------------------------------------------------
    # Palette
    # ------------------------------------------------------------------

    def _populate_palette(self) -> None:
        self._palette_list.clear()
        for cat in self._all_categories:  # Already sorted by set_categories
            count = self._category_counts.get(cat, 0)
            display_text = f"{cat.upper()} ({count})" if count > 0 else cat.upper()
            item = QtWidgets.QListWidgetItem(display_text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, cat)
            # Enable drag
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsDragEnabled)
            self._palette_list.addItem(item)

    def _filter_palette(self, text: str) -> None:
        text_lower = text.strip().lower()
        used_keywords = self._get_used_keywords()
        for i in range(self._palette_list.count()):
            item = self._palette_list.item(i)
            if item:
                kw = (item.data(QtCore.Qt.ItemDataRole.UserRole) or "").lower()
                hidden_by_filter = bool(text_lower and text_lower not in kw)
                hidden_by_used = kw in used_keywords
                item.setHidden(hidden_by_filter or hidden_by_used)

    def _get_used_keywords(self) -> set[str]:
        """Return set of keywords currently used in the plan."""
        used: set[str] = set()
        for row in self._rows:
            for kw in row.keywords:
                used.add(kw.lower())
        return used

    def _refresh_palette_visibility(self) -> None:
        """Refresh which palette items are visible based on plan usage."""
        self._filter_palette(self._palette_filter.text())

    def _on_palette_double_click(self, item: QtWidgets.QListWidgetItem) -> None:
        """Double-click on a palette item adds it to a new row."""
        keyword = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if keyword:
            row = self._add_row()
            row.add_block(keyword)
            self._update_summary()

    # ------------------------------------------------------------------
    # Row management
    # ------------------------------------------------------------------

    def _add_row(self, position: int | None = None) -> PlannerRow:
        row = PlannerRow(len(self._rows))
        row.became_empty.connect(self._on_row_empty)
        row.changed.connect(self._on_plan_changed)

        if position is None:
            idx = self._plan_layout.count()  # append at end
            self._rows.append(row)
        else:
            idx = 0
            # Calculate widget index from position
            for i, existing_pos in enumerate(range(position)):
                idx += 2  # drop_zone + row
            self._rows.insert(position, row)

        self._plan_layout.insertWidget(idx, row)
        self._renumber_rows()
        self._rebuild_drop_zones()
        return row

    def _remove_row(self, row: PlannerRow) -> None:
        if row in self._rows:
            self._rows.remove(row)
            self._plan_layout.removeWidget(row)
            row.deleteLater()
            self._renumber_rows()
            self._rebuild_drop_zones()
            self._update_summary()
            self._refresh_palette_visibility()

    def _renumber_rows(self) -> None:
        for i, row in enumerate(self._rows):
            row.set_row_index(i)

    def _on_row_empty(self, row: PlannerRow) -> None:
        self._remove_row(row)

    def _on_plan_changed(self) -> None:
        self._update_summary()
        self._refresh_palette_visibility()

    def _rebuild_drop_zones(self) -> None:
        """Rebuild drop zones between rows so blocks can be dropped to create new rows."""
        # Remove existing drop zones
        for i in reversed(range(self._plan_layout.count())):
            item = self._plan_layout.itemAt(i)
            if item is None:
                continue
            widget = item.widget()
            if isinstance(widget, RowDropZone):
                self._plan_layout.removeWidget(widget)
                widget.deleteLater()

        # Insert drop zones between rows and at top/bottom
        positions: list[int] = []
        for i in range(len(self._rows) + 1):
            positions.append(i)

        # We insert from bottom to top so indices don't shift
        for pos in reversed(positions):
            zone = RowDropZone(pos)
            zone.block_dropped.connect(self._on_block_dropped_between)
            # Calculate widget index: each row takes 1 slot, we need to insert before row at 'pos'
            widget_idx = 0
            for r_idx in range(pos):
                # count: drop_zone + row
                widget_idx += 2
            self._plan_layout.insertWidget(widget_idx, zone)

    def _on_block_dropped_between(self, keyword: str, position: int) -> None:
        """Handle a block dropped between rows – create a new row."""
        row = PlannerRow(position)
        row.became_empty.connect(self._on_row_empty)
        row.changed.connect(self._on_plan_changed)

        self._rows.insert(position, row)
        # Insert at the correct widget position
        widget_idx = position * 2 + 1  # after the drop zone
        self._plan_layout.insertWidget(widget_idx, row)

        row.add_block(keyword)
        self._renumber_rows()
        self._rebuild_drop_zones()
        self._update_summary()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _add_selected_to_new_row(self) -> None:
        """Add selected palette item to a new row."""
        items = self._palette_list.selectedItems()
        if not items:
            return
        keyword = items[0].data(QtCore.Qt.ItemDataRole.UserRole)
        if keyword:
            row = self._add_row()
            row.add_block(keyword)
            self._update_summary()

    def _add_custom_keyword(self) -> None:
        """Add custom keyword from input field."""
        keyword = self._custom_input.text().strip()
        if not keyword:
            return
        row = self._add_row()
        row.add_block(keyword)
        self._custom_input.clear()
        self._update_summary()

    def _clear_plan(self) -> None:
        """Remove all rows."""
        for row in list(self._rows):
            self._plan_layout.removeWidget(row)
            row.deleteLater()
        self._rows.clear()
        # Remove drop zones
        for i in reversed(range(self._plan_layout.count())):
            item = self._plan_layout.itemAt(i)
            if item is None:
                continue
            widget = item.widget()
            if isinstance(widget, RowDropZone):
                self._plan_layout.removeWidget(widget)
                widget.deleteLater()
        self._rebuild_drop_zones()
        self._update_summary()
        self._refresh_palette_visibility()

    def _reverse_plan(self) -> None:
        """Reverse the order of all rows."""
        if len(self._rows) < 2:
            return
        plan = self.get_plan()
        plan.reverse()
        self.load_plan(plan)

    def _duplicate_last_row(self) -> None:
        """Duplicate the last row."""
        if not self._rows:
            return
        last_keywords = self._rows[-1].keywords
        if last_keywords:
            row = self._add_row()
            for kw in last_keywords:
                row.add_block(kw)
            self._update_summary()

    def _execute_plan(self) -> None:
        """Emit the plan for execution."""
        plan = self.get_plan()
        if not plan:
            return
        self.plan_execute_requested.emit(plan)

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------

    def _update_summary(self) -> None:
        plan = self.get_plan()
        if not plan:
            self._total_label.setText("")
            self._summary_label.setText("Plan jest pusty. Przeciągnij bloczki z palety lub użyj przycisku +.")
            self._execute_btn.setEnabled(False)
            return

        self._execute_btn.setEnabled(True)
        
        # Calculate total marker count in plan
        total_markers = 0
        for row_kws in plan:
            for kw in row_kws:
                total_markers += self._category_counts.get(kw, 0)
        
        self._total_label.setText(f"🎯 Łącznie markerów: {total_markers}")
        
        parts: list[str] = []
        for i, row_kws in enumerate(plan, 1):
            row_count = sum(self._category_counts.get(kw, 0) for kw in row_kws)
            joined = " + ".join(kw.upper() for kw in row_kws)
            parts.append(f"Krok {i}: {joined} [{row_count}]")
        
        self._summary_label.setText(" → ".join(parts))

    # ------------------------------------------------------------------
    # Save / Load plans
    # ------------------------------------------------------------------

    def _save_current_plan(self) -> None:
        plan = self.get_plan()
        if not plan:
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, "Zapisz plan", "Nazwa planu:", QtWidgets.QLineEdit.EchoMode.Normal, ""
        )
        if not ok or not name.strip():
            return
        name = name.strip()
        self._saved_plans[name] = plan
        _save_plans(self._saved_plans)
        # Update combo
        if self._plan_combo.findText(name) < 0:
            self._plan_combo.addItem(name)
        self._plan_combo.setCurrentText(name)

    def _delete_current_plan(self) -> None:
        name = self._plan_combo.currentText()
        if name == "— nowy plan —" or name not in self._saved_plans:
            return
        reply = QtWidgets.QMessageBox.question(
            self, "Usuń plan", f"Usunąć plan '{name}'?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        del self._saved_plans[name]
        _save_plans(self._saved_plans)
        idx = self._plan_combo.findText(name)
        if idx >= 0:
            self._plan_combo.removeItem(idx)
        self._plan_combo.setCurrentIndex(0)

    def _on_plan_selected(self, name: str) -> None:
        if name == "— nowy plan —":
            return
        plan = self._saved_plans.get(name)
        if plan:
            self.load_plan(plan)

    # ------------------------------------------------------------------
    # Overrides
    # ------------------------------------------------------------------

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self.closed.emit()
        super().closeEvent(event)
