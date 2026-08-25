from __future__ import annotations

import logging
import os
import sys
import subprocess
import time
import string
import re
from typing import Any, Protocol, Type
import threading

from PySide6 import QtCore, QtGui, QtWidgets

# Planner (marker sequence planner)
from .planner_window import PlannerWindow

# MIDI support
try:
    import rtmidi
    MIDI_AVAILABLE = True
except ImportError:
    rtmidi = None
    MIDI_AVAILABLE = False

# pyautogui for mouse automation (Option+click for I/O)
try:
    import pyautogui
    PYAUTOGUI_AVAILABLE = True
except ImportError:
    pyautogui = None
    PYAUTOGUI_AVAILABLE = False

# macOS input monitoring permission helpers
try:
    from Quartz import CGPreflightListenEventAccess, CGRequestListenEventAccess
    MACOS_INPUT_MONITOR_CHECK_AVAILABLE = True
except ImportError:
    CGPreflightListenEventAccess = None
    CGRequestListenEventAccess = None
    MACOS_INPUT_MONITOR_CHECK_AVAILABLE = False

# macOS global hotkeys support
try:
    from Cocoa import NSEvent
    from AppKit import NSApp, NSApplication
    MACOS_HOTKEYS_AVAILABLE = True
except ImportError:
    MACOS_HOTKEYS_AVAILABLE = False

from .analysis import AnalysisResult, build_analysis, is_marker_location, get_category_keyword, load_h_patterns
from .mega_categories import MegaCategoriesConfig
from .overlay import MarkerCountOverlay, TopCategoriesWindow, PlannerInfoOverlay
from .status_window import StatusWindow
from .hotkey_manager import HotkeyManager, HotkeySettings
from .settings_dialog import SettingsDialog
from .cue_config import CueMessagesConfig
from .cue_overlay import CueMessageOverlay
from .profile_manager import ProfileManager
from .ptsl_client.models import TimelineLocation


class PTSLWorker(QtCore.QObject):
    """Worker that runs PTSL API calls in a background thread to avoid blocking UI."""
    
    # Signals to communicate results back to main thread
    markers_fetched = QtCore.Signal(list)  # list of markers
    markers_error = QtCore.Signal(str)  # error message
    timeline_fetched = QtCore.Signal(dict)  # timeline selection dict
    transport_fetched = QtCore.Signal(str, bool)  # transport state string, record armed flag
    navigate_done = QtCore.Signal(str, str)  # result ("success"/"missing"/"error"), marker_name
    
    # Signals to request work (from main thread to worker)
    request_markers = QtCore.Signal()
    request_timeline = QtCore.Signal()
    request_transport = QtCore.Signal()
    request_navigate = QtCore.Signal(int, str)  # marker_number, marker_name
    
    def __init__(self, ptsl_client, command_error_type):
        super().__init__()
        self._ptsl_client = ptsl_client
        self._command_error_type = command_error_type
        self._running = True
        self._markers_busy = False  # Prevent overlapping marker requests
        self._timeline_busy = False  # Separate flag for timeline
        self._transport_busy = False  # Separate flag for transport
        self._navigate_busy = False   # Prevent overlapping navigate requests
    
    def setup_connections(self):
        """Setup signal connections after moveToThread - MUST be called after moveToThread!"""
        # Connect request signals to worker slots with QueuedConnection for thread safety
        self.request_markers.connect(self._fetch_markers, QtCore.Qt.ConnectionType.QueuedConnection)
        self.request_timeline.connect(self._fetch_timeline, QtCore.Qt.ConnectionType.QueuedConnection)
        self.request_transport.connect(self._fetch_transport, QtCore.Qt.ConnectionType.QueuedConnection)
        self.request_navigate.connect(self._do_navigate, QtCore.Qt.ConnectionType.QueuedConnection)
    
    @QtCore.Slot()
    def _fetch_markers(self):
        """Fetch markers in background thread."""
        if not self._running or self._markers_busy:
            return
        self._markers_busy = True
        t0 = time.monotonic()
        try:
            markers = list(self._ptsl_client.get_memory_locations())
            elapsed = time.monotonic() - t0
            _WORKER_LOGGER.debug("[PERF] get_memory_locations took %.3fs, got %d markers", elapsed, len(markers))
            if elapsed > 1.0:
                _WORKER_LOGGER.warning("[PERF] SLOW get_memory_locations: %.3fs", elapsed)
            self.markers_fetched.emit(markers)
        except Exception as exc:
            elapsed = time.monotonic() - t0
            _WORKER_LOGGER.warning("[PERF] get_memory_locations FAILED after %.3fs: %s", elapsed, exc)
            self.markers_error.emit(str(exc))
        finally:
            self._markers_busy = False
    
    @QtCore.Slot()
    def _fetch_timeline(self):
        """Fetch timeline selection in background thread."""
        if not self._running or self._timeline_busy:
            return
        self._timeline_busy = True
        t0 = time.monotonic()
        try:
            timeline = self._ptsl_client.get_timeline_selection()
            elapsed = time.monotonic() - t0
            if elapsed > 0.5:
                _WORKER_LOGGER.warning("[PERF] SLOW get_timeline_selection: %.3fs", elapsed)
            self.timeline_fetched.emit(timeline)
        except Exception as exc:
            elapsed = time.monotonic() - t0
            _WORKER_LOGGER.debug("[PERF] get_timeline_selection failed after %.3fs: %s", elapsed, exc)
        finally:
            self._timeline_busy = False
    
    @QtCore.Slot()
    def _fetch_transport(self):
        """Fetch transport state in background thread."""
        if not self._running or self._transport_busy:
            return
        self._transport_busy = True
        t0 = time.monotonic()
        try:
            # NOTE: keep _transport_busy=True for the ENTIRE state+armed sequence
            # to avoid racing on the gRPC stub with a second timer tick.
            try:
                state = self._ptsl_client.get_transport_state()
            except Exception as exc:
                _WORKER_LOGGER.debug("[PERF] get_transport_state failed after %.3fs: %s",
                                     time.monotonic() - t0, exc)
                return

            try:
                is_armed = bool(self._ptsl_client.get_transport_armed())
            except Exception:
                is_armed = False

            elapsed = time.monotonic() - t0
            if elapsed > 0.5:
                _WORKER_LOGGER.warning("[PERF] SLOW transport check: %.3fs", elapsed)
            self.transport_fetched.emit(state, is_armed)
        finally:
            self._transport_busy = False

    @QtCore.Slot(int, str)
    def _do_navigate(self, marker_number: int, marker_name: str):
        """Execute SelectMemoryLocation in background thread."""
        if not self._running:
            self.navigate_done.emit("error", marker_name)
            return
        # Allow navigate even when markers_busy – navigation is independent
        if self._navigate_busy:
            _WORKER_LOGGER.debug("[PERF] navigate skipped (busy) for marker %d", marker_number)
            self.navigate_done.emit("error", marker_name)
            return
        self._navigate_busy = True
        t0 = time.monotonic()
        try:
            self._ptsl_client.select_memory_location(marker_number)
            elapsed = time.monotonic() - t0
            _WORKER_LOGGER.debug("[PERF] select_memory_location(%d) took %.3fs", marker_number, elapsed)
            if elapsed > 1.0:
                _WORKER_LOGGER.warning("[PERF] SLOW select_memory_location(%d): %.3fs", marker_number, elapsed)
            self.navigate_done.emit("success", marker_name)
        except self._command_error_type as exc:
            elapsed = time.monotonic() - t0
            msg = str(exc)
            _WORKER_LOGGER.warning("[PERF] select_memory_location(%d) error after %.3fs: %s",
                                   marker_number, elapsed, msg)
            msg_lower = msg.lower()
            if ("not found" in msg_lower or "missing" in msg_lower or "invalid" in msg_lower
                    or "does not exist" in msg_lower
                    or "deadline" in msg_lower or "timeout" in msg_lower):
                self.navigate_done.emit("missing", marker_name)
            else:
                self.navigate_done.emit("error", marker_name)
        except Exception as exc:
            elapsed = time.monotonic() - t0
            _WORKER_LOGGER.warning("[PERF] select_memory_location(%d) unexpected error after %.3fs: %s",
                                   marker_number, elapsed, exc)
            self.navigate_done.emit("error", marker_name)
        finally:
            self._navigate_busy = False
    
    def stop(self):
        """Stop the worker."""
        self._running = False

_WORKER_LOGGER = logging.getLogger(__name__ + ".worker")

_LOGGER = logging.getLogger(__name__)


# GlobalHotkeyManager moved to hotkey_manager.py - using HotkeyManager with CGEventTap now


class MarkerSearchDialog(QtWidgets.QDialog):
    """Compact search dialog for finding markers with OR search support (using +)."""
    
    _POLISH_MAP = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszaACELNOSZZ")

    @staticmethod
    def _normalize_polish(text: str) -> str:
        """Normalize Polish diacritics to ASCII equivalents."""
        return text.translate(MarkerSearchDialog._POLISH_MAP)

    def __init__(self, parent: QtWidgets.QWidget | None = None):
        # Use tool window so it stays lightweight but does not auto-close like Popup
        super().__init__(None)
        self.setWindowFlags(
            QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowTitle("Szukaj markera")
        self.resize(400, 50)
        
        # Styling - make sure we have a border and proper look
        self.setStyleSheet("""
            QDialog {
                background-color: rgb(40, 40, 40);
                border: 2px solid rgb(100, 100, 100);
            }
            QLineEdit {
                background-color: rgb(50, 50, 50);
                color: white;
                border: 1px solid rgb(80, 80, 80);
                padding: 5px;
                font-size: 14pt;
            }
            QLabel {
                color: #FFA500;
                font-size: 12pt;
                font-weight: bold;
            }
        """)
        
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)
        
        self._search_input = QtWidgets.QLineEdit()
        self._search_input.setPlaceholderText("Wpisz nazwę (użyj + dla wielu)")
        self._search_input.textChanged.connect(self._on_text_changed)
        self._search_input.returnPressed.connect(self.accept)
        layout.addWidget(self._search_input, stretch=1)
        
        self._count_label = QtWidgets.QLabel("(0)")
        self._count_label.setFixedWidth(50)
        self._count_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self._count_label)
        
        self._markers: list[Any] = []
        self._matching_markers: list[Any] = []
        
    def set_markers(self, markers: list[Any]) -> None:
        """Set the list of markers to search through."""
        self._markers = markers
        self._on_text_changed()

    def focus_input(self) -> None:
        """Focus the search box so typing can start immediately."""
        self._search_input.setFocus(QtCore.Qt.FocusReason.ShortcutFocusReason)
        self._search_input.selectAll()
    
    def _on_text_changed(self) -> None:
        """Update matching markers count as user types. Supports OR search with '+'."""
        search_text = self._search_input.text().strip()
        
        if not search_text:
            self._matching_markers = []
            self._count_label.setText("(0)")
            return
        
        # Split by '+' for OR search
        tokens = [token.strip() for token in search_text.split('+') if token.strip()]
        
        if not tokens:
            self._matching_markers = []
            self._count_label.setText("(0)")
            return
        
        # Find markers matching ANY of the tokens
        self._matching_markers = []
        for marker in self._markers:
            name = getattr(marker, "name", "") or ""
            name_lower = name.lower()
            name_norm = self._normalize_polish(name_lower)
            match_found = False
            
            # Check if any token matches (OR logic)
            for token in tokens:
                token_lower = token.lower()
                token_norm = self._normalize_polish(token_lower)
                
                # Check for minus operator (exact match) - e.g. "H"- matches only "H", not "H PAT"
                if token.endswith('-') and len(token) > 1:
                    exact_term = token[:-1]
                    # Remove quotes if present
                    if exact_term.startswith('"') and exact_term.endswith('"') and len(exact_term) > 2:
                        exact_term = exact_term[1:-1]
                    
                    exact_norm = self._normalize_polish(exact_term.lower())
                    if name_norm == exact_norm:
                        match_found = True
                        break
                    continue
                
                # Support quoted strings for exact match
                if token.startswith('"') and token.endswith('"') and len(token) > 2:
                    exact_phrase = token[1:-1].lower()
                    exact_norm = self._normalize_polish(exact_phrase)
                    if exact_norm == name_norm:
                        match_found = True
                        break
                    continue
                
                # Normal partial match (with Polish normalization)
                if token_norm in name_norm:
                    match_found = True
                    break
            
            if match_found:
                self._matching_markers.append(marker)
        
        count = len(self._matching_markers)
        self._count_label.setText(f"({count})")
    
    def get_matching_markers(self) -> list[Any]:
        """Get all matching markers sorted by start time."""
        if not self._matching_markers:
            return []
        
        # Sort by start time
        def get_start_time(marker: Any) -> int:
            try:
                start = getattr(marker, "start_time", None)
                if start is not None:
                    return int(start)
            except (ValueError, TypeError):
                pass
            return 0
        
        return sorted(self._matching_markers, key=get_start_time)
    
    def get_search_query(self) -> str:
        """Get the current search query."""
        return self._search_input.text().strip()
    
    def set_search_query(self, query: str) -> None:
        """Set the search query and trigger matching."""
        self._search_input.setText(query)
        self._on_text_changed()
    
    def showEvent(self, event: QtGui.QShowEvent) -> None:
        """Focus on input when dialog is shown."""
        super().showEvent(event)
        # Only clear if no query is set
        if not self._search_input.text().strip():
            self._search_input.clear()
        self.focus_input()
    
    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        """Handle Escape key to close dialog."""
        if event.key() == QtCore.Qt.Key.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)


class MarkerClient(Protocol):
    def get_memory_locations(self) -> Any: ...
    def get_clip_list(self) -> Any: ...
    def get_session_name(self) -> str: ...
    def get_track_list(self) -> Any: ...
    def rename_track(self, old_name: str, new_name: str) -> None: ...
    def select_memory_location(self, location_number: int) -> None: ...
    def get_empty_tracks(self) -> list[str]: ...
    def select_tracks_by_name(self, track_names: list[str]) -> None: ...
    def delete_selected_tracks_via_menu(self) -> None: ...


def marker_name_not_clip(marker: Any, clip_names: set[str]) -> bool:
    if not clip_names:
        return True

    raw_name = getattr(marker, "name", None)
    if not isinstance(raw_name, str):
        return True

    normalized = raw_name.strip().lower()
    if not normalized:
        return True

    # Dokładne dopasowanie nazwy w clip_names
    if normalized in clip_names:
        return False

    # Sprawdzanie bez ostatniego rozszerzenia (np. "file.L" → "file")
    base_parts = normalized.rsplit(".", 1)
    if len(base_parts) == 2 and base_parts[0] in clip_names:
        return False

    # Dodatkowa heurystyka: jeśli nazwa zaczyna się od "audio" i ma charakterystyczne wzorce plików audio
    # (kanały .L/.R, numeracja -01/-02, suffixsy typu -gain_XX), to prawdopodobnie to clip marker
    if normalized.startswith("audio "):
        # Typowe wzorce nazw audio clipów
        import re
        audio_pattern = re.compile(
            r'^audio\s+\d+\.(gr[ap]|grp|wav|aif|aiff)(-[a-z_]+)?(-\d+)?(\.[lr])?$',
            re.IGNORECASE
        )
        if audio_pattern.match(normalized):
            return False
        
        # Jeśli zawiera "-gain_" lub podobne techniczne suffixsy i kończy się na .L/.R
        if "-gain" in normalized or "-render" in normalized or "-bounce" in normalized:
            if normalized.endswith((".l", ".r")):
                return False

    return True


class MainWindow(QtWidgets.QMainWindow):
    reconnect_finished = QtCore.Signal(bool, str)
    """UI driving the marker analysis workflow."""

    def __init__(
        self,
        ptsl_client: MarkerClient,
        command_error_type: Type[BaseException],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ptsl_client = ptsl_client
        self._command_error_type = command_error_type
        self._cached_markers: list[Any] = []
        self._raw_markers: list[Any] = []
        self._prev_raw_marker_count: int = 0  # for session-change rate-reset detection
        self._last_result: AnalysisResult | None = None
        self._overlay_opacity: float = 0.5
        self._marker_info_window: 'MarkerInfoWindow' | None = None
        self._categories_window: 'TopCategoriesWindow' | None = None
        self._ignore_h_markers: bool = False
        self._current_playhead_position: int = 0  # Current playhead position in samples
        self._mega_categories = MegaCategoriesConfig()  # Mega categories configuration
        load_h_patterns()  # Load configurable H marker patterns
        self._search_dialog: MarkerSearchDialog | None = None
        self._hotkey_manager: HotkeyManager | None = None
        self._hotkey_settings: HotkeySettings = HotkeySettings.load()
        self._cue_messages: CueMessagesConfig = CueMessagesConfig.load()
        self._cue_overlay: CueMessageOverlay | None = None
        self._profile_manager = ProfileManager()  # Profile management
        self._profile_switching: bool = False  # Flag to prevent recursive updates
        self._main_window_pinned: bool = True  # visible by default at startup
        self._input_monitoring_prompt_shown: bool = False
        self._is_online: bool = False
        self._hotkeys_user_enabled: bool = False  # OFF by default – user enables manually
        self._hotkeys_running: bool = False
        self._toast_label: QtWidgets.QLabel | None = None
        self._toast_timer = QtCore.QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast_message)
        # Throttle timer for MarkerInfoWindow refreshes — max once per 3 s from auto-updates
        self._marker_info_last_updated: float = 0.0
        self._marker_info_update_timer = QtCore.QTimer(self)
        self._marker_info_update_timer.setSingleShot(True)
        self._marker_info_update_timer.timeout.connect(self._do_update_marker_info_window)
        self._reconnect_timer = QtCore.QTimer(self)
        self._reconnect_timer.setInterval(4000)
        self._reconnect_timer.setSingleShot(False)
        self._reconnect_timer.timeout.connect(self._attempt_reconnect)
        self._reconnect_in_progress = False
        self.reconnect_finished.connect(self._on_reconnect_finished)
        self._consecutive_marker_errors: int = 0  # How many fetch errors in a row (session changes cause 1-3)
        
        # Marker search state
        self._filtered_markers: list[Any] = []  # Current search results
        self._current_search_index: int = -1     # Current position in filtered markers
        self._search_query: str = ""             # Current search query
        # When the user reaches the last marker with →, we show "end of list" and
        # set this flag.  The very next → press will wrap to the beginning as expected;
        # any other event (sync, new search, ←) resets the flag.
        self._nav_wrap_pending: bool = False
        
        self._last_filtered_signature: tuple[int, int] | None = None

        # Planner state
        self._planner_window: PlannerWindow | None = None
        self._planner_info_overlay: PlannerInfoOverlay | None = None
        self._planner_executing: bool = False
        self._planner_plan: list[list[str]] = []
        self._planner_step: int = 0
        self._planner_step_boundaries: list[int] = []

        # Range filter (timecode -> samples)
        self._range_start_samples: int | None = None
        self._range_end_samples: int | None = None
        self._range_request_pending: bool = False
        
        # Preroll state
        self._preroll_active: bool = False
        self._preroll_start_time: int = 0
        self._preroll_duration: int = 0
        self._preroll_timer_local = QtCore.QTimer(self)
        self._preroll_timer_local.timeout.connect(self._update_preroll_progress)
        self._session_sample_rate: int = 48000
        self._last_transport_state: str = "stopped"
        self._last_transport_armed: bool = False
        self._is_pt_recording: bool = False  # Track actual PT recording state
        
        # MIDI state
        self._midi_out: Any = None
        self._midi_note_on: bool = False
        self._midi_send_on_rec: bool = False
        
        # System tray icon for showing main window
        self._tray_icon: QtWidgets.QSystemTrayIcon | None = None
        self._setup_system_tray()

        self.setWindowTitle("MarkerPilot")
        self.resize(720, 500)

        self._status = QtWidgets.QStatusBar()
        self.setStatusBar(self._status)

        container = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(container)
        layout.setContentsMargins(12, 12, 12, 8)
        layout.setSpacing(10)
        self.setCentralWidget(container)

        # Modern button style
        button_style = """
            QPushButton {
                background-color: #404040;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 12px;
            }
            QPushButton:hover {
                background-color: #505050;
                border: 1px solid #666;
            }
            QPushButton:pressed {
                background-color: #353535;
            }
            QPushButton:disabled {
                background-color: #2a2a2a;
                color: #666;
            }
        """

        # First row: Main actions
        controls_row1 = QtWidgets.QHBoxLayout()
        controls_row1.setSpacing(8)
        
        # Action buttons with text
        self._copy_button = QtWidgets.QPushButton("📋 Kopiuj")
        self._copy_button.setStyleSheet(button_style)
        self._copy_button.setToolTip("Kopiuj raport do schowka")
        self._copy_button.setEnabled(False)
        self._copy_button.clicked.connect(self.copy_report)
        controls_row1.addWidget(self._copy_button)

        controls_row1.addSpacing(12)

        # Profile selector
        profile_layout = QtWidgets.QHBoxLayout()
        profile_layout.setSpacing(4)
        
        self._profile_combo = QtWidgets.QComboBox()
        self._profile_combo.setMinimumWidth(110)
        self._profile_combo.setStyleSheet("padding: 4px; font-size: 12px;")
        self._profile_combo.setToolTip("Profil konfiguracji")
        self._profile_combo.currentTextChanged.connect(self._on_profile_changed)
        profile_layout.addWidget(self._profile_combo)
        
        # Profile + button with better visibility
        profile_btn_style = """
            QPushButton {
                background-color: #505050;
                color: #ffffff;
                border: 1px solid #666;
                border-radius: 4px;
                font-size: 16px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #606060;
            }
            QPushButton:pressed {
                background-color: #404040;
            }
        """
        
        self._add_profile_btn = QtWidgets.QPushButton("+")
        self._add_profile_btn.setFixedSize(28, 28)
        self._add_profile_btn.setStyleSheet(profile_btn_style)
        self._add_profile_btn.setToolTip("Dodaj nowy profil")
        self._add_profile_btn.clicked.connect(self._add_profile)
        profile_layout.addWidget(self._add_profile_btn)
        
        self._delete_profile_btn = QtWidgets.QPushButton("−")
        self._delete_profile_btn.setFixedSize(28, 28)
        self._delete_profile_btn.setStyleSheet(profile_btn_style)
        self._delete_profile_btn.setToolTip("Usuń wybrany profil")
        self._delete_profile_btn.clicked.connect(self._delete_profile)
        profile_layout.addWidget(self._delete_profile_btn)
        
        controls_row1.addLayout(profile_layout)
        
        controls_row1.addSpacing(6)
        
        # Settings button with gear icon
        self._settings_button = QtWidgets.QPushButton("⚙")
        self._settings_button.setFixedSize(30, 30)
        self._settings_button.setStyleSheet("""
            QPushButton {
                background-color: #404040;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 6px;
                font-size: 18px;
            }
            QPushButton:hover {
                background-color: #505050;
            }
        """)
        self._settings_button.setToolTip("Ustawienia")
        self._settings_button.clicked.connect(self._show_settings_dialog)
        controls_row1.addWidget(self._settings_button)
        
        controls_row1.addSpacing(6)

        controls_row1.addSpacing(4)

        # Toggle button style (shared with controls_row2 buttons)
        toggle_style = """
            QPushButton {
                background-color: #353535;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 11px;
            }
            QPushButton:checked {
                background-color: #0078d4;
                color: white;
                border: 1px solid #005a9e;
            }
            QPushButton:hover {
                background-color: #454545;
            }
            QPushButton:checked:hover {
                background-color: #1084e0;
            }
        """

        # Planner toggle (moved here to save width)
        self._planner_button = QtWidgets.QPushButton("📋 Plan")
        self._planner_button.setToolTip("Otwórz planator kolejności markerów")
        self._planner_button.setCheckable(True)
        self._planner_button.setStyleSheet(toggle_style)
        self._planner_button.toggled.connect(self._on_planner_toggled)
        controls_row1.addWidget(self._planner_button)

        # Planner Info overlay toggle
        self._planner_info_button = QtWidgets.QPushButton("📋 Info")
        self._planner_info_button.setToolTip("Pokaż/ukryj nakładkę z krokami planu")
        self._planner_info_button.setCheckable(True)
        self._planner_info_button.setStyleSheet(toggle_style)
        self._planner_info_button.toggled.connect(self._on_planner_info_toggled)
        controls_row1.addWidget(self._planner_info_button)

        controls_row1.addSpacing(4)
        
        # Connection status label (online/offline indicator)
        self._status_label = QtWidgets.QLabel("● OFFLINE")
        self._status_label.setStyleSheet("color: #FF5252; font-weight: bold; font-size: 11px;")
        self._status_label.setMinimumWidth(70)
        self._status_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        controls_row1.addWidget(self._status_label)
        layout.addLayout(controls_row1)

        # Second row: Window toggles and opacity
        controls_row2 = QtWidgets.QHBoxLayout()
        controls_row2.setSpacing(8)

        # toggle_style already defined above in controls_row1

        self._toggle_overlay = QtWidgets.QPushButton("📊 Licznik")
        self._toggle_overlay.setToolTip("Pokaż/ukryj licznik markerów")
        self._toggle_overlay.setCheckable(True)
        self._toggle_overlay.setStyleSheet(toggle_style)
        self._toggle_overlay.toggled.connect(self._on_overlay_toggled)
        self._toggle_overlay.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self._toggle_overlay.customContextMenuRequested.connect(self._show_overlay_context_menu)
        controls_row2.addWidget(self._toggle_overlay)

        self._marker_info_button = QtWidgets.QPushButton("📍 Markery")
        self._marker_info_button.setToolTip("Pokaż/ukryj okno markerów")
        self._marker_info_button.setCheckable(True)
        self._marker_info_button.setStyleSheet(toggle_style)
        self._marker_info_button.toggled.connect(self._on_marker_info_toggled)
        self._marker_info_button.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self._marker_info_button.customContextMenuRequested.connect(self._show_marker_info_context_menu)
        controls_row2.addWidget(self._marker_info_button)

        self._categories_button = QtWidgets.QPushButton("🏆 Top 3")
        self._categories_button.setToolTip("Pokaż/ukryj top 3 kategorie")
        self._categories_button.setCheckable(True)
        self._categories_button.setStyleSheet(toggle_style)
        self._categories_button.toggled.connect(self._on_categories_toggled)
        self._categories_button.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self._categories_button.customContextMenuRequested.connect(self._show_categories_context_menu)
        controls_row2.addWidget(self._categories_button)

        # Status window toggle
        self._status_window_button = QtWidgets.QPushButton("ℹ️ Status")
        self._status_window_button.setToolTip("Pokaż/ukryj okno statusu")
        self._status_window_button.setCheckable(True)
        self._status_window_button.setStyleSheet(toggle_style)
        self._status_window_button.toggled.connect(self._on_status_window_toggled)
        controls_row2.addWidget(self._status_window_button)

        controls_row2.addSpacing(12)
        
        # Hotkeys toggle
        self._hotkeys_toggle_button = QtWidgets.QPushButton("⌨️ OFF")
        self._hotkeys_toggle_button.setToolTip("Włącz/wyłącz skróty klawiszowe")
        self._hotkeys_toggle_button.setCheckable(True)
        self._hotkeys_toggle_button.setStyleSheet(toggle_style)
        self._hotkeys_toggle_button.clicked.connect(self._on_hotkeys_toggled)
        controls_row2.addWidget(self._hotkeys_toggle_button)

        # MIDI on REC checkbox
        self._midi_on_rec_checkbox = QtWidgets.QCheckBox("🎹 MIDI")
        self._midi_on_rec_checkbox.setStyleSheet("font-size: 11px; spacing: 4px;")
        self._midi_on_rec_checkbox.setToolTip("Wysyła MIDI podczas nagrywania")
        self._midi_on_rec_checkbox.stateChanged.connect(self._on_midi_checkbox_changed)
        if not MIDI_AVAILABLE:
            self._midi_on_rec_checkbox.setEnabled(False)
            self._midi_on_rec_checkbox.setToolTip("Brak biblioteki rtmidi")
        controls_row2.addWidget(self._midi_on_rec_checkbox)

        # Permission check button (only visible if issues detected or manually requested)
        self._perm_check_button = QtWidgets.QPushButton("⚠️")
        self._perm_check_button.setFixedSize(32, 32)
        self._perm_check_button.setToolTip("Sprawdź uprawnienia systemowe")
        self._perm_check_button.clicked.connect(self._manual_permission_check)
        self._perm_check_button.setStyleSheet("background-color: #FF5252; color: white; border: none; border-radius: 6px; padding: 4px;")
        self._perm_check_button.hide() # Hidden by default
        controls_row2.addWidget(self._perm_check_button)

        controls_row2.addStretch(1)

        # Opacity control
        opacity_label = QtWidgets.QLabel("🔆")
        opacity_label.setStyleSheet("font-size: 14px;")
        controls_row2.addWidget(opacity_label)
        self._opacity_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self._opacity_slider.setRange(20, 100)
        self._opacity_slider.setValue(int(self._overlay_opacity * 100))
        self._opacity_slider.setFixedWidth(80)
        self._opacity_slider.setToolTip("Przezroczystość okien pomocniczych")
        self._opacity_slider.valueChanged.connect(self._on_opacity_changed)
        controls_row2.addWidget(self._opacity_slider)

        self._opacity_value_label = QtWidgets.QLabel(f"{int(self._overlay_opacity * 100)}%")
        self._opacity_value_label.setFixedWidth(32)
        self._opacity_value_label.setStyleSheet("font-size: 11px;")
        controls_row2.addWidget(self._opacity_value_label)

        layout.addLayout(controls_row2)

        # Range row: TC filter
        range_row = QtWidgets.QHBoxLayout()
        range_row.setSpacing(8)

        range_label = QtWidgets.QLabel("ZAKRES")
        range_label.setStyleSheet("font-size: 11px; font-weight: bold; color: #cfcfcf;")
        range_row.addWidget(range_label)

        self._range_start_input = QtWidgets.QLineEdit()
        self._range_start_input.setPlaceholderText("TC od (np. 01:00:00:00)")
        self._range_start_input.setFixedWidth(110)
        self._range_start_input.setReadOnly(True)
        self._range_start_input.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._range_start_input.setStyleSheet("padding: 4px; font-size: 11px; color: #cfcfcf;")
        range_row.addWidget(self._range_start_input)

        self._range_end_input = QtWidgets.QLineEdit()
        self._range_end_input.setPlaceholderText("TC do (np. 01:05:00:00)")
        self._range_end_input.setFixedWidth(110)
        self._range_end_input.setReadOnly(True)
        self._range_end_input.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._range_end_input.setStyleSheet("padding: 4px; font-size: 11px; color: #cfcfcf;")
        range_row.addWidget(self._range_end_input)

        self._range_from_selection_btn = QtWidgets.QPushButton("WCZYTAJ")
        self._range_from_selection_btn.setStyleSheet(button_style)
        self._range_from_selection_btn.clicked.connect(self._load_range_from_selection)
        range_row.addWidget(self._range_from_selection_btn)

        self._range_reset_btn = QtWidgets.QPushButton("RESET")
        self._range_reset_btn.setStyleSheet(button_style)
        self._range_reset_btn.clicked.connect(self._reset_range_filter)
        range_row.addWidget(self._range_reset_btn)

        self._ignore_h_checkbox = QtWidgets.QCheckBox("Ignoruj H")
        self._ignore_h_checkbox.setStyleSheet("font-size: 11px; spacing: 4px;")
        self._ignore_h_checkbox.setToolTip("Pomija markery z tokenem 'H' (np. H, H PAT, H METAL)")
        self._ignore_h_checkbox.stateChanged.connect(self._on_ignore_h_changed)
        range_row.addWidget(self._ignore_h_checkbox)

        range_row.addStretch(1)
        layout.addLayout(range_row)

        # Main content area with categories sidebar and report
        content_layout = QtWidgets.QHBoxLayout()
        content_layout.setSpacing(12)
        
        # Left side: Top 10 categories list
        categories_group = QtWidgets.QGroupBox("Top 10 Kategorii")
        categories_group.setFixedWidth(210)
        categories_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                font-size: 12px;
                border: 1px solid #555;
                border-radius: 6px;
                margin-top: 8px;
                padding-top: 8px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }
        """)
        categories_layout = QtWidgets.QVBoxLayout(categories_group)
        categories_layout.setContentsMargins(6, 10, 6, 6)
        categories_layout.setSpacing(4)
        
        self._categories_list = QtWidgets.QListWidget()
        self._categories_list.setStyleSheet("""
            QListWidget {
                background-color: #2b2b2b;
                border: 1px solid #555;
                font-family: 'SF Pro Text', 'Helvetica Neue', 'Segoe UI', sans-serif;
                font-size: 11pt;
            }
            QListWidget::item {
                padding: 8px 6px;
                border-bottom: 1px solid #444;
                color: #e0e0e0;
            }
            QListWidget::item:hover {
                background-color: #3a3a3a;
                border-left: 3px solid #0078d4;
            }
            QListWidget::item:selected {
                background-color: #0078d4;
                color: white;
                font-weight: 500;
                border-left: 3px solid #005a9e;
            }
        """)
        self._categories_list.itemClicked.connect(self._on_category_clicked)
        categories_layout.addWidget(self._categories_list)
        
        # Suggestion section (pastel green) - for mixer
        suggestion_group = QtWidgets.QGroupBox("💡 SUGESTIA")
        self._suggestion_group = suggestion_group
        suggestion_group.setStyleSheet("""
            QGroupBox {
                font-weight: bold;
                color: #90EE90;
                border: 2px solid #90EE90;
                border-radius: 5px;
                margin-top: 8px;
                padding-top: 8px;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 5px;
            }
        """)
        suggestion_layout = QtWidgets.QVBoxLayout(suggestion_group)
        suggestion_layout.setContentsMargins(5, 5, 5, 5)
        suggestion_layout.setSpacing(4)
        
        self._suggestion_label_1 = ClickableLabel("—")
        self._suggestion_label_1.setStyleSheet("""
            QLabel {
                color: #98FB98;
                font-size: 11pt;
                background-color: #2a3a2a;
                padding: 6px;
                border-radius: 4px;
            }
            QLabel:hover {
                background-color: #3a4a3a;
                color: #00FF00;
            }
        """)
        self._suggestion_label_1.setWordWrap(True)
        self._suggestion_label_1.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor))
        self._suggestion_label_1.clicked.connect(lambda: self._on_main_suggestion_clicked(0))
        suggestion_layout.addWidget(self._suggestion_label_1)
        
        self._suggestion_label_2 = ClickableLabel("—")
        self._suggestion_label_2.setStyleSheet("""
            QLabel {
                color: #98FB98;
                font-size: 11pt;
                background-color: #2a3a2a;
                padding: 6px;
                border-radius: 4px;
            }
            QLabel:hover {
                background-color: #3a4a3a;
                color: #00FF00;
            }
        """)
        self._suggestion_label_2.setWordWrap(True)
        self._suggestion_label_2.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor))
        self._suggestion_label_2.clicked.connect(lambda: self._on_main_suggestion_clicked(1))
        suggestion_layout.addWidget(self._suggestion_label_2)
        
        # Store suggestion keywords for click handling
        self._main_suggestion_keywords: list[str] = ["", ""]
        
        categories_layout.addWidget(suggestion_group)
        # Hide suggestion UI for now
        self._suggestion_group.hide()
        
        content_layout.addWidget(categories_group)
        
        # Right side: Report view
        self._result_view = QtWidgets.QPlainTextEdit()
        self._result_view.setPlaceholderText("Wyniki analizy pojawią się tutaj.")
        self._result_view.setReadOnly(True)
        
        # Better styling for report text
        self._result_view.setStyleSheet("""
            QPlainTextEdit {
                background-color: #1e1e1e;
                color: #d4d4d4;
                border: 1px solid #555;
                font-family: Menlo, Monaco, 'Courier New', monospace;
                font-size: 13pt;
                line-height: 1.4;
            }
        """)
        
        # Set font for better readability
        font = QtGui.QFont("Menlo, Monaco, Courier New", 13)
        self._result_view.setFont(font)
        
        content_layout.addWidget(self._result_view, stretch=1)
        
        layout.addLayout(content_layout, stretch=1)

        self._overlay = MarkerCountOverlay(self)
        self._overlay.window_closed.connect(self._on_overlay_window_closed)
        self._overlay.set_transparency(self._overlay_opacity)
        self._overlay.hide()

        # Status window for recording/playback indication
        self._status_window = StatusWindow(self)
        self._status_window.window_closed.connect(self._on_status_window_closed)
        self._status_window.hide()

        # Setup PTSL worker thread for non-blocking API calls
        self._ptsl_thread = QtCore.QThread()
        self._ptsl_worker = PTSLWorker(self._ptsl_client, self._command_error_type)
        self._ptsl_worker.moveToThread(self._ptsl_thread)
        
        # Setup connections AFTER moveToThread for proper thread affinity
        self._ptsl_worker.setup_connections()
        
        # Connect worker signals to main thread slots
        self._ptsl_worker.markers_fetched.connect(self._on_markers_fetched)
        self._ptsl_worker.markers_error.connect(self._on_markers_error)
        self._ptsl_worker.timeline_fetched.connect(self._on_timeline_fetched)
        self._ptsl_worker.transport_fetched.connect(self._on_transport_fetched)
        self._ptsl_worker.navigate_done.connect(self._on_navigate_done)
        
        # Navigate-done state (for async navigation)
        self._pending_navigate_marker_name: str = ""
        self._pending_navigate_skipped: int = 0
        
        self._ptsl_thread.start()

        # Setup automatic refresh timer (500ms - fast enough for live marker updates)
        self._auto_refresh_timer = QtCore.QTimer(self)
        self._auto_refresh_timer.timeout.connect(self._request_markers_refresh)
        self._auto_refresh_timer.start(500)  # 0.5 seconds

        # Watchdog: every 10 s check if the CGEventTap thread is still alive.
        # macOS can silently kill the tap after sleep/lock; this auto-restarts it.
        self._hotkey_watchdog_timer = QtCore.QTimer(self)
        self._hotkey_watchdog_timer.setInterval(5_000)  # check every 5 s
        self._hotkey_watchdog_timer.timeout.connect(self._hotkey_watchdog_tick)
        self._hotkey_watchdog_timer.start()
        
        # Setup transport check timer (120ms - responsive status window updates)
        self._transport_timer = QtCore.QTimer(self)
        self._transport_timer.timeout.connect(self._request_transport_check)
        self._transport_poll_interval_ms = 120
        self._timeline_poll_interval_ms = 250
        self._last_timeline_request_ms = 0
        self._transport_timer.start(self._transport_poll_interval_ms)
        
        # Initial refresh
        QtCore.QTimer.singleShot(100, self._request_markers_refresh)
        
        # Setup LOCAL keyboard shortcuts (work only when app has focus)
        # Note: Global hotkeys removed due to macOS threading crashes with Caps Lock
        # Defer setup to allow window to show first (in case of permission dialog)
        QtCore.QTimer.singleShot(0, self._setup_local_shortcuts)
        
        # Restore window states after a short delay to allow windows to initialize
        QtCore.QTimer.singleShot(100, self._restore_window_states)
        
        # Initialize profile combo
        self._init_profile_combo()

    def _suppress_main_window_activation(self, duration_ms: int = 800) -> None:
        """Temporarily prevent the main window from stealing focus."""
        attr = QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating
        self.setAttribute(attr, True)

        def _restore_attr() -> None:
            self.setAttribute(attr, False)

        QtCore.QTimer.singleShot(duration_ms, _restore_attr)

    def _setup_local_shortcuts(self) -> None:
        """Setup GLOBAL keyboard shortcuts for Pro Tools workflow using CGEventTap.
        
        These shortcuts work system-wide, even when app window is hidden,
        allowing you to control markers while working in Pro Tools.
        
        Uses CGEventTap which can intercept and consume events, preventing
        them from reaching Pro Tools when our hotkeys are triggered.
        
        Shortcuts are configurable in Settings.
        """
        # Create hotkey manager with current settings
        self._hotkey_manager = HotkeyManager(self._hotkey_settings)
        
        # Connect signals to actions
        self._hotkey_manager.search_activated.connect(self._show_marker_search)
        self._hotkey_manager.next_activated.connect(self.go_to_next_marker)
        self._hotkey_manager.prev_activated.connect(self.go_to_previous_marker)
        # Start monitoring
        hotkeys_enabled = self._start_hotkeys_monitor()
        
        if hotkeys_enabled:
            s = self._hotkey_settings
            _LOGGER.info(f"Global hotkeys initialized: {s.search_markers.display_string()} (search), "
                        f"{s.prev_marker.display_string()}/{s.next_marker.display_string()} (navigation)")
        else:
            if not self._hotkeys_user_enabled:
                _LOGGER.info("Global hotkeys disabled at startup (enable with ⌨️ button)")
            elif self._hotkey_manager.permission_missing:
                self._show_input_monitoring_hint()
            else:
                _LOGGER.warning("Global hotkeys unavailable on this system")

    def _start_hotkeys_monitor(self) -> bool:
        if not self._hotkey_manager or not self._hotkeys_user_enabled:
            self._hotkeys_running = False
            self._set_hotkeys_button_state(False)
            return False
        if self._hotkeys_running and self._hotkey_manager._running:
            return True
            
        started = self._hotkey_manager.start()
        if started:
            self._hotkeys_running = True
            self._set_hotkeys_button_state(True)
        else:
            self._hotkeys_running = False
            self._set_hotkeys_button_state(False)
            # If start failed and it's because of permissions, show hint
            if self._hotkey_manager.permission_missing:
                # Only show if we haven't shown it recently/already
                self._show_input_monitoring_hint()
        return started

    def _stop_hotkeys_monitor(self) -> None:
        if self._hotkey_manager and self._hotkey_manager._running:
            self._hotkey_manager.stop()
        self._hotkeys_running = False
        self._set_hotkeys_button_state(False)

    def _hotkey_watchdog_tick(self) -> None:
        """Periodically verify the CGEventTap is alive and enabled; recover automatically.

        macOS can silently *disable* a CGEventTap when the process is unresponsive
        (e.g. a brief Pro Tools freeze blocks our gRPC call in the main thread).  In
        that case the background thread is still *alive* but all events are dropped.
        We detect both conditions:
          1. Tap disabled but thread alive  → re-enable the tap in-place (cheap, fast).
          2. Thread dead                    → full stop + start (existing behaviour).
        """
        if not self._hotkeys_user_enabled or not self._hotkeys_running:
            return
        if not self._hotkey_manager:
            return

        if not self._hotkey_manager._running:
            return

        # Case 1: thread is alive but macOS disabled the tap — just re-enable it.
        if self._hotkey_manager.tap_alive and not self._hotkey_manager.tap_enabled:
            _LOGGER.warning(
                "[WATCHDOG] CGEventTap disabled by macOS (process was briefly unresponsive) — re-enabling"
            )
            if self._hotkey_manager.re_enable_tap():
                _LOGGER.info("[WATCHDOG] CGEventTap re-enabled successfully")
            else:
                # Re-enable failed — fall back to full restart.
                _LOGGER.warning("[WATCHDOG] Re-enable failed, falling back to full restart")
                self._stop_hotkeys_monitor()
                if self._start_hotkeys_monitor():
                    _LOGGER.info("[WATCHDOG] Hotkeys fully restarted")
            return

        # Case 2: thread has died — full restart.
        if not self._hotkey_manager.tap_alive:
            _LOGGER.warning("[WATCHDOG] CGEventTap thread died — restarting hotkeys automatically")
            self._stop_hotkeys_monitor()
            if self._start_hotkeys_monitor():
                _LOGGER.info("[WATCHDOG] Hotkeys restarted successfully")
            else:
                _LOGGER.warning("[WATCHDOG] Hotkey restart failed")

    def _manual_permission_check(self) -> None:
        """Manually trigger permission check/request."""
        if not MACOS_INPUT_MONITOR_CHECK_AVAILABLE:
            QtWidgets.QMessageBox.information(self, "Info", "Sprawdzanie uprawnień niedostępne (brak modułu Quartz).")
            return

        try:
            # Force request
            if CGRequestListenEventAccess:
                CGRequestListenEventAccess()
            
            # Check status
            if CGPreflightListenEventAccess:
                has_access = CGPreflightListenEventAccess()
                if has_access:
                    QtWidgets.QMessageBox.information(self, "Sukces", "Uprawnienia są aktywne! Spróbuj włączyć skróty.")
                    self._perm_check_button.hide()
                    # Try to restart hotkeys
                    if self._hotkeys_user_enabled:
                        self._start_hotkeys_monitor()
                else:
                    QtWidgets.QMessageBox.warning(self, "Brak uprawnień", 
                        "Nadal brak uprawnień. Upewnij się, że dodałeś Terminal/Python do listy w Ustawieniach Systemowych -> Prywatność i ochrona -> Monitorowanie danych wejściowych.\n\nCzasami wymagany jest restart aplikacji (Terminala).")
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Błąd", f"Błąd sprawdzania uprawnień: {e}")

    def _set_hotkeys_button_state(self, active: bool) -> None:
        button = getattr(self, "_hotkeys_toggle_button", None)
        if not button:
            return
        previous_block = button.blockSignals(True)
        try:
            button.setChecked(active)
            button.setText("⌨️ ON" if active else "⌨️ OFF")
        finally:
            button.blockSignals(previous_block)

    def _set_button_checked(self, button: QtWidgets.QAbstractButton, checked: bool) -> None:
        """Safely update button checked state without re-triggering signals."""
        if button.isChecked() == checked:
            return
        previous_block = button.blockSignals(True)
        try:
            button.setChecked(checked)
        finally:
            button.blockSignals(previous_block)

    def _sync_window_button_states(self) -> None:
        """Ensure toggle buttons reflect visibility of their floating windows."""
        overlay_visible = self._overlay.isVisible()
        self._set_button_checked(self._toggle_overlay, overlay_visible)
        _LOGGER.debug(f"[SYNC] Licznik: window={overlay_visible}, button={self._toggle_overlay.isChecked()}")
        
        marker_info_visible = bool(self._marker_info_window and self._marker_info_window.isVisible())
        self._set_button_checked(self._marker_info_button, marker_info_visible)
        _LOGGER.debug(f"[SYNC] Markery: window={marker_info_visible}, button={self._marker_info_button.isChecked()}")
        
        categories_visible = bool(self._categories_window and self._categories_window.isVisible())
        self._set_button_checked(self._categories_button, categories_visible)
        _LOGGER.debug(f"[SYNC] Top 3: window={categories_visible}, button={self._categories_button.isChecked()}")
        
        status_visible = bool(self._status_window and self._status_window.isVisible())
        self._set_button_checked(self._status_window_button, status_visible)
        _LOGGER.debug(f"[SYNC] Status: window={status_visible}, button={self._status_window_button.isChecked()}")

    @QtCore.Slot(bool)
    def _on_hotkeys_toggled(self, enabled: bool) -> None:
        if enabled:
            self._hotkeys_user_enabled = True
            if not self._start_hotkeys_monitor():
                self._hotkeys_user_enabled = False
                self._set_hotkeys_button_state(False)
                if self._hotkey_manager and self._hotkey_manager.permission_missing:
                    self._show_input_monitoring_hint()
                self._show_transient_message(
                    "Skróty globalne niedostępne – sprawdź uprawnienia",
                    3000,
                )
            else:
                self._show_transient_message("Skróty globalne włączone", 2000)
        else:
            self._hotkeys_user_enabled = False
            self._stop_hotkeys_monitor()
            self._show_transient_message("Skróty globalne wyłączone", 2000)

    def _show_input_monitoring_hint(self) -> None:
        """Display instructions for enabling Input Monitoring/Accessibility permissions."""
        if self._input_monitoring_prompt_shown:
            return
        self._input_monitoring_prompt_shown = True
        instructions = (
            "Globalne skróty klawiaturowe wymagają dostępu do \"Monitorowania danych wejściowych\" "
            "oraz sekcji \"Ułatwienia dostępu\" w ustawieniach prywatności macOS.\n\n"
            "1. Otwórz Ustawienia systemowe → Prywatność i bezpieczeństwo.\n"
            "2. W kategoriach Monitorowanie danych wejściowych oraz Ułatwienia dostępu dodaj \"MarkerAnalysisTool\" "
            "i zaznacz pozwolenie.\n"
            "3. Uruchom ponownie aplikację, aby aktywować skróty Cmd+Alt+Ctrl+F oraz strzałki." )
        msg_box = QtWidgets.QMessageBox(self)
        msg_box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        msg_box.setWindowTitle("Włącz globalne skróty")
        msg_box.setText(instructions)
        open_button = msg_box.addButton("Otwórz ustawienia", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        msg_box.addButton("Zamknij", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        msg_box.exec()
        if msg_box.clickedButton() is open_button:
            for url in (
                "x-apple.systempreferences:com.apple.preference.security?Privacy_InputMonitoring",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            ):
                try:
                    subprocess.run(["open", url], check=False)
                except Exception as exc:  # pragma: no cover - macOS specific
                    _LOGGER.warning("Nie udało się otworzyć ustawień %s: %s", url, exc)
        if self._status:
            self._status.showMessage(
                "Dodaj MarkerAnalysisTool do Monitorowania danych wejściowych i Accessibility, a następnie zrestartuj aplikację",
                8000,
            )

    def _open_system_permissions(self) -> None:
        """Open macOS System Preferences to grant Input Monitoring and Accessibility permissions."""
        urls = [
            "x-apple.systempreferences:com.apple.preference.security?Privacy_InputMonitoring",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        ]
        for url in urls:
            try:
                subprocess.run(["open", url], check=False)
            except Exception as exc:
                _LOGGER.warning("Nie udało się otworzyć ustawień %s: %s", url, exc)
        
        self._show_transient_message(
            "Otwarto ustawienia systemowe. Dodaj aplikację do listy i zrestartuj.", 
            5000
        )

    def _ensure_toast_label(self) -> QtWidgets.QLabel:
        if self._toast_label is None:
            label = QtWidgets.QLabel()
            label.setWindowFlags(
                QtCore.Qt.WindowType.ToolTip
                | QtCore.Qt.WindowType.FramelessWindowHint
            )
            label.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating)
            label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            label.setStyleSheet(
                "background-color: rgba(20, 20, 20, 220);"
                "color: white;"
                "padding: 6px 14px;"
                "border-radius: 12px;"
                "font-size: 12pt;"
                "font-weight: 600;"
            )
            self._toast_label = label
        return self._toast_label

    def _hide_toast_message(self) -> None:
        if self._toast_label:
            self._toast_label.hide()

    def _get_protools_screen(self) -> 'QtGui.QScreen | None':
        """Return the screen that most likely contains the Pro Tools window.

        Strategy: if there is more than one screen, return the first screen that is
        *not* the screen our own main window lives on — in a typical 2-monitor foley
        studio setup that is exactly where Pro Tools is.  Falls back to the primary
        screen when only one monitor is connected.
        """
        all_screens = QtGui.QGuiApplication.screens()
        if not all_screens:
            return None
        if len(all_screens) == 1:
            return all_screens[0]
        my_screen = self.screen()
        for s in all_screens:
            if s is not my_screen:
                return s
        return my_screen or all_screens[0]

    def _show_transient_message(self, text: str, duration_ms: int = 1500) -> None:
        if not text:
            return
        if not self.isVisible() and self._tray_icon and self._tray_icon.isVisible():
            try:
                self._tray_icon.showMessage("Marker Pilot", text, QtWidgets.QSystemTrayIcon.MessageIcon.Information, duration_ms)
            except Exception:
                pass
            return

        if self._status and self.isVisible():
            self._status.showMessage(text, duration_ms)

        self._suppress_main_window_activation(duration_ms)

        label = self._ensure_toast_label()
        label.setText(text)
        label.adjustSize()
        # Show toast on the Pro Tools screen (not our own window's screen)
        screen = self._get_protools_screen()
        if screen is None:
            screen = QtGui.QGuiApplication.primaryScreen()
        if screen is not None:
            geometry = screen.availableGeometry()
            x = geometry.center().x() - label.width() // 2
            y = geometry.top() + 80
        else:
            geometry = self.geometry()
            x = geometry.center().x() - label.width() // 2
            y = geometry.top() + 40
        label.move(int(x), int(y))
        label.show()
        self._toast_timer.start(max(500, duration_ms))

    def _set_online_state(self, online: bool, reason: str | None = None) -> None:
        if online == self._is_online:
            return
        previous_state = self._is_online
        self._is_online = online
        if online:
            self._stop_reconnect_timer()
            self._status_label.setText("● ONLINE")
            self._status_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
        else:
            self._start_reconnect_timer()
            self._status_label.setText("● OFFLINE")
            self._status_label.setStyleSheet("color: #FF5252; font-weight: bold;")
            if previous_state:
                if reason:
                    _LOGGER.info("Pro Tools offline: %s", reason)
                else:
                    _LOGGER.info("Pro Tools offline (brak szczegółów)")

    def _is_connection_error(self, message: str | None) -> bool:
        if not message:
            return False
        lowered = message.lower()
        keywords = (
            "registerconnection",
            "connection refused",
            "failed to connect",
            "no open session",
            "request refused",
            "hostready",
        )
        return any(keyword in lowered for keyword in keywords)

    def _is_missing_marker_error(self, message: str | None) -> bool:
        if not message:
            return False
        lowered = message.lower()
        return "does not exist" in lowered or "not found" in lowered

    def _start_reconnect_timer(self) -> None:
        if not self._reconnect_timer.isActive():
            self._reconnect_timer.start()

    def _stop_reconnect_timer(self) -> None:
        if self._reconnect_timer.isActive():
            self._reconnect_timer.stop()

    def _attempt_reconnect(self) -> None:
        if self._is_online or self._reconnect_in_progress:
            return
        self._reconnect_in_progress = True

        def worker() -> None:
            try:
                self._ptsl_client.connect()
                self._ptsl_client.host_ready_check()
                session_id = self._ptsl_client.register_connection()
                self.reconnect_finished.emit(True, session_id or "")
            except Exception as exc:  # pragma: no cover - relies on external app
                self.reconnect_finished.emit(False, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    @QtCore.Slot(bool, str)
    def _on_reconnect_finished(self, success: bool, info: str) -> None:
        self._reconnect_in_progress = False
        if success:
            self._stop_reconnect_timer()
            # Force full UI re-render after reconnect – the session may have changed.
            # Reset cached signature so new markers are never silently skipped.
            self._last_filtered_signature = None
            # If a range filter is active it almost certainly belongs to the old session;
            # reset it so the new session's markers are not all filtered out.
            if self._range_start_samples is not None or self._range_end_samples is not None:
                _LOGGER.info("Session reconnect: clearing range filter (may belong to old session)")
                self._range_start_samples = None
                self._range_end_samples = None
                self._range_start_input.clear()
                self._range_end_input.clear()
            self._set_online_state(True)
            self.refresh_markers()
        else:
            _LOGGER.debug("Reconnect attempt failed: %s", info)

    def _setup_system_tray(self) -> None:
        """Setup system tray icon with menu to show/hide main window."""
        if not QtWidgets.QSystemTrayIcon.isSystemTrayAvailable():
            _LOGGER.warning("System tray not available")
            return
        
        self._tray_icon = QtWidgets.QSystemTrayIcon(self)
        
        # Try to set icon (if available)
        icon = self.windowIcon()
        if not icon.isNull():
            self._tray_icon.setIcon(icon)
        else:
            # Use a default icon if app icon not available
            self._tray_icon.setIcon(self.style().standardIcon(QtWidgets.QStyle.StandardPixmap.SP_ComputerIcon))
        
        # Create tray menu
        tray_menu = QtWidgets.QMenu()
        
        show_action = tray_menu.addAction("Pokaż okno główne")
        show_action.triggered.connect(self._show_main_window)
        
        settings_action = tray_menu.addAction("⚙️ Ustawienia...")
        settings_action.triggered.connect(self._show_settings_dialog)
        
        permissions_action = tray_menu.addAction("🔐 Uprawnienia systemowe...")
        permissions_action.triggered.connect(self._open_system_permissions)
        
        tray_menu.addSeparator()
        
        quit_action = tray_menu.addAction("Zakończ")
        quit_action.triggered.connect(self._quit_application)
        
        self._tray_icon.setContextMenu(tray_menu)
        self._tray_icon.activated.connect(self._on_tray_activated)
        self._tray_icon.show()
        
        _LOGGER.info("System tray icon created")
    
    @QtCore.Slot(QtCore.QPoint)
    def _show_overlay_context_menu(self, pos: QtCore.QPoint) -> None:
        """Show context menu for overlay button."""
        if not self._overlay:
            return
        
        # Create a dummy event to reuse the overlay's context menu logic
        # Or better, just manually trigger the same logic
        menu = QtWidgets.QMenu(self)
        toggle_rate_action = menu.addAction("Pokaż prędkość")
        toggle_rate_action.setCheckable(True)
        # Access private attribute directly since we are in the same package/friend class logic
        toggle_rate_action.setChecked(self._overlay._show_rate)
        toggle_rate_action.triggered.connect(self._overlay._toggle_rate)
        
        menu.exec(self._toggle_overlay.mapToGlobal(pos))

    @QtCore.Slot(QtCore.QPoint)
    def _show_marker_info_context_menu(self, pos: QtCore.QPoint) -> None:
        """Show context menu for marker info button."""
        if not self._marker_info_window:
            # Create it if it doesn't exist yet so we can configure it
            self._marker_info_window = MarkerInfoWindow(self._ptsl_client, self._command_error_type, self)
            self._marker_info_window.window_closed.connect(self._on_marker_info_window_closed)
        
        menu = QtWidgets.QMenu(self)
        layout_action = menu.addAction("Układ poziomy (wszystkie markery)")
        layout_action.setCheckable(True)
        layout_action.setChecked(self._marker_info_window._horizontal_layout)
        layout_action.triggered.connect(self._marker_info_window._toggle_layout)
        
        menu.exec(self._marker_info_button.mapToGlobal(pos))

    @QtCore.Slot(QtCore.QPoint)
    def _show_categories_context_menu(self, pos: QtCore.QPoint) -> None:
        """Show context menu for categories button."""
        if not self._categories_window:
            self._categories_window = TopCategoriesWindow(self)
            self._categories_window.window_closed.connect(self._on_categories_window_closed)
            
        menu = QtWidgets.QMenu(self)
        layout_action = menu.addAction("Układ poziomy")
        layout_action.setCheckable(True)
        layout_action.setChecked(self._categories_window._horizontal_layout)
        layout_action.triggered.connect(self._categories_window._toggle_layout)
        
        menu.exec(self._categories_button.mapToGlobal(pos))

    @QtCore.Slot()
    def _show_main_window(self) -> None:
        """Show and activate the main window."""
        self._main_window_pinned = True
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, False)
        self.show()
        self.raise_()
        self.activateWindow()
    
    @QtCore.Slot()
    def _show_settings_dialog(self) -> None:
        """Show the settings dialog for configuring hotkeys, mega categories, and cue messages."""
        # Disable hotkeys while settings dialog is open
        if self._hotkey_manager:
            self._hotkey_manager.set_enabled(False)
        
        try:
            dialog = SettingsDialog(
                self._hotkey_settings, 
                self._mega_categories, 
                self._cue_messages,
                self
            )
            dialog.settings_changed.connect(self._on_settings_changed)
            dialog.cue_messages_changed.connect(self._on_cue_messages_changed)
            dialog.exec()
        finally:
            # Re-enable hotkeys after dialog closes
            if self._hotkey_manager:
                self._hotkey_manager.set_enabled(self._hotkeys_user_enabled)
    
    @QtCore.Slot(HotkeySettings)
    def _on_settings_changed(self, new_settings: HotkeySettings) -> None:
        """Handle settings change from settings dialog."""
        self._hotkey_settings = new_settings
        
        # Restart hotkey manager with new settings
        if self._hotkey_manager:
            was_running = self._hotkey_manager._running
            if was_running:
                self._hotkey_manager.stop()
            self._hotkey_manager.settings = new_settings
            if self._hotkeys_user_enabled:
                if was_running:
                    self._hotkey_manager.start()
                else:
                    self._start_hotkeys_monitor()
            else:
                self._set_hotkeys_button_state(False)
                self._hotkeys_running = False
        elif self._hotkeys_user_enabled:
            self._start_hotkeys_monitor()
        else:
            self._set_hotkeys_button_state(False)
        
        _LOGGER.info(f"Hotkey settings updated: {new_settings.search_markers.display_string()} (search), "
                    f"{new_settings.prev_marker.display_string()}/{new_settings.next_marker.display_string()} (navigation)")
    
    @QtCore.Slot(CueMessagesConfig)
    def _on_cue_messages_changed(self, new_config: CueMessagesConfig) -> None:
        """Handle cue messages config change from settings dialog."""
        self._cue_messages = new_config
        # Update hotkey manager with new cue config
        if self._hotkey_manager:
            self._hotkey_manager._cue_config = new_config
        _LOGGER.info("Cue messages config updated")
    
    @QtCore.Slot(str, int, str)
    def _on_cue_message_triggered(self, text: str, screen_index: int, color: str) -> None:
        """Handle cue message triggered - show overlay."""
        _LOGGER.info(f"Cue message triggered: '{text}' on screen {screen_index} with color {color}")
        
        # Create or reuse overlay
        if self._cue_overlay is None:
            self._cue_overlay = CueMessageOverlay()
        
        # Show the message (display for 1 second)
        self._cue_overlay.show_message(text, screen_index, 1000, color)
    
    @QtCore.Slot()
    def _on_tray_activated(self, reason: QtWidgets.QSystemTrayIcon.ActivationReason) -> None:
        """Handle tray icon activation (click)."""
        if reason == QtWidgets.QSystemTrayIcon.ActivationReason.DoubleClick:
            self._show_main_window()
    
    @QtCore.Slot()
    def _quit_application(self) -> None:
        """Quit the application properly."""
        QtWidgets.QApplication.instance().quit()

    # ------------------------------------------------------------------
    # Profile management
    # ------------------------------------------------------------------
    
    def _init_profile_combo(self) -> None:
        """Initialize the profile combo box with existing profiles."""
        self._profile_switching = True
        self._profile_combo.clear()
        
        for name in self._profile_manager.get_profile_names():
            self._profile_combo.addItem(name)
        
        # Set current profile
        current_name = self._profile_manager.active_profile_name
        index = self._profile_combo.findText(current_name)
        if index >= 0:
            self._profile_combo.setCurrentIndex(index)
        
        # Update delete button state
        self._update_delete_button_state()
        
        self._profile_switching = False
    
    def _update_delete_button_state(self) -> None:
        """Enable/disable delete button based on current profile."""
        current = self._profile_combo.currentText()
        # Cannot delete default profile
        self._delete_profile_btn.setEnabled(current != ProfileManager.DEFAULT_PROFILE_NAME)
    
    @QtCore.Slot(str)
    def _on_profile_changed(self, name: str) -> None:
        """Handle profile selection change."""
        if self._profile_switching or not name:
            return
        
        # Save current config to current profile before switching
        current_profile = self._profile_manager.active_profile
        self._profile_manager.save_current_config_to_profile(
            current_profile,
            self._hotkey_settings,
            self._mega_categories,
            self._cue_messages
        )
        
        # Switch to new profile
        if self._profile_manager.set_active_profile(name):
            self._load_profile_config(name)
        
        self._update_delete_button_state()
    
    def _load_profile_config(self, name: str) -> None:
        """Load configuration from a profile and apply it."""
        profile = self._profile_manager.active_profile
        
        # Copy profile config to main config location
        self._profile_manager.copy_profile_to_main_config(profile)
        
        # Reload configurations
        self._hotkey_settings = HotkeySettings.load()
        self._mega_categories = MegaCategoriesConfig()
        self._cue_messages = CueMessagesConfig.load()
        
        # Update hotkey manager
        if self._hotkey_manager:
            was_running = self._hotkey_manager._running
            if was_running:
                self._hotkey_manager.stop()
            self._hotkey_manager.settings = self._hotkey_settings
            self._hotkey_manager._cue_config = self._cue_messages
            if was_running:
                self._hotkey_manager.start()
        
        _LOGGER.info(f"Loaded profile: {name}")
        self._show_transient_message(f"Profil: {name}")
    
    @QtCore.Slot()
    def _add_profile(self) -> None:
        """Add a new profile."""
        name, ok = QtWidgets.QInputDialog.getText(
            self,
            "Nowy profil",
            "Nazwa profilu:",
            QtWidgets.QLineEdit.EchoMode.Normal,
            ""
        )
        
        if ok and name.strip():
            name = name.strip()
            profile = self._profile_manager.create_profile(name)
            if profile:
                # Copy current config to new profile
                self._profile_manager.save_current_config_to_profile(
                    profile,
                    self._hotkey_settings,
                    self._mega_categories,
                    self._cue_messages
                )
                
                # Update combo and switch to new profile
                self._profile_switching = True
                self._profile_combo.addItem(name)
                self._profile_combo.setCurrentText(name)
                self._profile_switching = False
                
                self._profile_manager.set_active_profile(name)
                self._update_delete_button_state()
                
                _LOGGER.info(f"Created new profile: {name}")
                self._show_transient_message(f"Utworzono profil: {name}")
            else:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Błąd",
                    f"Profil o nazwie '{name}' już istnieje lub nazwa jest nieprawidłowa."
                )
    
    @QtCore.Slot()
    def _delete_profile(self) -> None:
        """Delete the current profile."""
        name = self._profile_combo.currentText()
        
        if name == ProfileManager.DEFAULT_PROFILE_NAME:
            QtWidgets.QMessageBox.warning(
                self,
                "Nie można usunąć",
                "Nie można usunąć profilu domyślnego."
            )
            return
        
        reply = QtWidgets.QMessageBox.question(
            self,
            "Usuń profil",
            f"Czy na pewno chcesz usunąć profil '{name}'?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No
        )
        
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            if self._profile_manager.delete_profile(name):
                # Remove from combo
                index = self._profile_combo.findText(name)
                if index >= 0:
                    self._profile_switching = True
                    self._profile_combo.removeItem(index)
                    self._profile_switching = False
                
                # Switch to default profile
                self._profile_switching = True
                default_index = self._profile_combo.findText(ProfileManager.DEFAULT_PROFILE_NAME)
                if default_index >= 0:
                    self._profile_combo.setCurrentIndex(default_index)
                self._profile_switching = False
                
                self._load_profile_config(ProfileManager.DEFAULT_PROFILE_NAME)
                self._update_delete_button_state()
                
                _LOGGER.info(f"Deleted profile: {name}")
                self._show_transient_message(f"Usunięto profil: {name}")

    # ------------------------------------------------------------------
    # Data and clipboard actions
    # ------------------------------------------------------------------

    @QtCore.Slot()
    def refresh_markers(self) -> None:
        self._status.showMessage("Odświeżanie markerów...", 2000)
        self._request_markers_refresh()

    @QtCore.Slot()
    def copy_report(self) -> None:
        if not self._last_result:
            return
        clipboard = QtGui.QGuiApplication.clipboard()
        clipboard.setText(self._last_result.report_text)
        self._status.showMessage("Raport skopiowano do schowka", 4000)

    @QtCore.Slot()
    def _rebuild_analysis_for_threshold(self) -> None:
        if not self._cached_markers:
            self._result_view.setPlainText("Brak danych markerów do analizy.")
            self._copy_button.setEnabled(False)
            self._last_result = None
            self._update_overlay(0)
            return

        try:
            # Thresholding removed at user request, using default (0)
            result = build_analysis(self._cached_markers, min_occurrences=0)
        except ValueError as exc:
            self._result_view.setPlainText(str(exc))
            self._copy_button.setEnabled(False)
            self._last_result = None
            self._update_overlay(len(self._cached_markers))
            return

        self._last_result = result
        
        # Add mega category suggestions to report with detailed marker breakdown
        suggestions = self._mega_categories.get_suggestions_with_details(self._cached_markers, min_count=5)
        if suggestions:
            suggestions_text = "\n\n" + "="*60 + "\n"
            suggestions_text += "PROPOZYCJE DO ZAGRANIA RAZEM:\n"
            suggestions_text += "="*60 + "\n"
            for category_name, total_count, marker_counts in suggestions:
                suggestions_text += f"• {category_name}: {total_count} markerów\n"
                
                # Sort markers by count (descending) and then alphabetically
                sorted_markers = sorted(marker_counts.items(), key=lambda x: (-x[1], x[0]))
                
                # Show all markers with their counts
                for marker_name, count in sorted_markers:
                    suggestions_text += f"  ├─ {marker_name} → {count}x\n"
                
                suggestions_text += "\n"
            
            report_with_suggestions = result.report_text + suggestions_text
        else:
            report_with_suggestions = result.report_text
        
        # Save current scroll position
        scrollbar = self._result_view.verticalScrollBar()
        old_scroll_value = scrollbar.value()
        
        self._result_view.setPlainText(report_with_suggestions)
        self._copy_button.setEnabled(True)
        
        # Restore scroll position
        scrollbar.setValue(old_scroll_value)

        total_markers = len(self._cached_markers)
        self._status.showMessage(
            f"Analiza zaktualizowana. {total_markers} markerów, {result.category_count} kategorii.",
            6000,
        )

        self._update_overlay(total_markers)
        self._update_categories_window()
        self._update_categories_list()

    def _collect_clip_name_index(self) -> set[str]:
        names: set[str] = set()
        try:
            clips = self._ptsl_client.get_clip_list()
        except self._command_error_type as exc:
            _LOGGER.warning("Nie udało się pobrać listy klipów: %s", exc)
            return names
        except Exception as exc:  # pragma: no cover - unexpected issues
            _LOGGER.warning("Nieoczekiwany błąd przy pobieraniu klipów: %s", exc)
            return names

        for clip in clips:
            full_name = getattr(clip, "full_name", None)
            root_name = getattr(clip, "root_name", None)
            if isinstance(full_name, str) and full_name.strip():
                names.add(full_name.strip().lower())
                parts = full_name.rsplit(".", 1)
                if len(parts) == 2 and parts[0].strip():
                    names.add(parts[0].strip().lower())
            if isinstance(root_name, str) and root_name.strip():
                names.add(root_name.strip().lower())

        if names:
            sample = list(sorted(names))[:5]
            _LOGGER.info("Przykładowe nazwy klipów: %s", sample)

        return names

    def _update_overlay(self, count: int) -> None:
        self._overlay.set_marker_count(count)
        self._overlay.set_transparency(self._overlay_opacity)
        if self._toggle_overlay.isChecked():
            if not self._overlay.isVisible():
                self._overlay.show()
                self._overlay.raise_()  # Only raise when first showing

    @QtCore.Slot(bool)
    def _on_overlay_toggled(self, checked: bool) -> None:
        _LOGGER.debug(f"[TOGGLE] Licznik toggled: checked={checked}")
        if checked:
            if self._cached_markers:
                self._overlay.set_marker_count(len(self._cached_markers))
            self._overlay.show()
            self._overlay.raise_()
            self._start_flash_blink(self._overlay, self._overlay_opacity)
            _LOGGER.debug(f"[TOGGLE] Licznik shown with flash, visible={self._overlay.isVisible()}")
        else:
            self._stop_flash_blink(self._overlay, self._overlay_opacity)
            self._overlay.hide()
            _LOGGER.debug(f"[TOGGLE] Licznik hidden, visible={self._overlay.isVisible()}")
        self._sync_window_button_states()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        # Just hide the window instead of closing - allows it to be shown again
        self._main_window_pinned = False
        event.ignore()
        self.hide()
        
        # Hide overlay and update button state
        if self._overlay.isVisible():
            self._overlay.hide()
        
        # Hide marker info window and update button state
        if self._marker_info_window and self._marker_info_window.isVisible():
            self._marker_info_window.hide()
        
        # Hide categories window and update button state
        if self._categories_window and self._categories_window.isVisible():
            self._categories_window.hide()
        
        # Hide status window and update button state
        if self._status_window and self._status_window.isVisible():
            self._status_window.hide()

        self._sync_window_button_states()
    
    def cleanup(self) -> None:
        """Clean up resources when application is really quitting."""
        # Save window visibility states
        self._save_window_states()
        
        # Close MIDI output
        self._send_midi_note_off()
        self._close_midi_output()
        
        # Stop PTSL worker thread
        if hasattr(self, '_ptsl_worker') and self._ptsl_worker:
            self._ptsl_worker.stop()
        if hasattr(self, '_ptsl_thread') and self._ptsl_thread.isRunning():
            self._ptsl_thread.quit()
            self._ptsl_thread.wait(1000)
        
        if self._auto_refresh_timer:
            self._auto_refresh_timer.stop()
        if self._transport_timer:
            self._transport_timer.stop()
        if self._reconnect_timer.isActive():
            self._reconnect_timer.stop()
        # Stop global hotkey monitoring
        self._stop_hotkeys_monitor()
        if self._overlay.isVisible():
            self._overlay.close()
        if self._marker_info_window and self._marker_info_window.isVisible():
            self._marker_info_window.close()
        if self._categories_window and self._categories_window.isVisible():
            self._categories_window.close()
        if self._status_window and self._status_window.isVisible():
            self._status_window.close()
        if self._planner_window and self._planner_window.isVisible():
            self._planner_window.close()
        if self._planner_info_overlay and self._planner_info_overlay.isVisible():
            self._planner_info_overlay.close()

    def _save_window_states(self) -> None:
        """Save visibility and button states for all overlay windows."""
        settings = QtCore.QSettings("MarkerAnalysisTool", "WindowStates")
        settings.setValue("overlay_visible", self._overlay.isVisible())
        settings.setValue("marker_info_visible", self._marker_info_window.isVisible() if self._marker_info_window else False)
        settings.setValue("categories_visible", self._categories_window.isVisible() if self._categories_window else False)
        settings.setValue("status_visible", self._status_window.isVisible() if self._status_window else False)
        settings.setValue("planner_info_visible", self._planner_info_overlay.isVisible() if self._planner_info_overlay else False)
        settings.setValue("opacity", int(self._overlay_opacity * 100))
        settings.setValue("midi_on_rec", self._midi_on_rec_checkbox.isChecked())
        _LOGGER.debug("Window states saved")

    def _restore_window_states(self) -> None:
        """Restore visibility and button states for all overlay windows."""
        settings = QtCore.QSettings("MarkerAnalysisTool", "WindowStates")
        
        # Restore opacity first
        opacity = settings.value("opacity", 80, type=int)
        self._overlay_opacity = opacity / 100.0
        self._opacity_slider.setValue(opacity)
        self._opacity_value_label.setText(f"{opacity}%")
        
        # Restore window visibility states
        if settings.value("overlay_visible", False, type=bool):
            self._toggle_overlay.setChecked(True)
        
        if settings.value("marker_info_visible", False, type=bool):
            self._marker_info_button.setChecked(True)
            
        if settings.value("categories_visible", False, type=bool):
            self._categories_button.setChecked(True)
            
        if settings.value("status_visible", False, type=bool):
            self._status_window_button.setChecked(True)
        
        if settings.value("planner_info_visible", False, type=bool):
            self._planner_info_button.setChecked(True)
        
        # Restore MIDI checkbox state
        if settings.value("midi_on_rec", False, type=bool):
            self._midi_on_rec_checkbox.setChecked(True)
            
        _LOGGER.debug("Window states restored")

    # ------------------------------------------------------------------
    # Background worker methods (non-blocking PTSL calls)
    # ------------------------------------------------------------------
    
    @QtCore.Slot()
    def _request_markers_refresh(self) -> None:
        """Request markers refresh in background thread."""
        # Emit signal to worker thread
        self._ptsl_worker.request_markers.emit()
    
    @QtCore.Slot()
    def _request_transport_check(self) -> None:
        """Request transport state check in background thread."""
        status_visible = self._status_window.isVisible() if self._status_window else False
        marker_info_visible = self._marker_info_window.isVisible() if self._marker_info_window else False
        needs_transport = status_visible or self._midi_send_on_rec or marker_info_visible
        
        if not self._is_online or not needs_transport:
            return
        
        self._ptsl_worker.request_transport.emit()

        # Timeline polling – only when marker info window is visible
        if marker_info_visible or self._is_online:
            now = QtCore.QTime.currentTime().msecsSinceStartOfDay()
            if (now - self._last_timeline_request_ms) >= self._timeline_poll_interval_ms:
                self._last_timeline_request_ms = now
                self._ptsl_worker.request_timeline.emit()

    def _on_ignore_h_changed(self, state: int) -> None:
        self._ignore_h_markers = bool(state)
        self._last_filtered_signature = None
        self._overlay.reset_history()
        self._apply_range_filter_and_update()

    def _convert_tc_to_samples(self, tc_value: str) -> int | None:
        if not tc_value:
            return None
        try:
            location = TimelineLocation(location=tc_value, time_type="TLType_TimeCode")
            converted = self._ptsl_client.get_time_as_type(location, "TLType_Samples")
            return int(converted.location)
        except Exception as exc:
            _LOGGER.warning("Nie udało się przeliczyć TC '%s': %s", tc_value, exc)
            return None

    def _convert_samples_to_tc(self, samples_value: int) -> str | None:
        try:
            location = TimelineLocation(location=str(samples_value), time_type="TLType_Samples")
            converted = self._ptsl_client.get_time_as_type(location, "TLType_TimeCode")
            return converted.location
        except Exception as exc:
            _LOGGER.warning("Nie udało się przeliczyć Samples '%s' na TC: %s", samples_value, exc)
            return None

    def _apply_range_from_inputs(self) -> None:
        start_tc = self._range_start_input.text().strip()
        end_tc = self._range_end_input.text().strip()

        if not start_tc and not end_tc:
            self._range_start_samples = None
            self._range_end_samples = None
            self._apply_range_filter_and_update()
            return

        start_samples = self._convert_tc_to_samples(start_tc) if start_tc else None
        end_samples = self._convert_tc_to_samples(end_tc) if end_tc else None

        if start_tc and start_samples is None:
            self._show_transient_message("Błędny TC start", 2000)
            return
        if end_tc and end_samples is None:
            self._show_transient_message("Błędny TC koniec", 2000)
            return

        # Normalize missing edges
        if start_samples is None:
            start_samples = 0
        if end_samples is None:
            end_samples = start_samples

        if start_samples > end_samples:
            start_samples, end_samples = end_samples, start_samples

        self._range_start_samples = start_samples
        self._range_end_samples = end_samples
        self._apply_range_filter_and_update()

    def _load_range_from_selection(self) -> None:
        if not self._is_online:
            self._show_transient_message("Brak połączenia z Pro Tools", 2000)
            return
        self._range_request_pending = True
        self._ptsl_worker.request_timeline.emit()

    def _reset_range_filter(self) -> None:
        self._range_request_pending = False
        self._range_start_samples = None
        self._range_end_samples = None
        self._range_start_input.clear()
        self._range_end_input.clear()
        self._apply_range_filter_and_update()

    def _set_range_from_samples(self, start_samples: int, end_samples: int) -> None:
        if start_samples > end_samples:
            start_samples, end_samples = end_samples, start_samples

        self._range_start_samples = start_samples
        self._range_end_samples = end_samples

        start_tc = self._convert_samples_to_tc(start_samples)
        end_tc = self._convert_samples_to_tc(end_samples)
        if start_tc:
            self._range_start_input.setText(start_tc)
        if end_tc:
            self._range_end_input.setText(end_tc)

        self._apply_range_filter_and_update()

    def _apply_range_filter_and_update(self) -> None:
        raw_markers = self._raw_markers
        # NOTE: do NOT bail out early when raw_markers is empty.
        # If we return here, _cached_markers keeps stale data from the previous
        # session and the UI never shows "no markers" when the new session is empty.

        filtered_markers = [
            marker
            for marker in raw_markers
            if is_marker_location(marker)
        ]

        # Ignore "H" markers if checkbox is checked
        if self._ignore_h_markers:
            filtered_markers = [
                m for m in filtered_markers
                if not re.search(r"(^|[^0-9a-zA-Z])h([^0-9a-zA-Z]|$)", getattr(m, "name", "").lower())
            ]

        if self._range_start_samples is not None and self._range_end_samples is not None:
            start_s = self._range_start_samples
            end_s = self._range_end_samples

            def get_start_time(marker: Any) -> int | None:
                try:
                    start = getattr(marker, "start_time", None)
                    return int(start) if start is not None else None
                except (ValueError, TypeError):
                    return None

            filtered_markers = [
                marker
                for marker in filtered_markers
                if (s := get_start_time(marker)) is not None and start_s <= s <= end_s
            ]

        signature = self._compute_markers_signature(filtered_markers)
        self._cached_markers = filtered_markers

        if signature == self._last_filtered_signature:
            return

        self._last_filtered_signature = signature

        self._rebuild_analysis_for_threshold()
        self._update_marker_info_window()
        self._update_categories_window()
        self._refresh_planner_info_overlay()

        if self._range_start_samples is not None and self._range_end_samples is not None:
            self._status.showMessage(f"Wczytano {len(filtered_markers)} markerów w zakresie", 4000)
    
    @QtCore.Slot(list)
    def _on_markers_fetched(self, raw_markers: list) -> None:
        """Handle markers fetched from background thread."""
        self._consecutive_marker_errors = 0  # reset on success
        self._set_online_state(True)
        
        type_counter: dict[tuple[Any, Any], int] = {}
        for marker in raw_markers:
            key = (getattr(marker, "time_properties", None), getattr(marker, "reference", None))
            type_counter[key] = type_counter.get(key, 0) + 1

        if type_counter:
            summary = ", ".join(
                f"tp={key[0]!r}/ref={key[1]!r}: {count}"
                for key, count in sorted(type_counter.items(), key=lambda item: item[1], reverse=True)
            )
            _LOGGER.debug("Typy MemoryLocation: %s", summary)

        # Cache raw markers and apply filters (type + optional range)
        new_count = len(raw_markers)
        if (
            self._prev_raw_marker_count > 0
            and new_count > self._prev_raw_marker_count + max(20, int(self._prev_raw_marker_count * 0.30))
        ):
            _LOGGER.info(
                "[RATE] Session change detected: marker count jumped %d \u2192 %d. Resetting rate history.",
                self._prev_raw_marker_count, new_count,
            )
            if self._overlay:
                self._overlay.reset_history()
        self._prev_raw_marker_count = new_count
        self._raw_markers = list(raw_markers)

        base_filtered = [
            marker
            for marker in raw_markers
            if is_marker_location(marker)
        ]
        skipped = len(raw_markers) - len(base_filtered)

        self._apply_range_filter_and_update()

        # --- Proactive sync of _filtered_markers (search results) ---
        # After every refresh, remove from the active search list any markers whose
        # number is no longer present in Pro Tools.  This means navigation never
        # needs to "discover" missing markers via slow select_memory_location calls.
        if self._filtered_markers:
            live_numbers: set[int] = {
                getattr(m, "number", None)
                for m in raw_markers
            }

            # Remember which marker the user is "currently at" (by number, not index)
            # so that after removal we can restore a correct index.
            _orig_index = self._current_search_index
            _current_number: int | None = None
            if 0 <= _orig_index < len(self._filtered_markers):
                _current_number = getattr(
                    self._filtered_markers[_orig_index], "number", None
                )

            # Build the new filtered list (remove deleted markers)
            _old_filtered = self._filtered_markers
            new_filtered = [
                m for m in _old_filtered
                if getattr(m, "number", None) in live_numbers
            ]
            removed = len(_old_filtered) - len(new_filtered)

            if removed:
                _LOGGER.info("[SYNC] Removed %d deleted marker(s) from search results "
                             "(%d remaining)", removed, len(new_filtered))

                def _marker_pl(n: int) -> str:
                    if n == 1:
                        return "marker"
                    if 2 <= n <= 4:
                        return "markery"
                    return "markerów"

                if new_filtered:
                    # --- Smart index update ---
                    # 1. If the current marker still exists, point to it in the new list.
                    new_idx = next(
                        (i for i, m in enumerate(new_filtered)
                         if getattr(m, "number", None) == _current_number),
                        None,
                    )
                    if new_idx is not None:
                        # Marker survived — keep pointing at it.
                        self._current_search_index = new_idx
                    else:
                        # Current marker was deleted.
                        # Count how many markers *before* the original index survived.
                        # Setting index to (survivors_before − 1) means pressing →
                        # will naturally land on the first survivor after the gap.
                        # When survivors_before == 0 this gives −1, and
                        # go_to_next_marker computes (−1+1)%total == 0 (no wrap msg).
                        survivors_before = sum(
                            1 for m in _old_filtered[:_orig_index]
                            if getattr(m, "number", None) in live_numbers
                        )
                        self._current_search_index = survivors_before - 1

                    # --- Update planner step boundaries ---
                    if self._planner_step_boundaries:
                        _removed_set: set[int | None] = {
                            getattr(m, "number", None)
                            for m in _old_filtered
                            if getattr(m, "number", None) not in live_numbers
                        }
                        new_boundaries: list[int] = []
                        seen_bounds: set[int] = set()
                        for _b in self._planner_step_boundaries:
                            # How many removed entries had index < _b in the old list?
                            _removed_before = sum(
                                1 for i, m in enumerate(_old_filtered)
                                if i < _b
                                and getattr(m, "number", None) in _removed_set
                            )
                            new_b = _b - _removed_before
                            # Keep only unique, in-range boundaries.
                            if new_b not in seen_bounds and new_b < len(new_filtered):
                                seen_bounds.add(new_b)
                                new_boundaries.append(new_b)
                        self._planner_step_boundaries = new_boundaries

                    self._status.showMessage(
                        f"⚠️ Usunięto {removed} {_marker_pl(removed)} "
                        f"z listy — zostało {len(new_filtered)}",
                        4000,
                    )
                else:
                    self._current_search_index = -1
                    self._planner_step_boundaries = []
                    self._status.showMessage(
                        f"⚠️ Wszystkie {removed} {_marker_pl(removed)} "
                        f"z wyszukiwania usunięte z Pro Tools — wyszukaj ponownie",
                        5000,
                    )

                self._filtered_markers = new_filtered
                # Wrap-pending state is no longer valid after the list changed.
                self._nav_wrap_pending = False
                _sync_showed_message = True
            else:
                _sync_showed_message = False
        else:
            _sync_showed_message = False
        # --- end sync ---

        if self._cached_markers:
            message = f"Wczytano {len(self._cached_markers)} markerów"
            if skipped:
                message += f" (pominięto {skipped} innych lokalizacji)"
            if self._range_start_samples is not None and self._range_end_samples is not None:
                message += " | zakres aktywny"
        else:
            message = "Brak markerów typu 'Marker' do analizy."

        if not _sync_showed_message:
            self._status.showMessage(message, 5000)
    
    @QtCore.Slot(str)
    def _on_markers_error(self, error_msg: str) -> None:
        """Handle markers fetch error from background thread."""
        self._consecutive_marker_errors += 1
        _LOGGER.warning("[#%d] Nie udało się pobrać markerów: %s",
                        self._consecutive_marker_errors, error_msg)
        # Tolerate up to 3 consecutive errors before going offline.
        # Pro Tools takes 2-5 calls (~1-2.5s) to stabilise when changing sessions,
        # so we don't want to flip offline→reconnect for every brief hiccup.
        # After 4+ consecutive errors we assume the connection is truly lost.
        if self._consecutive_marker_errors >= 4 or self._is_connection_error(error_msg):
            _LOGGER.warning("Going offline after %d consecutive marker errors",
                            self._consecutive_marker_errors)
            self._consecutive_marker_errors = 0
            self._set_online_state(False, error_msg)
            self._start_reconnect_timer()
        else:
            _LOGGER.debug("Transient marker error (%d/4) – will retry on next cycle",
                          self._consecutive_marker_errors)
    
    @QtCore.Slot(dict)
    def _on_timeline_fetched(self, timeline: dict) -> None:
        """Handle timeline selection fetched from background thread."""
        # Log full timeline response for debugging
        _LOGGER.debug(f"[TIMELINE] Full response: {timeline}")
        
        in_time = timeline.get("in_time", "0")
        if in_time:
            try:
                self._current_playhead_position = int(in_time)
                _LOGGER.debug(f"Cursor position: {self._current_playhead_position} samples")
                if self._marker_info_window and self._marker_info_window.isVisible():
                    self._update_marker_info_window()
            except (ValueError, TypeError):
                pass

        if self._range_request_pending:
            self._range_request_pending = False
            try:
                start_samples = int(timeline.get("in_time", "0"))
                end_samples = int(timeline.get("out_time", "0"))
                self._set_range_from_samples(start_samples, end_samples)
            except (ValueError, TypeError):
                self._show_transient_message("Nie udało się wczytać zakresu", 2000)
        
        # Extract preroll info for status window
        pre_roll_enabled = timeline.get("pre_roll_enabled", False)
        _LOGGER.debug(f"[TIMELINE] pre_roll_enabled={pre_roll_enabled} raw={timeline.get('pre_roll_enabled')}")
        if pre_roll_enabled is True or str(pre_roll_enabled).upper() in ("TRUE", "TB_TRUE"):
            try:
                pre_roll_start = int(timeline.get("pre_roll_start_time", "0"))
                in_time_val = int(timeline.get("in_time", "0"))
                # Preroll duration = difference between in_time (where recording starts) 
                # and pre_roll_start_time (where playback begins for preroll)
                # This gives us the actual preroll time set in Pro Tools
                preroll_samples = abs(in_time_val - pre_roll_start)
                _LOGGER.debug(f"[TIMELINE] pre_roll_start={pre_roll_start} in_time={in_time_val} preroll_samples={preroll_samples}")
                if preroll_samples > 0 and self._session_sample_rate > 0:
                    preroll_ms = int((preroll_samples / self._session_sample_rate) * 1000)
                    # Only update if we get a reasonable value (100ms to 30s)
                    if 100 <= preroll_ms <= 30000:
                        if preroll_ms != self._preroll_duration:
                            self._preroll_duration = preroll_ms
                            _LOGGER.info(f"[PREROLL] Updated duration: {self._preroll_duration}ms ({preroll_samples} samples @ {self._session_sample_rate}Hz)")
                    else:
                        _LOGGER.debug(f"[PREROLL] Calculated duration {preroll_ms}ms outside reasonable range, keeping {self._preroll_duration}ms")
            except (ValueError, TypeError) as e:
                _LOGGER.debug(f"[TIMELINE] Error parsing preroll: {e}")

    def _refresh_playhead_position(self) -> None:
        """Refresh cached playhead position directly from Pro Tools timeline."""
        if not self._ptsl_client:
            return
        try:
            timeline = self._ptsl_client.get_timeline_selection()
            in_time = timeline.get("in_time", "0")
            self._current_playhead_position = int(in_time)
            _LOGGER.debug(f"[TIMELINE] Refreshed playhead: {self._current_playhead_position} samples")
        except Exception as exc:
            _LOGGER.debug(f"[TIMELINE] Could not refresh playhead: {exc}")
    
    @QtCore.Slot(str, str)
    def _on_navigate_done(self, result: str, marker_name: str) -> None:
        """Handle result of async SelectMemoryLocation from worker thread."""
        _LOGGER.debug("[PERF] _on_navigate_done: result=%s, marker=%s", result, marker_name)
        if result == "success":
            # Pro Tools activate runs in daemon thread – non-blocking
            self._activate_protools()
            skipped = self._pending_navigate_skipped
            total = len(self._filtered_markers)
            idx = self._current_search_index
            extra = f" | Pominięto {skipped} niedostępnych" if skipped else ""
            step_info = self._get_planner_step_info(idx) if self._filtered_markers else ""
            self._status.showMessage(
                f"[{idx + 1}/{total}] {marker_name}{step_info}{extra}",
                4000 if not skipped else 5000,
            )
            self._pending_navigate_skipped = 0
        elif result == "missing":
            _LOGGER.warning("Marker '%s' is missing – removing from filtered list", marker_name)
            self._show_transient_message("Marker usunięty, pomijam", 1500)
        else:
            _LOGGER.warning("navigate_done with error for marker '%s'", marker_name)
            if result == "connection_error":
                self._set_online_state(False, f"Navigation error for {marker_name}")
                self._start_reconnect_timer()

    @QtCore.Slot(str, bool)
    def _on_transport_fetched(self, transport_state: str, is_record_armed: bool) -> None:
        """Handle transport state fetched from background thread."""
        status_visible = self._status_window.isVisible() if self._status_window else False
        
        # Transport state logged only on change (see bottom of method)
        
        # Determine current simplified state
        # Pro Tools transport states: TS_TransportPlaying, TS_TransportRecording, 
        # TS_TransportPrimed, TS_TransportIsCueing, TS_TransportStopped, etc.
        current_state = "idle"
        is_recording = "Recording" in transport_state
        is_playing = "Playing" in transport_state
        preroll_markers = ("Primed", "Cueing", "Cued", "Preview")
        has_preroll_keyword = any(marker in transport_state for marker in preroll_markers)
        
        # Track actual PT recording state for preroll completion
        self._is_pt_recording = is_recording
        
        # Detect start of preroll: armed AND explicit preroll state (Cued, Primed, etc)
        # Do NOT start preroll based on "just started playing" - this causes false positives after pause
        # Preroll should only start when Pro Tools reports explicit preroll keywords
        # Continue preroll ONLY if:
        # - preroll is active AND
        # - (recording OR playing OR has preroll keyword) - meaning transport is still running
        is_transport_running = is_recording or is_playing or has_preroll_keyword
        continue_existing_preroll = self._preroll_active and is_transport_running
        # Only display preroll when record-armed AND explicit preroll keyword
        should_display_preroll = (is_record_armed and has_preroll_keyword) or continue_existing_preroll

        # PREROLL state only logged on transitions (below)
        
        if should_display_preroll:
            # Preroll is active - keep showing preroll bar even if recording already started
            # The timer will transition to recording state when animation completes
            current_state = "preroll"
            if not self._preroll_active:
                # Start new preroll animation (only when explicit preroll keyword detected)
                _LOGGER.info("[PREROLL] Starting preroll animation (duration=%dms)", self._preroll_duration)
                self._preroll_active = True
                self._preroll_start_time = QtCore.QTime.currentTime().msecsSinceStartOfDay()
                # _preroll_duration is already set from timeline selection, use default if not set
                if self._preroll_duration <= 0:
                    self._preroll_duration = 2000
                self._preroll_timer_local.start(30)
        elif is_recording:
            current_state = "recording"
        elif is_playing:
            current_state = "playing"
            # Only stop preroll if playing without record-arm (normal playback)
            if self._preroll_active and not is_record_armed:
                self._preroll_active = False
                self._preroll_timer_local.stop()
        
        # Debug log for MIDI
        if self._midi_send_on_rec and current_state != self._last_transport_state:
            _LOGGER.debug(f"Transport state changed: {self._last_transport_state} -> {current_state}")
        
        # Update UI based on state
        if current_state == "preroll":
            if status_visible:
                self._status_window.set_state("preroll")
        elif current_state == "recording":
            if status_visible:
                self._status_window.set_state("recording")
            # Send MIDI note on when recording starts
            if self._midi_send_on_rec and not self._midi_note_on:
                self._send_midi_note_on()
        elif current_state == "playing":
            self._preroll_active = False
            self._preroll_timer_local.stop()
            if status_visible:
                self._status_window.set_state("playing")
            # Turn off MIDI note when not recording
            if self._midi_note_on:
                self._send_midi_note_off()
        else:
            if status_visible:
                self._status_window.set_state("idle")
            self._preroll_active = False
            self._preroll_timer_local.stop()
            # Turn off MIDI note when idle
            if self._midi_note_on:
                self._send_midi_note_off()
        
        self._last_transport_state = current_state
        self._last_transport_armed = is_record_armed

    # ------------------------------------------------------------------
    # Legacy methods (kept for compatibility, but now mostly unused)
    # ------------------------------------------------------------------

    @QtCore.Slot()
    def _auto_refresh(self) -> None:
        """Legacy auto refresh - now uses background worker."""
        self._request_markers_refresh()

    def _update_preroll_progress(self) -> None:
        """Update the preroll progress bar."""
        if not self._preroll_active:
            self._preroll_timer_local.stop()
            return
            
        now = QtCore.QTime.currentTime().msecsSinceStartOfDay()
        elapsed = now - self._preroll_start_time
        
        # Handle day wrap-around
        if elapsed < 0:
            elapsed += 24 * 60 * 60 * 1000

        progress = elapsed / self._preroll_duration if self._preroll_duration > 0 else 1.0
            
        if elapsed >= self._preroll_duration:
            _LOGGER.info("[PREROLL] Progress complete")
            self._status_window.set_progress(1.0)
            self._preroll_active = False
            self._preroll_timer_local.stop()
            # Transition to recording state after preroll completes
            # Use _is_pt_recording flag instead of _last_transport_state
            if self._is_pt_recording:
                self._status_window.set_state("recording")
        else:
            progress = elapsed / self._preroll_duration
            self._status_window.set_progress(progress)

    @QtCore.Slot()
    def _check_transport_state(self) -> None:
        """Legacy method - now delegated to _request_transport_check which uses background worker."""
        # This method is kept for compatibility but all work is now done in background thread
        pass

    @QtCore.Slot(bool)
    def _on_status_window_toggled(self, checked: bool) -> None:
        """Toggle status window visibility."""
        if checked:
            self._status_window.show()
            self._status_window.raise_()
            self._start_flash_blink(self._status_window, 0.8)
        else:
            self._stop_flash_blink(self._status_window, 0.8)
            self._status_window.hide()
        self._sync_window_button_states()

    def _start_flash_blink(self, window: Any, final_opacity: float, duration_ms: int = 2000, interval_ms: int = 200) -> None:
        """Blink white flash on a window for a limited time."""
        if not hasattr(self, "_flash_timers"):
            self._flash_timers: dict[Any, QtCore.QTimer] = {}
        existing = self._flash_timers.pop(window, None)
        if existing:
            existing.stop()
        window.set_flash_white(True)
        window.setWindowOpacity(1.0)

        state = {"elapsed": 0, "flash": True}
        timer = QtCore.QTimer(self)

        def _toggle_flash() -> None:
            state["elapsed"] += interval_ms
            state["flash"] = not state["flash"]
            window.set_flash_white(state["flash"])
            window.setWindowOpacity(1.0 if state["flash"] else final_opacity)
            if state["elapsed"] >= duration_ms:
                timer.stop()
                window.set_flash_white(False)
                window.setWindowOpacity(final_opacity)
                self._flash_timers.pop(window, None)

        timer.timeout.connect(_toggle_flash)
        timer.start(interval_ms)
        self._flash_timers[window] = timer

    def _stop_flash_blink(self, window: Any, final_opacity: float) -> None:
        """Stop blinking sequence for a window."""
        if hasattr(self, "_flash_timers"):
            timer = self._flash_timers.pop(window, None)
            if timer:
                timer.stop()
        if hasattr(window, "set_flash_white"):
            window.set_flash_white(False)
        window.setWindowOpacity(final_opacity)

    def _on_midi_checkbox_changed(self, state: int) -> None:
        """Handle MIDI on REC checkbox state change."""
        # state: 0 = Unchecked, 2 = Checked (Qt.CheckState values)
        self._midi_send_on_rec = (state == 2)
        _LOGGER.debug(f"MIDI on REC: {self._midi_send_on_rec}")
        
        if self._midi_send_on_rec and MIDI_AVAILABLE:
            self._init_midi_output()
        elif not self._midi_send_on_rec:
            # Turn off any active MIDI note
            self._send_midi_note_off()
            self._close_midi_output()

    def _init_midi_output(self) -> None:
        """Initialize MIDI output port."""
        if not MIDI_AVAILABLE or self._midi_out is not None:
            return
        try:
            self._midi_out = rtmidi.MidiOut()
            available_ports = self._midi_out.get_ports()
            if available_ports:
                self._midi_out.open_port(0)
                _LOGGER.info(f"MIDI output opened: {available_ports[0]}")
            else:
                # Create virtual port if no hardware ports available
                self._midi_out.open_virtual_port("MarkerPilot MIDI")
                _LOGGER.info("MIDI virtual port created: MarkerPilot MIDI")
        except Exception as e:
            _LOGGER.error(f"Failed to initialize MIDI output: {e}")
            self._midi_out = None

    def _close_midi_output(self) -> None:
        """Close MIDI output port."""
        if self._midi_out is not None:
            try:
                self._midi_out.close_port()
            except Exception:
                pass
            self._midi_out = None
            _LOGGER.debug("MIDI output closed")

    def _send_midi_note_on(self) -> None:
        """Send MIDI note on for C4 (note 60)."""
        if self._midi_out is None or self._midi_note_on:
            return
        try:
            # Note On: channel 1, note 60 (C4), velocity 100
            self._midi_out.send_message([0x90, 60, 100])
            self._midi_note_on = True
            _LOGGER.debug("MIDI Note On: C4")
        except Exception as e:
            _LOGGER.error(f"Failed to send MIDI note on: {e}")

    def _send_midi_note_off(self) -> None:
        """Send MIDI note off for C4 (note 60)."""
        if self._midi_out is None or not self._midi_note_on:
            return
        try:
            # Note Off: channel 1, note 60 (C4), velocity 0
            self._midi_out.send_message([0x80, 60, 0])
            self._midi_note_on = False
            _LOGGER.debug("MIDI Note Off: C4")
        except Exception as e:
            _LOGGER.error(f"Failed to send MIDI note off: {e}")

    def _on_marker_info_toggled(self, checked: bool) -> None:
        """Toggle the marker info window."""
        _LOGGER.debug(f"[TOGGLE] Markery toggled: checked={checked}")
        if checked:
            if not self._marker_info_window:
                self._marker_info_window = MarkerInfoWindow(self._ptsl_client, self._command_error_type, self)
                self._marker_info_window.window_closed.connect(self._on_marker_info_window_closed)
            self._marker_info_window.set_transparency(self._overlay_opacity)
            # Update content before showing
            left_markers, right_markers = self._get_proximity_markers()
            self._marker_info_window.update_markers(left_markers, right_markers)
            self._marker_info_window.show()
            self._start_flash_blink(self._marker_info_window, self._overlay_opacity)
            _LOGGER.debug(f"[TOGGLE] Markery shown, visible={self._marker_info_window.isVisible()}")
            # WindowStaysOnTopHint keeps it on top, no need to raise/activate
        else:
            if self._marker_info_window:
                self._stop_flash_blink(self._marker_info_window, self._overlay_opacity)
                self._marker_info_window.hide()
                _LOGGER.debug(f"[TOGGLE] Markery hidden, visible={self._marker_info_window.isVisible()}")
        self._sync_window_button_states()

    @QtCore.Slot(bool)
    def _on_categories_toggled(self, checked: bool) -> None:
        """Toggle the top categories window."""
        _LOGGER.debug(f"[TOGGLE] Top 3 toggled: checked={checked}")
        if checked:
            if not self._categories_window:
                self._categories_window = TopCategoriesWindow(self)
                self._categories_window.window_closed.connect(self._on_categories_window_closed)
            # Update content before showing
            if self._last_result:
                top_three = [
                    (details.keyword, details.count, details.percentage)
                    for details in self._last_result.top_categories[:3]
                ]
                self._categories_window.update_categories(top_three)
            else:
                self._categories_window.update_categories([])
            self._categories_window.show()
            self._start_flash_blink(self._categories_window, self._overlay_opacity)
            _LOGGER.debug(f"[TOGGLE] Top 3 shown with flash, visible={self._categories_window.isVisible()}")
            # WindowStaysOnTopHint keeps it on top, no need to raise/activate
        else:
            if self._categories_window:
                self._stop_flash_blink(self._categories_window, self._overlay_opacity)
                self._categories_window.hide()
                _LOGGER.debug(f"[TOGGLE] Top 3 hidden, visible={self._categories_window.isVisible()}")
        self._sync_window_button_states()

    def _on_overlay_window_closed(self) -> None:
        """Handle overlay window being closed via X button."""
        self._set_button_checked(self._toggle_overlay, False)
        self._sync_window_button_states()
    
    def _on_status_window_closed(self) -> None:
        """Handle status window being closed via X button."""
        self._set_button_checked(self._status_window_button, False)
        self._sync_window_button_states()
    
    def _on_categories_window_closed(self) -> None:
        """Handle categories window being closed via X button."""
        self._set_button_checked(self._categories_button, False)
        self._sync_window_button_states()
    
    def _on_marker_info_window_closed(self) -> None:
        """Handle marker info window being closed via X button."""
        self._set_button_checked(self._marker_info_button, False)
        self._sync_window_button_states()

    @QtCore.Slot(int)
    def _on_opacity_changed(self, value: int) -> None:
        # value 20-100 -> opacity 0.2-1.0
        self._overlay_opacity = value / 100.0
        self._opacity_value_label.setText(f"{value}%")
        self._apply_overlay_opacity()

    def _apply_overlay_opacity(self) -> None:
        self._overlay.set_transparency(self._overlay_opacity)
        if self._marker_info_window:
            self._marker_info_window.set_transparency(self._overlay_opacity)
        if self._categories_window:
            self._categories_window.set_transparency(self._overlay_opacity)
        if self._status_window:
            self._status_window.set_transparency(self._overlay_opacity)
        if self._planner_info_overlay:
            self._planner_info_overlay.set_transparency(self._overlay_opacity)
        self._sync_window_button_states()

    def _disable_all_track_io(self) -> None:
        """Disable Input and Output for all audio tracks using Option+click in Mix window.
        
        This opens the Mix window, selects all tracks via PTSL, finds I/O selectors
        by their AXDescription attributes, and Option+clicks to set all tracks to 
        'No Input'/'No Output'.
        """
        import time
        
        if not PYAUTOGUI_AVAILABLE:
            _LOGGER.warning("pyautogui not available - cannot disable I/O")
            return
        
        # First, select all tracks via PTSL so Option+click applies to all
        try:
            self._ptsl_client.select_all_tracks()
            _LOGGER.debug("Selected all tracks via PTSL")
        except Exception as e:
            _LOGGER.warning(f"Could not select all tracks via PTSL: {e}")
        
        # AppleScript that searches for Input/Output by AXDescription attribute
        # This is more reliable than just counting pop-up buttons
        script = '''
        tell application "Pro Tools" to activate
        delay 0.2
        tell application "System Events"
            tell process "Pro Tools"
                -- Open Mix window
                keystroke "=" using {command down}
                delay 0.5
                
                set mixWindow to missing value
                repeat with w in windows
                    if name of w contains "Mix" then
                        set mixWindow to w
                        exit repeat
                    end if
                end repeat
                
                if mixWindow is missing value then
                    return "ERROR:NO_MIX_WINDOW"
                end if
                
                -- Search for Input and Output pop-up buttons by AXDescription
                set inputPos to ""
                set outputPos to ""
                
                tell mixWindow
                    -- Get all pop up buttons in the window (recursive search)
                    set allPopups to every pop up button of every group
                    
                    repeat with grp in groups
                        try
                            set popups to every pop up button of grp
                            repeat with p in popups
                                try
                                    set desc to description of p
                                    set pTitle to ""
                                    try
                                        set pTitle to title of p
                                    end try
                                    
                                    -- Check if this is an Input selector
                                    if inputPos is "" then
                                        if desc contains "Input" or desc contains "input" or pTitle contains "Input" or pTitle contains "input" then
                                            set {px, py} to position of p
                                            set {pw, ph} to size of p
                                            set inputPos to ((px + pw/2) as integer) & "|" & ((py + ph/2) as integer)
                                        end if
                                    end if
                                    
                                    -- Check if this is an Output selector
                                    if outputPos is "" then
                                        if desc contains "Output" or desc contains "output" or pTitle contains "Output" or pTitle contains "output" then
                                            set {px, py} to position of p
                                            set {pw, ph} to size of p
                                            set outputPos to ((px + pw/2) as integer) & "|" & ((py + ph/2) as integer)
                                        end if
                                    end if
                                    
                                    -- If both found, exit early
                                    if inputPos is not "" and outputPos is not "" then
                                        exit repeat
                                    end if
                                end try
                            end repeat
                            
                            if inputPos is not "" and outputPos is not "" then
                                exit repeat
                            end if
                        end try
                    end repeat
                end tell
                
                -- Fallback: if not found by description, try first track's I/O section
                if inputPos is "" or outputPos is "" then
                    tell mixWindow
                        repeat with grp in groups
                            try
                                set popups to every pop up button of grp
                                if (count of popups) >= 2 then
                                    -- Assume first 2 are Input and Output
                                    if inputPos is "" then
                                        set p1 to item 1 of popups
                                        set {x1, y1} to position of p1
                                        set {w1, h1} to size of p1
                                        set inputPos to ((x1 + w1/2) as integer) & "|" & ((y1 + h1/2) as integer)
                                    end if
                                    if outputPos is "" then
                                        set p2 to item 2 of popups
                                        set {x2, y2} to position of p2
                                        set {w2, h2} to size of p2
                                        set outputPos to ((x2 + w2/2) as integer) & "|" & ((y2 + h2/2) as integer)
                                    end if
                                    exit repeat
                                end if
                            end try
                        end repeat
                    end tell
                end if
                
                if inputPos is "" and outputPos is "" then
                    return "ERROR:NO_IO_FOUND"
                end if
                
                return "INPUT:" & inputPos & ":OUTPUT:" & outputPos
            end tell
        end tell
        '''
        
        try:
            result = subprocess.run(['osascript', '-e', script], capture_output=True, text=True, timeout=15)
            output = result.stdout.strip()
            _LOGGER.debug(f"I/O positions output: {output}")
            
            if "ERROR:" in output:
                _LOGGER.warning(f"I/O detection error: {output}")
                return
            
            if not output or "INPUT:" not in output:
                _LOGGER.warning("No I/O selectors found in Mix window")
                return
            
            # Parse: "INPUT:x|y:OUTPUT:x|y"
            import re
            input_match = re.search(r'INPUT:(\d+)\|(\d+)', output)
            output_match = re.search(r'OUTPUT:(\d+)\|(\d+)', output)
            
            if not input_match or not output_match:
                _LOGGER.warning(f"Could not parse I/O positions from: {output}")
                return
            
            input_x, input_y = int(input_match.group(1)), int(input_match.group(2))
            output_x, output_y = int(output_match.group(1)), int(output_match.group(2))
            
            _LOGGER.debug(f"Input at ({input_x}, {input_y}), Output at ({output_x}, {output_y})")
            
            # Activate Pro Tools
            subprocess.run(['osascript', '-e', 'tell application "Pro Tools" to activate'], timeout=3)
            time.sleep(0.2)
            
            # Disable INPUT (Option+click → then click "No Input" directly in menu)
            _LOGGER.info("Disabling all track inputs...")
            pyautogui.keyDown('option')
            time.sleep(0.05)
            pyautogui.click(input_x, input_y)
            time.sleep(0.05)
            pyautogui.keyUp('option')
            time.sleep(0.5)  # Wait for menu to appear
            
            # Click directly on "No Input" menu item using AppleScript
            click_no_input_script = '''
            tell application "System Events"
                tell process "Pro Tools"
                    try
                        -- Try to find and click "No Input" menu item
                        set foundItem to false
                        repeat with m in menus of menu bar 1
                            try
                                click menu item "No Input" of m
                                set foundItem to true
                                exit repeat
                            end try
                        end repeat
                        
                        -- Fallback: press up many times and Enter
                        if not foundItem then
                            repeat 30 times
                                key code 126 -- up arrow
                                delay 0.01
                            end repeat
                            delay 0.1
                            keystroke return
                        end if
                    on error
                        -- Fallback: keyboard navigation
                        repeat 30 times
                            key code 126 -- up arrow
                            delay 0.01
                        end repeat
                        delay 0.1
                        keystroke return
                    end try
                end tell
            end tell
            '''
            subprocess.run(['osascript', '-e', click_no_input_script], capture_output=True, timeout=5)
            time.sleep(0.4)
            
            # Disable OUTPUT (Option+click → then click "No Output" directly)
            _LOGGER.info("Disabling all track outputs...")
            pyautogui.keyDown('option')
            time.sleep(0.05)
            pyautogui.click(output_x, output_y)
            time.sleep(0.05)
            pyautogui.keyUp('option')
            time.sleep(0.5)  # Wait for menu to appear
            
            # Click directly on "No Output" menu item using AppleScript
            click_no_output_script = '''
            tell application "System Events"
                tell process "Pro Tools"
                    try
                        -- Try to find and click "No Output" menu item
                        set foundItem to false
                        repeat with m in menus of menu bar 1
                            try
                                click menu item "No Output" of m
                                set foundItem to true
                                exit repeat
                            end try
                        end repeat
                        
                        -- Fallback: press up many times and Enter
                        if not foundItem then
                            repeat 30 times
                                key code 126 -- up arrow
                                delay 0.01
                            end repeat
                            delay 0.1
                            keystroke return
                        end if
                    on error
                        -- Fallback: keyboard navigation
                        repeat 30 times
                            key code 126 -- up arrow
                            delay 0.01
                        end repeat
                        delay 0.1
                        keystroke return
                    end try
                end tell
            end tell
            '''
            subprocess.run(['osascript', '-e', click_no_output_script], capture_output=True, timeout=5)
            time.sleep(0.3)
            
            _LOGGER.info("All track I/O disabled")
            
        except subprocess.TimeoutExpired:
            _LOGGER.error("Timeout getting I/O positions")
            raise RuntimeError("Timeout accessing Mix window")
        except Exception as e:
            _LOGGER.error(f"Failed to disable I/O: {e}")
            raise

    @QtCore.Slot()
    @QtCore.Slot(str)
    def _show_marker_search(self, query: str = "") -> None:
        """Show marker search dialog (Cmd+Alt+Ctrl+F). Only shows search dialog, not main window.
        
        Args:
            query: Optional search query to pre-populate the search field.
        """
        _LOGGER.info(f"_show_marker_search called, cached_markers count: {len(self._cached_markers) if self._cached_markers else 0}")
        if not self._cached_markers:
            _LOGGER.info("_show_marker_search: no cached markers, returning")
            # Show message but don't bring main window to front
            return
        
        _LOGGER.info("_show_marker_search: proceeding to show dialog")
        self._suppress_main_window_activation()
        self._activate_own_app()
        
        # If user previously closed the main window, keep it hidden
        if not self._main_window_pinned and self.isVisible():
            self.hide()
        elif not self._main_window_pinned:
            # Ensure it stays hidden even if macOS tries to reshow it briefly
            QtCore.QTimer.singleShot(0, self.hide)
        else:
            # Keep window visible but push it behind search dialog
            self.clearFocus()
            self.lower()
        
        if not self._search_dialog:
            _LOGGER.info("_show_marker_search: creating new search dialog")
            self._search_dialog = MarkerSearchDialog(None)  # No parent to avoid showing main window
            self._search_dialog.accepted.connect(self._on_search_accepted)
            self._search_dialog.rejected.connect(self._on_search_rejected)
        else:
            # Destroy old dialog and recreate to ensure clean state & fresh focus
            _LOGGER.info("_show_marker_search: recreating search dialog")
            old_dialog = self._search_dialog
            self._search_dialog = None
            old_dialog.close()
            old_dialog.deleteLater()
            self._search_dialog = MarkerSearchDialog(None)
            self._search_dialog.accepted.connect(self._on_search_accepted)
            self._search_dialog.rejected.connect(self._on_search_rejected)
        
        # Important: Don't call show() on main window or bring it to front
        # Only show and activate the search dialog
       
        self._search_dialog.set_markers(self._cached_markers)
        
        # Clear previous search query (start fresh each time)
        self._search_dialog.set_search_query("")
        
        if query:
            self._search_dialog.set_search_query(query)
        
        # Force application activation on macOS (needed when windows are on different monitors)
        try:
            from AppKit import NSApplication, NSApplicationActivateIgnoringOtherApps
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except ImportError:
            pass
        
        _LOGGER.info("_show_marker_search: showing and activating dialog")
        self._search_dialog.show()
        self._search_dialog.raise_()
        self._search_dialog.activateWindow()
        app = QtWidgets.QApplication.instance()
        if app is not None:
            app.setActiveWindow(self._search_dialog)
        
        # Multiple attempts to focus with delays (helps with cross-monitor focus issues)
        self._search_dialog.focus_input()
        QtCore.QTimer.singleShot(10, self._search_dialog.focus_input)
        QtCore.QTimer.singleShot(50, self._search_dialog.focus_input)
        QtCore.QTimer.singleShot(100, self._search_dialog.focus_input)
    
    def _on_search_accepted(self) -> None:
        """Handle search dialog accepted (Enter pressed)."""
        if not self._search_dialog:
            return
        
        # Get all matching markers and search query
        matching_markers = self._search_dialog.get_matching_markers()
        search_query = self._search_dialog.get_search_query()
        self._search_dialog.hide()  # Hide immediately after selection
        
        if not matching_markers:
            self._status.showMessage("Nie znaleziono markera", 3000)
            self._filtered_markers = []
            self._current_search_index = -1
            self._search_query = ""
            return
        
        # Save search state
        self._filtered_markers = matching_markers
        self._current_search_index = 0
        self._search_query = search_query
        self._nav_wrap_pending = False
        self._planner_executing = False
        self._planner_plan = []
        self._planner_step_boundaries = []
        # Update planner info overlay to show search results
        self._refresh_planner_info_overlay()
        
        # Jump to first marker (skip unavailable ones automatically)
        first_result = self._jump_to_marker(matching_markers[0])
        if first_result == "missing":
            if self._filtered_markers:
                self._filtered_markers.pop(0)
            if not self._filtered_markers:
                self._status.showMessage("Brak dostępnych markerów po odfiltrowaniu", 4000)
                return
            self._current_search_index = -1
            self.go_to_next_marker()
            return
        if first_result != "success":
            return
        
        # Show count
        if len(matching_markers) > 1:
            self._status.showMessage(
                f"Znaleziono {len(matching_markers)} markerów. Użyj Ctrl+← → aby przechodzić.",
                6000
            )
    
    def _on_search_rejected(self) -> None:
        """Handle search dialog rejected (Escape pressed)."""
        if self._search_dialog:
            self._search_dialog.hide()

    def _compute_markers_signature(self, markers: list[Any]) -> tuple[int, int]:
        acc = 0
        for marker in markers:
            name = getattr(marker, "name", "")
            start = getattr(marker, "start_time", None)
            acc = (acc * 31 + hash((name, start))) & 0xFFFFFFFF
        return (len(markers), acc)

    @QtCore.Slot()
    def go_to_next_marker(self) -> None:
        """Navigate to next marker in filtered search results or AI neighbors."""
        # Debounce to prevent double jumps
        now = QtCore.QTime.currentTime().msecsSinceStartOfDay()
        if hasattr(self, "_last_nav_time") and (now - self._last_nav_time) < 200:
            return
        self._last_nav_time = now
        _t0_nav = time.monotonic()
        _LOGGER.debug("[PERF] go_to_next_marker called, filtered_markers count: %d",
                      len(self._filtered_markers) if self._filtered_markers else 0)
        if not self._filtered_markers:
            self._status.showMessage("Brak wyników wyszukiwania. Użyj Cmd+Alt+Ctrl+F aby wyszukać.", 4000)
            return

        previous_index = self._current_search_index
        total = len(self._filtered_markers)
        at_end = (previous_index >= 0 and previous_index == total - 1)

        # Soft-wrap: first → at end of list announces "Koniec listy" and stops.
        # The very next → press (with _nav_wrap_pending=True) performs the wrap.
        if at_end and not self._nav_wrap_pending:
            self._nav_wrap_pending = True
            self._show_transient_message(
                f"Koniec listy ({total} markerów) — naciśnij → ponownie aby zacząć od początku",
                2500,
            )
            return

        self._nav_wrap_pending = False  # consume or reset the pending flag

        # Move to next marker (wrap around)
        self._current_search_index = (previous_index + 1) % total
        wrapped = at_end  # we wrapped if we were at end
        if wrapped:
            self._show_transient_message("Zaczynasz od początku listy", 1200)

        skipped_missing = 0
        _MAX_SKIP = 5  # max consecutive missing-marker skips before giving up & forcing refresh
        while self._filtered_markers:
            marker = self._filtered_markers[self._current_search_index]
            result = self._jump_to_marker(marker)
            if result == "success":
                break
            if result == "missing":
                self._filtered_markers.pop(self._current_search_index)
                skipped_missing += 1
                _LOGGER.warning("[PERF] Marker '%s' missing – skipped (%d/%d max)",
                                getattr(marker, 'name', '?'), skipped_missing, _MAX_SKIP)
                if skipped_missing >= _MAX_SKIP:
                    _LOGGER.warning("[PERF] Too many consecutive missing markers – forcing refresh")
                    self._status.showMessage(
                        f"Pominięto {skipped_missing} usuniętych markerów – odświeżanie listy…", 4000
                    )
                    self._last_filtered_signature = None
                    QtCore.QTimer.singleShot(0, self._request_markers_refresh)
                    return
                if not self._filtered_markers:
                    self._status.showMessage("Brak dostępnych markerów. Wyszukaj ponownie.", 4000)
                    return
                total = len(self._filtered_markers)
                self._current_search_index %= total
                continue
            # Other errors (connection etc.) -> stop navigation attempt
            _LOGGER.warning("[PERF] go_to_next_marker: jump returned '%s' after %.3fs",
                            result, time.monotonic() - _t0_nav)
            return
        else:
            return

        _elapsed_nav = time.monotonic() - _t0_nav
        if _elapsed_nav > 0.3:
            _LOGGER.warning("[PERF] SLOW go_to_next_marker: %.3fs total", _elapsed_nav)
        else:
            _LOGGER.debug("[PERF] go_to_next_marker finished in %.3fs", _elapsed_nav)
        marker_name = getattr(self._filtered_markers[self._current_search_index], "name", "???")
        extra = f" | Pominięto {skipped_missing} niedostępnych" if skipped_missing else ""
        step_info = self._get_planner_step_info(self._current_search_index)
        self._status.showMessage(
            f"[{self._current_search_index + 1}/{len(self._filtered_markers)}] {marker_name}{step_info}{extra}",
            4000 if not skipped_missing else 5000,
        )
    
    def _get_planner_step_info(self, idx: int) -> str:
        """Return step label if we're executing a planner plan."""
        if not self._planner_plan or not self._planner_step_boundaries:
            return ""
        step = 0
        for i, boundary in enumerate(self._planner_step_boundaries):
            if idx >= boundary:
                step = i
        self._planner_step = step
        # Refresh overlay with new step
        if self._planner_info_overlay and self._planner_info_overlay.isVisible():
            self._refresh_planner_info_overlay()
        if step < len(self._planner_plan):
            kws = " + ".join(kw.upper() for kw in self._planner_plan[step])
            return f" | Krok {step + 1}: {kws}"
        return ""

    @QtCore.Slot()
    def go_to_previous_marker(self) -> None:
        """Navigate to previous marker in filtered search results or AI neighbors."""
        # Debounce to prevent double jumps
        now = QtCore.QTime.currentTime().msecsSinceStartOfDay()
        if hasattr(self, "_last_nav_time") and (now - self._last_nav_time) < 200:
            return
        self._last_nav_time = now
        _t0_nav = time.monotonic()
        # ← always clears any forward-wrap pending state
        self._nav_wrap_pending = False

        _LOGGER.debug("[PERF] go_to_previous_marker called, filtered_markers count: %d",
                      len(self._filtered_markers) if self._filtered_markers else 0)
        if not self._filtered_markers:
            self._status.showMessage("Brak wyników wyszukiwania. Użyj Cmd+Alt+Ctrl+F aby wyszukać.", 4000)
            return
        
        # Move to previous marker (wrap around)
        previous_index = self._current_search_index
        total = len(self._filtered_markers)
        self._current_search_index = (self._current_search_index - 1) % total
        wrapped = (
            previous_index >= 0
            and previous_index == 0
            and self._current_search_index == total - 1
        )
        if wrapped:
            self._show_transient_message("Wracasz na koniec listy", 1200)

        skipped_missing = 0
        _MAX_SKIP = 5  # max consecutive missing-marker skips before giving up & forcing refresh
        while self._filtered_markers:
            marker = self._filtered_markers[self._current_search_index]
            result = self._jump_to_marker(marker)
            if result == "success":
                break
            if result == "missing":
                self._filtered_markers.pop(self._current_search_index)
                skipped_missing += 1
                _LOGGER.warning("[PERF] Marker '%s' missing – skipped (%d/%d max)",
                                getattr(marker, 'name', '?'), skipped_missing, _MAX_SKIP)
                if skipped_missing >= _MAX_SKIP:
                    _LOGGER.warning("[PERF] Too many consecutive missing markers – forcing refresh")
                    self._status.showMessage(
                        f"Pominięto {skipped_missing} usuniętych markerów – odświeżanie listy…", 4000
                    )
                    self._last_filtered_signature = None
                    QtCore.QTimer.singleShot(0, self._request_markers_refresh)
                    return
                if not self._filtered_markers:
                    self._status.showMessage("Brak dostępnych markerów. Wyszukaj ponownie.", 4000)
                    return
                total = len(self._filtered_markers)
                self._current_search_index = (self._current_search_index - 1) % total
                continue
            _LOGGER.warning("[PERF] go_to_previous_marker: jump returned '%s' after %.3fs",
                            result, time.monotonic() - _t0_nav)
            return
        else:
            return

        _elapsed_nav = time.monotonic() - _t0_nav
        if _elapsed_nav > 0.3:
            _LOGGER.warning("[PERF] SLOW go_to_previous_marker: %.3fs total", _elapsed_nav)
        else:
            _LOGGER.debug("[PERF] go_to_previous_marker finished in %.3fs", _elapsed_nav)
        marker_name = getattr(self._filtered_markers[self._current_search_index], "name", "???")
        extra = f" | Pominięto {skipped_missing} niedostępnych" if skipped_missing else ""
        step_info = self._get_planner_step_info(self._current_search_index)
        self._status.showMessage(
            f"[{self._current_search_index + 1}/{len(self._filtered_markers)}] {marker_name}{step_info}{extra}",
            4000 if not skipped_missing else 5000,
        )

    def _activate_protools(self) -> None:
        """Bring Pro Tools window to front using AppleScript (runs in daemon thread to avoid blocking UI)."""
        def _run():
            t0 = time.monotonic()
            try:
                subprocess.run(
                    ["osascript", "-e", 'tell application "Pro Tools" to activate'],
                    check=False,
                    capture_output=True,
                    timeout=3
                )
                elapsed = time.monotonic() - t0
                if elapsed > 0.5:
                    _LOGGER.warning("[PERF] SLOW _activate_protools (osascript): %.3fs", elapsed)
                else:
                    _LOGGER.debug("[PERF] _activate_protools took %.3fs", elapsed)
            except Exception as exc:
                _LOGGER.warning("Could not activate Pro Tools window: %s", exc)
        t = threading.Thread(target=_run, daemon=True)
        t.start()

    def _activate_own_app(self) -> None:
        """Ensure our Qt app gets focus so the search dialog can accept input."""
        if not MACOS_HOTKEYS_AVAILABLE:
            return
        try:
            app_ref = NSApp or NSApplication.sharedApplication()
            if app_ref is not None:
                app_ref.activateIgnoringOtherApps_(True)
        except Exception as exc:  # pragma: no cover - macOS specific
            _LOGGER.debug("Nie udało się aktywować okna aplikacji: %s", exc)

    def _jump_to_marker(self, marker: Any) -> str:
        """Jump to the specified marker in Pro Tools using SelectMemoryLocation.

        Returns one of: "success", "missing" (marker removed) or "error" (other failure).
        NOTE: The actual gRPC call runs in the worker thread via request_navigate signal.
              This method does the synchronous version only when called directly (e.g. from UI)
              and the async version is handled by _on_navigate_done.
        """
        t0 = time.monotonic()
        try:
            marker_number = getattr(marker, "number", None)
            if marker_number is None:
                self._status.showMessage("Marker nie ma numeru", 3000)
                return "error"
            
            marker_name = getattr(marker, "name", "???")
            
            # Use SelectMemoryLocation which properly scrolls the view
            # Run via worker thread to avoid blocking the main/UI thread
            self._ptsl_client.select_memory_location(marker_number)
            
            elapsed = time.monotonic() - t0
            _LOGGER.debug("[PERF] _jump_to_marker select_memory_location took %.3fs", elapsed)
            if elapsed > 1.0:
                _LOGGER.warning("[PERF] SLOW _jump_to_marker: %.3fs for marker '%s' (#%d)",
                                elapsed, marker_name, marker_number)
            
            # Bring Pro Tools to front after jumping (runs in daemon thread - non-blocking)
            self._activate_protools()
            
            self._status.showMessage(f"Przeskoczono do: {marker_name}", 4000)
            _LOGGER.info("[PERF] Jumped to marker '%s' (number %d) in %.3fs",
                         marker_name, marker_number, elapsed)
            return "success"
            
        except self._command_error_type as exc:
            elapsed = time.monotonic() - t0
            message = str(exc)
            _LOGGER.warning("[PERF] Nie udało się przeskoczyć do markera after %.3fs: %s", elapsed, message)
            if self._is_missing_marker_error(message):
                return "missing"
            # gRPC DEADLINE_EXCEEDED — PT didn't respond in time (e.g. marker was just deleted).
            # Treat as "missing" so navigation skips it instead of freezing on connection-error path.
            msg_lower = message.lower()
            if "deadline" in msg_lower or "timeout" in msg_lower or "status_code.deadline_exceeded" in msg_lower:
                _LOGGER.warning("[PERF] Marker #%s navigation timed out (%.3fs) — treating as missing",
                                getattr(marker, 'number', '?'), elapsed)
                return "missing"
            self._show_transient_message("Marker został usunięty lub jest niedostępny", 1500)
            if self._is_connection_error(message):
                self._set_online_state(False, str(exc))
                self._start_reconnect_timer()
            return "error"
        except Exception as exc:
            elapsed = time.monotonic() - t0
            _LOGGER.exception("[PERF] Nieoczekiwany błąd podczas przeskoku do markera after %.3fs", elapsed)
            self._show_transient_message(f"Błąd przeskoku: {exc}", 2000)
            return "error"

    def _normalize_marker_name(self, name: str) -> str:
        """Legacy name normalizer kept for compatibility (no-op for new logic)."""
        return name.strip().upper()

    def _marker_group_key(self, name: str) -> str:
        """Group markers the same way as top categories (fast, no NLP)."""
        keyword = get_category_keyword(name)
        if keyword:
            return keyword.strip().lower()
        return (name or "").strip().lower()

    def _get_proximity_markers(self) -> tuple[list[str], list[str]]:
        """Get markers before and after current playhead position.
        Returns (left_markers, right_markers) where:
        - left_markers: up to 2 markers before playhead (closest first)
        - right_markers: up to 4-6 markers after playhead (or 6 if no left markers)
        Each marker name includes count in parentheses if there are duplicates.
        """
        try:
            if not self._cached_markers:
                return ([], [])
            
            # Sort markers by start time
            def get_start_time(marker: Any) -> int:
                """Extract start time from marker, return 0 if not available."""
                try:
                    start = getattr(marker, "start_time", None)
                    if start is not None:
                        return int(start)
                except (ValueError, TypeError):
                    pass
                return 0
            
            sorted_markers = sorted(self._cached_markers, key=get_start_time)
            
            # Build a count map using the same keyword logic as the main analysis (fast, no NLP)
            name_counts: dict[str, int] = {}
            marker_keys: dict[Any, str] = {}
            for marker in self._cached_markers:
                name = getattr(marker, "name", "") or ""
                key = self._marker_group_key(name)
                marker_keys[id(marker)] = key
                if key:
                    name_counts[key] = name_counts.get(key, 0) + 1
            
            # Split into before and after playhead
            before_markers = []
            after_markers = []
            
            for marker in sorted_markers:
                start_time = get_start_time(marker)
                if start_time < self._current_playhead_position:
                    before_markers.append(marker)
                else:
                    after_markers.append(marker)
            
            # Get closest 2 markers before playhead (keep chronological order, earliest first)
            left_markers = []
            for marker in before_markers[-2:]:  # No reverse - keep chronological order
                name = getattr(marker, "name", "") or ""
                key = marker_keys.get(id(marker))
                count = name_counts.get(key, 1) if key else 1
                
                # Truncate to 15 chars, then add count if > 1
                truncated = name[:15] if len(name) > 15 else name
                if count > 1:
                    display_name = f"{truncated} ({count})"
                else:
                    display_name = truncated
                left_markers.append(display_name)
            
            # Get markers after playhead (4 normally, or 6 if no left markers)
            right_count = 6 if not left_markers else 4
            right_markers = []
            for marker in after_markers[:right_count]:
                name = getattr(marker, "name", "") or ""
                key = marker_keys.get(id(marker))
                count = name_counts.get(key, 1) if key else 1
                
                # Truncate to 15 chars, then add count if > 1
                truncated = name[:15] if len(name) > 15 else name
                if count > 1:
                    display_name = f"{truncated} ({count})"
                else:
                    display_name = truncated
                right_markers.append(display_name)
            
            return (left_markers, right_markers)
        except Exception as exc:
            _LOGGER.warning("Nie udało się pobrać markerów w okolicy playhead: %s", exc)
            return ([], [])

    def _update_marker_info_window(self, immediate: bool = False) -> None:
        """Schedule or immediately run a MarkerInfoWindow refresh.

        * ``immediate=True``  – called after an explicit navigation action (button / hotkey);
          skips the throttle and updates right away.
        * ``immediate=False`` – called from background data refresh (every ~500 ms);
          throttled to at most once every 3 seconds so it does not overload the UI.
        """
        if not self._marker_info_window:
            return
        if immediate:
            self._marker_info_update_timer.stop()
            self._do_update_marker_info_window()
            return
        # Throttle: don't start a new timer if one is already queued.
        if not self._marker_info_update_timer.isActive():
            import time as _time
            since_last = _time.monotonic() - self._marker_info_last_updated
            remaining_ms = max(0, int((3.0 - since_last) * 1000))
            self._marker_info_update_timer.start(remaining_ms)

    def _do_update_marker_info_window(self) -> None:
        """Perform the actual MarkerInfoWindow update (called by throttle timer or immediately)."""
        import time as _time
        self._marker_info_last_updated = _time.monotonic()
        if self._marker_info_window:
            left_markers, right_markers = self._get_proximity_markers()
            self._marker_info_window.update_markers(left_markers, right_markers)

            # Show only the next upcoming markers in green — no strikethrough in this window
            next_search = self._get_next_search_markers(2)
            suggestions: list[tuple[str, bool]] = [(name, False) for name in next_search]
            self._marker_info_window.update_suggestions(suggestions)

    def _get_next_search_markers(self, count: int = 2) -> list[str]:
        """Return the names of the next *count* markers from the current search/plan list."""
        if not self._filtered_markers or self._current_search_index < 0:
            return []
        names: list[str] = []
        total = len(self._filtered_markers)
        for offset in range(1, count + 1):
            idx = self._current_search_index + offset
            if idx >= total:
                break
            marker = self._filtered_markers[idx]
            name = getattr(marker, "name", "") or ""
            names.append(name)
        return names

    def _update_suggestions(self) -> None:
        """Update suggestion labels based on nearest marker."""
        # Suggestions disabled - no-op
        return

    def _update_categories_window(self) -> None:
        if not self._categories_window:
            return
        if not self._last_result:
            self._categories_window.update_categories([])
            return
        top_three = [
            (details.keyword, details.count, details.percentage)
            for details in self._last_result.top_categories[:3]
        ]
        self._categories_window.update_categories(top_three)

    def _update_categories_list(self) -> None:
        """Update the clickable Top 10 categories list."""
        self._categories_list.clear()
        
        if not self._last_result:
            return
        
        # Add top 10 regular categories with better formatting
        for i, details in enumerate(self._last_result.top_categories[:10], 1):
            # Format: "1. KEYWORD    (123)" with proper spacing
            keyword_part = details.keyword.upper()
            count_part = f"({details.count})"
            item_text = f"{i:2d}.  {keyword_part:<15s} {count_part:>5s}"
            
            item = QtWidgets.QListWidgetItem(item_text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, details.keyword)
            
            # Use monospace font for better alignment
            font = QtGui.QFont("Menlo, Monaco, Courier New", 10)
            item.setFont(font)
            
            self._categories_list.addItem(item)
        
        # Add separator with style
        separator = QtWidgets.QListWidgetItem("")
        separator.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
        separator.setSizeHint(QtCore.QSize(0, 2))
        separator.setBackground(QtGui.QColor("#666"))
        self._categories_list.addItem(separator)
        
        # Add label for mega categories
        if self._mega_categories.get_suggestions_with_details(self._cached_markers, min_count=5):
            label_item = QtWidgets.QListWidgetItem("  MEGA KATEGORIE")
            label_item.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
            label_item.setForeground(QtGui.QColor("#888"))
            font = QtGui.QFont()
            font.setBold(True)
            font.setPointSize(9)
            label_item.setFont(font)
            self._categories_list.addItem(label_item)
        
        # Add mega categories with icons and formatting
        mega_suggestions = self._mega_categories.get_suggestions_with_details(self._cached_markers, min_count=5)
        for category_name, total_count, _ in mega_suggestions:
            item_text = f"  🔗  {category_name:<12s} ({total_count})"
            item = QtWidgets.QListWidgetItem(item_text)
            
            # Store mega category info
            mega_keywords = self._mega_categories.get_keywords_for_category(category_name)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, ("MEGA", category_name, mega_keywords))
            
            # Orange color and special font for mega categories
            item.setForeground(QtGui.QColor("#FFA500"))
            font = QtGui.QFont()
            font.setPointSize(11)
            font.setBold(True)
            item.setFont(font)
            
            self._categories_list.addItem(item)

    # ------------------------------------------------------------------
    # Planner
    # ------------------------------------------------------------------

    @QtCore.Slot(bool)
    def _on_planner_toggled(self, checked: bool) -> None:
        """Toggle the Planner window."""
        if checked:
            if not self._planner_window:
                self._planner_window = PlannerWindow(parent=self)
                self._planner_window.plan_execute_requested.connect(self._execute_planner_plan)
                self._planner_window.closed.connect(self._on_planner_closed)
            
            # Build ALL categories from cached markers (not just top 10)
            cats = []
            counts = {}
            
            if self._cached_markers:
                from .analysis import get_category_keyword, is_marker_location
                
                category_map: dict[str, int] = {}
                for marker in self._cached_markers:
                    if not is_marker_location(marker):
                        continue
                    name = getattr(marker, "name", "") or ""
                    if not name.strip():
                        continue
                    keyword = get_category_keyword(name)
                    if keyword:
                        category_map[keyword] = category_map.get(keyword, 0) + 1
                
                # Sort by count descending
                sorted_cats = sorted(category_map.items(), key=lambda x: x[1], reverse=True)
                cats = [kw for kw, _ in sorted_cats]
                counts = dict(sorted_cats)
            
            # Also add mega category names with counts
            mega_suggestions = self._mega_categories.get_suggestions_with_details(self._cached_markers, min_count=0)
            for cat_name, mega_count, _ in mega_suggestions:
                if cat_name not in cats:
                    cats.append(cat_name)
                counts[cat_name] = mega_count
            
            self._planner_window.set_categories(cats, counts)
            self._planner_window.show()
            self._planner_window.raise_()
        else:
            if self._planner_window:
                self._planner_window.hide()

    def _on_planner_closed(self) -> None:
        self._set_button_checked(self._planner_button, False)

    @QtCore.Slot(bool)
    def _on_planner_info_toggled(self, checked: bool) -> None:
        """Toggle the Planner Info overlay."""
        if checked:
            if not self._planner_info_overlay:
                self._planner_info_overlay = PlannerInfoOverlay()
                self._planner_info_overlay.window_closed.connect(self._on_planner_info_closed)
            self._planner_info_overlay.set_transparency(self._overlay_opacity)
            self._refresh_planner_info_overlay()
            self._planner_info_overlay.show()
            self._planner_info_overlay.raise_()
            self._start_flash_blink(self._planner_info_overlay, self._overlay_opacity)
        else:
            if self._planner_info_overlay:
                self._stop_flash_blink(self._planner_info_overlay, self._overlay_opacity)
                self._planner_info_overlay.hide()

    def _on_planner_info_closed(self) -> None:
        self._set_button_checked(self._planner_info_button, False)

    def _refresh_planner_info_overlay(self) -> None:
        """Rebuild the planner info overlay from the current plan / markers."""
        if not self._planner_info_overlay:
            return

        # Build per-category remaining marker counts
        marker_counts: dict[str, int] = {}
        if self._cached_markers:
            from .analysis import get_category_keyword
            for marker in self._cached_markers:
                name = getattr(marker, "name", "") or ""
                kw = get_category_keyword(name.strip())
                if kw:
                    marker_counts[kw] = marker_counts.get(kw, 0) + 1

        plan = self._planner_plan  # list[list[str]]

        # If we have a search active (filtered markers) but no plan, show
        # a simple single-step with the search query and live count from cached markers.
        if not plan and self._filtered_markers and self._search_query:
            # Re-count matching markers from current cached_markers (live update)
            query_lower = self._search_query.lower()
            search_count = 0
            if self._cached_markers:
                for marker in self._cached_markers:
                    name = getattr(marker, "name", "") or ""
                    # Word match - keyword must appear as a separate word
                    if query_lower in name.lower().split():
                        search_count += 1
            steps = [{"keywords": [self._search_query.upper()], "override_counts": {self._search_query.upper(): search_count}}]
            self._planner_info_overlay.update_plan(steps, 0, {})
            return

        if not plan:
            self._planner_info_overlay.update_plan([], -1)
            return

        steps: list[dict[str, Any]] = []
        for step_keywords in plan:
            steps.append({"keywords": list(step_keywords)})

        # Determine current step index
        current_idx = self._planner_step if self._planner_executing else 0

        # Auto-advance past steps whose markers have all been deleted
        if self._planner_executing and plan:
            while current_idx < len(plan):
                step_keywords = plan[current_idx]
                has_remaining = any(
                    marker_counts.get(kw.lower(), marker_counts.get(kw, 0)) > 0
                    for kw in step_keywords
                )
                if has_remaining:
                    break
                current_idx += 1
            # Keep _planner_step in sync so hotkey navigation stays correct
            if current_idx != self._planner_step:
                self._planner_step = current_idx

        self._planner_info_overlay.update_plan(steps, current_idx, marker_counts)

    @QtCore.Slot(list)
    def _execute_planner_plan(self, plan: list) -> None:
        """Execute a planner plan – search for markers step by step.

        Each step (row) is a list of keywords.  Keywords within one row are
        searched together (OR).  Steps are executed sequentially – the user
        navigates through step-0 markers first, then step-1, etc.
        """
        if not plan or not self._cached_markers:
            self._show_transient_message("Brak markerów lub pusty plan", 2000)
            return

        # Build flat list of markers following the plan order
        all_matching: list[Any] = []
        step_boundaries: list[int] = []  # index where each step starts

        for step_keywords in plan:
            step_start = len(all_matching)
            kw_lower = [kw.lower() for kw in step_keywords]

            step_markers: list[Any] = []
            for marker in self._cached_markers:
                name = getattr(marker, "name", "") or ""
                name_lower = name.lower()
                matched = False
                for kw in kw_lower:
                    # Word match - keyword must appear as a separate word
                    if kw in name_lower.split():
                        matched = True
                        break
                if matched and marker not in all_matching:
                    step_markers.append(marker)

            # Sort within step by start time
            def _start_time(m: Any) -> int:
                try:
                    s = getattr(m, "start_time", None)
                    return int(s) if s is not None else 0
                except (ValueError, TypeError):
                    return 0

            step_markers.sort(key=_start_time)
            all_matching.extend(step_markers)
            if step_markers:
                step_boundaries.append(step_start)

        if not all_matching:
            self._show_transient_message("Nie znaleziono żadnych markerów dla tego planu", 3000)
            return

        # Set as filtered markers so prev/next navigation works
        self._filtered_markers = all_matching
        self._current_search_index = 0
        self._search_query = "plan"
        self._nav_wrap_pending = False
        self._planner_plan = plan
        self._planner_step_boundaries = step_boundaries
        self._planner_executing = True
        self._planner_step = 0

        # Refresh planner info overlay
        self._refresh_planner_info_overlay()

        # Jump to first
        result = self._jump_to_marker(all_matching[0])
        if result != "success":
            self.go_to_next_marker()
            return

        step_label = " + ".join(kw.upper() for kw in plan[0]) if plan else ""
        self._show_transient_message(
            f"Plan: {len(all_matching)} markerów, {len(plan)} kroków. Krok 1: {step_label}",
            4000,
        )

    def _on_category_clicked(self, item: QtWidgets.QListWidgetItem) -> None:
        data = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if not data:
            return

        is_mega_category = False
        category_name = ""
        mega_keywords = []
        
        if isinstance(data, tuple) and len(data) >= 2 and data[0] == "MEGA":
            category_name = data[1]
            is_mega_category = True
            # Keywords are stored in data[2] if available
            if len(data) >= 3:
                mega_keywords = data[2]
        elif isinstance(data, str):
            category_name = data
        
        if not category_name:
            return

        # For MEGA categories, always use keyword substring search
        if is_mega_category:
            if not mega_keywords:
                mega_keywords = self._mega_categories.get_keywords_for_category(category_name)
            if mega_keywords:
                self._search_and_jump_to_mega_keywords(category_name, mega_keywords)
            else:
                self._status.showMessage(f"Brak słów kluczowych dla kategorii: {category_name}", 3000)
            return

        # For Top 10 categories – use word matching with the base category keyword.
        # E.g. clicking "KRZES" finds all markers containing the WORD "KRZES".
        self._search_and_jump_to_keyword(category_name)
    
    def _on_main_suggestion_clicked(self, index: int) -> None:
        """Handle click on a suggestion label in the main window.
        
        Args:
            index: 0 for first suggestion, 1 for second
        """
        # Suggestions are disabled
        return
        # For suggestions, find all markers containing this keyword
        self._search_and_jump_to_keyword(keyword)
    
    @QtCore.Slot(str)
    def _on_suggestion_clicked(self, keyword: str) -> None:
        """Handle click on a suggestion from MarkerInfoWindow.
        
        Args:
            keyword: The keyword to search for
        """
        if not keyword:
            return
        
        _LOGGER.debug(f"Suggestion clicked: {keyword}")
        # Use word matching for suggestions
        self._search_and_jump_to_keyword(keyword)

    def _search_and_jump_to_category(self, display_query: str, keywords: list[str], base_keyword: str | None = None) -> None:
        """Search for markers matching keywords and jump to first one."""
        if not self._cached_markers:
            self._status.showMessage("Brak markerów do przeszukania", 3000)
            return
        
        # Find all markers matching any of the keywords
        matching_markers = []
        
        # Convert keywords to lowercase set for fast lookup
        keywords_lower = {kw.lower() for kw in keywords}
        
        for marker in self._cached_markers:
            name = getattr(marker, "name", "") or ""
            name_lower = name.lower()
            
            # Exact match - marker name must match one of the keywords exactly
            if name_lower in keywords_lower:
                matching_markers.append(marker)
        
        if not matching_markers:
            self._status.showMessage(f"Nie znaleziono markerów dla: {display_query}", 3000)
            return

        def get_start_time(marker: Any) -> int:
            try:
                start = getattr(marker, "start_time", None)
                if start is not None:
                    return int(start)
            except (ValueError, TypeError):
                pass
            return 0

        matching_markers = sorted(matching_markers, key=get_start_time)
        
        # Save search state (same as in _on_search_accepted)
        self._filtered_markers = matching_markers
        self._current_search_index = 0
        self._search_query = display_query
        self._nav_wrap_pending = False
        if result == "missing":
            if self._filtered_markers:
                self._filtered_markers.pop(0)
            if not self._filtered_markers:
                self._status.showMessage("Brak dostępnych markerów do przeskoczenia", 4000)
                return
            self._current_search_index = -1
            self.go_to_next_marker()
            return
        if result != "success":
            return
        
        # Show count
        if len(matching_markers) > 1:
            self._status.showMessage(
                f"'{display_query}': {len(matching_markers)} markerów. Użyj Ctrl+← → aby przechodzić.",
                6000
            )
        else:
            self._status.showMessage(f"'{display_query}': 1 marker", 4000)

    def _search_and_jump_to_mega_keywords(self, category_name: str, keywords: list[str]) -> None:
        """Search for markers containing any of the mega category keywords (substring match)."""
        if not self._cached_markers:
            self._status.showMessage("Brak markerów do przeszukania", 3000)
            return
        
        matching_markers = []
        keywords_lower = [kw.lower() for kw in keywords]
        
        for marker in self._cached_markers:
            name = getattr(marker, "name", "") or ""
            name_lower = name.lower()
            
            # Check if any keyword is a substring of the marker name
            for kw in keywords_lower:
                if kw in name_lower:
                    matching_markers.append(marker)
                    break  # Don't add same marker multiple times
        
        if not matching_markers:
            self._status.showMessage(f"Nie znaleziono markerów dla kategorii: {category_name}", 3000)
            return
        
        # Sort by timeline position (start_time)
        def get_start_time(marker: Any) -> int:
            try:
                start = getattr(marker, "start_time", None)
                if start is not None:
                    return int(start)
            except (ValueError, TypeError):
                pass
            return 0

        matching_markers = sorted(matching_markers, key=get_start_time)
        
        # Save search state
        self._filtered_markers = matching_markers
        self._current_search_index = 0
        self._search_query = category_name
        self._nav_wrap_pending = False
        self._refresh_planner_info_overlay()

        result = self._jump_to_marker(matching_markers[0])
        if result == "missing":
            if self._filtered_markers:
                self._filtered_markers.pop(0)
            if not self._filtered_markers:
                self._status.showMessage("Brak dostępnych markerów do przeskoczenia", 4000)
                return
            self._current_search_index = -1
            self.go_to_next_marker()
            return
        if result != "success":
            return
        self._update_marker_info_window(immediate=True)
        if len(matching_markers) > 1:
            self._status.showMessage(
                f"'{category_name}': {len(matching_markers)} markerów. Użyj Ctrl+\u2190 \u2192 aby przechodzić.",
                6000
            )
        else:
            self._status.showMessage(f"'{category_name}': 1 marker", 4000)

    def _search_and_jump_to_keyword(self, keyword: str) -> None:
        """Search for markers whose category keyword matches and jump to first one."""
        if not self._cached_markers:
            self._status.showMessage("Brak markerów do przeszukania", 3000)
            return
        
        keyword_lower = keyword.lower()
        matching_markers = []
        
        for marker in self._cached_markers:
            name = getattr(marker, "name", "") or ""
            # Use get_category_keyword for accurate category matching
            # (handles H patterns, D/UD/U prefixes, etc. — same logic as top-10 list)
            cat = get_category_keyword(name)
            if cat is not None and cat.lower() == keyword_lower:
                matching_markers.append(marker)
        
        if not matching_markers:
            self._status.showMessage(f"Nie znaleziono markerów dla: {keyword}", 3000)
            return
        
        # Save search state
        self._filtered_markers = matching_markers
        self._current_search_index = 0
        self._search_query = keyword
        self._nav_wrap_pending = False
        self._refresh_planner_info_overlay()

        result = self._jump_to_marker(matching_markers[0])
        if result == "missing":
            if self._filtered_markers:
                self._filtered_markers.pop(0)
            if not self._filtered_markers:
                self._status.showMessage("Brak dostępnych markerów do przeskoczenia", 4000)
                return
            self._current_search_index = -1
            self.go_to_next_marker()
            return
        if result != "success":
            return
        
        self._update_marker_info_window(immediate=True)
        # Show count
        if len(matching_markers) > 1:
            self._status.showMessage(
                f"'{keyword}': {len(matching_markers)} markerów. Użyj Ctrl+\u2190 \u2192 aby przechodzić.",
                6000
            )
        else:
            self._status.showMessage(f"'{keyword}': 1 marker", 4000)


class ClickableLabel(QtWidgets.QLabel):
    """Label that can be clicked and emits a signal."""
    clicked = QtCore.Signal()
    
    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class MarkerInfoWindow(QtWidgets.QWidget):
    """Floating, semi-transparent window showing markers around playhead position."""
    
    window_closed = QtCore.Signal()

    def __init__(
        self,
        ptsl_client: MarkerClient,
        command_error_type: Type[BaseException],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ptsl_client = ptsl_client
        self._command_error_type = command_error_type

        # Make window frameless but keep it on top
        self.setWindowFlags(
            QtCore.Qt.WindowType.Window
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )

        # Set 50% transparency
        self._current_opacity = 0.5
        self._flash_white = False
        self._label_font_size = 12
        self._suggestion_color_normal = "#98FB98"
        self._suggestion_color_flash = "#0f4f0f"
        self.setWindowOpacity(self._current_opacity)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)

        # Load saved geometry or use defaults
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerInfoWindow")
        saved_geometry = settings.value("geometry")
        if saved_geometry:
            self.restoreGeometry(saved_geometry)
        else:
            self.resize(300, 240)
        self._ensure_visible_on_screen(parent)
            
        self._horizontal_layout: bool = bool(settings.value("horizontal_layout", False, type=bool))

        # Set background color first
        self.setStyleSheet("""
            QLabel {
                color: white;
                padding: 1px;
            }
        """)

        # Create main layout
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(4)

        # Container for all markers (allows switching layout for all)
        self._markers_container = QtWidgets.QWidget()
        self._markers_container.setStyleSheet("background-color: transparent;")
        self._markers_layout = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.TopToBottom, self._markers_container)
        self._markers_layout.setContentsMargins(0, 0, 0, 0)
        self._markers_layout.setSpacing(4)
        main_layout.addWidget(self._markers_container)

        # Left markers section (before playhead) - up to 2
        self._left_labels: list[QtWidgets.QLabel] = []
        for i in range(2):
            label = QtWidgets.QLabel("-")
            label.setWordWrap(True)
            self._markers_layout.addWidget(label)
            self._left_labels.append(label)

        # Separator line (horizontal by default, will switch to vertical in horizontal layout)
        self._separator = QtWidgets.QFrame()
        self._separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        self._separator.setFrameShadow(QtWidgets.QFrame.Shadow.Sunken)
        self._separator.setStyleSheet("background-color: rgb(100, 100, 100);")
        self._separator.setFixedHeight(2)
        self._markers_layout.addWidget(self._separator)

        # Right markers section (after playhead) - up to 6
        self._right_labels: list[QtWidgets.QLabel] = []
        for i in range(6):
            label = QtWidgets.QLabel("-")
            label.setWordWrap(True)
            self._markers_layout.addWidget(label)
            self._right_labels.append(label)
        
        # Second separator before suggestions (white)
        self._suggestion_separator = QtWidgets.QFrame()
        self._suggestion_separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        self._suggestion_separator.setStyleSheet("background-color: white;")
        self._suggestion_separator.setFixedHeight(2)
        self._markers_layout.addWidget(self._suggestion_separator)
        self._suggestion_separator.hide()
        
        # Suggestion labels - part of markers_layout so they flow with markers (not clickable here)
        self._suggestion_labels: list[QtWidgets.QLabel] = []
        self._suggestion_items: list[tuple[str, bool]] = []  # (name, is_done) — stored for style re-apply
        for i in range(3):  # current (done) + 2 upcoming
            label = QtWidgets.QLabel("—")
            label.setStyleSheet("""
                QLabel {
                    color: #98FB98;
                    font-weight: bold;
                    background-color: transparent;
                    padding: 1px;
                }
            """)
            label.setWordWrap(True)
            label.hide()
            self._markers_layout.addWidget(label)
            self._suggestion_labels.append(label)
            
        self._update_layout_direction()
        self._apply_label_styles()

        main_layout.addStretch(1)

        self._drag_position: QtCore.QPoint | None = None

    def _ensure_visible_on_screen(self, parent: QtWidgets.QWidget | None) -> None:
        """Keep the window on a visible screen (avoids off-screen restores)."""
        try:
            screens = QtGui.QGuiApplication.screens() or []
            frame = self.frameGeometry()
            for screen in screens:
                if screen.availableGeometry().intersects(frame):
                    return
            target = None
            if parent is not None:
                target = parent.frameGeometry().center()
            elif screens:
                target = screens[0].availableGeometry().center()
            if target is not None:
                self.move(target - self.rect().center())
        except Exception as exc:
            _LOGGER.debug("Could not normalize marker window position: %s", exc)

    def _update_layout_direction(self) -> None:
        """Update layout direction based on settings."""
        direction = QtWidgets.QBoxLayout.Direction.LeftToRight if self._horizontal_layout else QtWidgets.QBoxLayout.Direction.TopToBottom
        self._markers_layout.setDirection(direction)
        
        # Update separator orientation
        if self._horizontal_layout:
            self._separator.setFrameShape(QtWidgets.QFrame.Shape.VLine)
            self._separator.setFixedHeight(16777215)  # Remove height constraint
            self._separator.setFixedWidth(2)
            self._suggestion_separator.setFrameShape(QtWidgets.QFrame.Shape.VLine)
            self._suggestion_separator.setFixedHeight(16777215)
            self._suggestion_separator.setFixedWidth(2)
        else:
            self._separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
            self._separator.setFixedWidth(16777215)  # Remove width constraint
            self._separator.setFixedHeight(2)
            self._suggestion_separator.setFrameShape(QtWidgets.QFrame.Shape.HLine)
            self._suggestion_separator.setFixedWidth(16777215)
            self._suggestion_separator.setFixedHeight(2)
        
        # Adjust alignment if needed
        if self._horizontal_layout:
            for label in self._left_labels + self._right_labels + self._suggestion_labels:
                label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        else:
            for label in self._left_labels + self._right_labels + self._suggestion_labels:
                label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)

    def contextMenuEvent(self, event: QtGui.QContextMenuEvent) -> None:
        menu = QtWidgets.QMenu(self)
        
        layout_action = menu.addAction("Układ poziomy (wszystkie markery)")
        layout_action.setCheckable(True)
        layout_action.setChecked(self._horizontal_layout)
        layout_action.triggered.connect(self._toggle_layout)
        
        menu.exec(event.globalPos())

    def _toggle_layout(self, checked: bool) -> None:
        self._horizontal_layout = checked
        self._update_layout_direction()
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerInfoWindow")
        settings.setValue("horizontal_layout", checked)
        # Force update to refresh alignment/size
        self.update()

    def update_markers(self, left_markers: list[str], right_markers: list[str]) -> None:
        """Update the displayed marker names.
        Args:
            left_markers: Up to 2 markers before playhead
            right_markers: Up to 4-6 markers after playhead
        """
        # Update left side (before playhead)
        for i, label in enumerate(self._left_labels):
            if i < len(left_markers) and left_markers[i]:
                label.setText(left_markers[i])
                label.show()
            else:
                label.setText("-")
                label.hide()

        # Update right side (after playhead)
        for i, label in enumerate(self._right_labels):
            if i < len(right_markers) and right_markers[i]:
                label.setText(right_markers[i])
                label.show()
            else:
                label.setText("-")
                label.hide()
        
        self._adjust_font_size()

    def _adjust_font_size(self) -> None:
        """Adjust font size based on window size."""
        width = self.width()
        height = self.height()
        
        # Calculate font size based on window dimensions - larger and more readable
        font_size = max(12, min(int(height / 12), int(width / 12)))
        self._label_font_size = font_size
        self._apply_label_styles()

    def _apply_label_styles(self) -> None:
        """Apply current flash colors and font size to all labels."""
        main_color = "#111111" if self._flash_white else "white"
        suggestion_color = self._suggestion_color_flash if self._flash_white else self._suggestion_color_normal
        base_style = f"color: {main_color}; font-size: {self._label_font_size}pt; font-weight: 500; padding: 2px;"
        # Left labels = context markers before playhead — plain style, no strikethrough.
        for label in self._left_labels:
            label.setStyleSheet(base_style)
        for label in self._right_labels:
            label.setStyleSheet(base_style)
        # Suggestion labels: re-apply per-item styles stored from the last update_suggestions() call.
        suggestion_style = f"color: {suggestion_color}; font-size: {self._label_font_size}pt; font-weight: bold; padding: 2px;"
        for i, label in enumerate(self._suggestion_labels):
            if i < len(self._suggestion_items) and label.isVisible():
                _, is_done = self._suggestion_items[i]
                if is_done:
                    done_color = "#444444" if self._flash_white else "#888888"
                    label.setStyleSheet(
                        f"color: {done_color}; font-size: {self._label_font_size}pt; "
                        f"padding: 2px; text-decoration: line-through;"
                    )
                else:
                    label.setStyleSheet(suggestion_style)
            else:
                label.setStyleSheet(suggestion_style)

    def set_transparency(self, value: float) -> None:
        clamped = max(0.2, min(1.0, value))
        self._current_opacity = clamped
        self.setWindowOpacity(clamped)
        self.update()  # Refresh paintEvent to update background alpha

    def set_flash_white(self, flash: bool) -> None:
        if self._flash_white == flash:
            return
        self._flash_white = flash
        self._apply_label_styles()
        self.update()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        """Allow window dragging."""
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._drag_position = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        """Handle window dragging."""
        if event.buttons() == QtCore.Qt.MouseButton.LeftButton and self._drag_position is not None:
            self.move(event.globalPosition().toPoint() - self._drag_position)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._drag_position = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)
    
    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Save window geometry before closing."""
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerInfoWindow")
        settings.setValue("geometry", self.saveGeometry())
        self.window_closed.emit()
        super().closeEvent(event)
    
    def moveEvent(self, event: QtGui.QMoveEvent) -> None:
        """Save geometry when moved."""
        super().moveEvent(event)
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerInfoWindow")
        settings.setValue("geometry", self.saveGeometry())
    
    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        """Save geometry when resized."""
        super().resizeEvent(event)
        self._adjust_font_size()
        settings = QtCore.QSettings("MarkerAnalysisTool", "MarkerInfoWindow")
        settings.setValue("geometry", self.saveGeometry())

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        
        # Draw rounded background - use full opacity (255) when opacity is 1.0
        rect = self.rect()
        if self._flash_white:
            painter.setBrush(QtGui.QColor(255, 255, 255, 255))
            painter.setPen(QtGui.QPen(QtGui.QColor(0, 0, 0), 2))
        else:
            bg_alpha = 255 if self._current_opacity >= 1.0 else 230
            painter.setBrush(QtGui.QColor(40, 40, 40, bg_alpha))
            painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 80), 1))
        painter.drawRoundedRect(rect, 10, 10)
    
    def update_suggestions(self, suggestions: list[tuple[str, bool]]) -> None:
        """Update the suggestion labels with next search/plan markers.

        Args:
            suggestions: List of (marker_name, is_done) tuples.
                         is_done=True displays the name with strikethrough (already visited).
        """
        self._suggestion_items = list(suggestions)
        if not suggestions:
            self._suggestion_separator.hide()
            for label in self._suggestion_labels:
                label.hide()
            self._adjust_font_size()
            return

        suggestion_color = self._suggestion_color_flash if self._flash_white else self._suggestion_color_normal
        suggestion_style = f"color: {suggestion_color}; font-size: {self._label_font_size}pt; font-weight: bold; padding: 2px;"
        self._suggestion_separator.show()
        for i, label in enumerate(self._suggestion_labels):
            if i < len(suggestions):
                name, is_done = suggestions[i]
                if not name:
                    label.hide()
                    continue
                if is_done:
                    done_color = "#444444" if self._flash_white else "#888888"
                    label.setStyleSheet(
                        f"color: {done_color}; font-size: {self._label_font_size}pt; "
                        f"padding: 2px; text-decoration: line-through;"
                    )
                    label.setText(f"✓ {name}")
                else:
                    label.setStyleSheet(suggestion_style)
                    label.setText(f"▸ {name}")
                label.show()
            else:
                label.hide()
        self._adjust_font_size()


class MegaCategoriesDialog(QtWidgets.QDialog):
    """Dialog for editing mega categories configuration."""
    
    def __init__(self, config: MegaCategoriesConfig, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self._config = config
        self.setWindowTitle("Konfiguracja Mega Kategorii")
        self.resize(700, 500)
        
        layout = QtWidgets.QVBoxLayout(self)
        
        # Info label
        info = QtWidgets.QLabel(
            "Edytuj kategorie do grupowania markerów. Słowa w cudzysłowie \"\" muszą być dokładnym dopasowaniem.\n"
            "Inne słowa są wyszukiwane jako część nazwy markera."
        )
        info.setWordWrap(True)
        layout.addWidget(info)
        
        # Category editor
        self._category_tabs = QtWidgets.QTabWidget()
        self._editors: dict[str, tuple[QtWidgets.QTextEdit, QtWidgets.QTextEdit]] = {}
        
        for category_name, category_data in config.categories.items():
            tab = QtWidgets.QWidget()
            tab_layout = QtWidgets.QVBoxLayout(tab)
            
            # Substring keywords
            tab_layout.addWidget(QtWidgets.QLabel("Słowa kluczowe (część nazwy):"))
            keywords_edit = QtWidgets.QTextEdit()
            keywords_edit.setPlaceholderText("Wpisz słowa, każde w nowej linii")
            keywords_edit.setPlainText("\n".join(category_data.get("keywords", [])))
            keywords_edit.setMaximumHeight(150)
            tab_layout.addWidget(keywords_edit)
            
            # Exact keywords
            tab_layout.addWidget(QtWidgets.QLabel("Dokładne dopasowanie (otocz cudzysłowem):"))
            exact_edit = QtWidgets.QTextEdit()
            exact_edit.setPlaceholderText('Wpisz słowa, każde w nowej linii, np: "je"')
            exact_keywords = [f'"{kw}"' for kw in category_data.get("exact_keywords", [])]
            exact_edit.setPlainText("\n".join(exact_keywords))
            exact_edit.setMaximumHeight(100)
            tab_layout.addWidget(exact_edit)
            
            tab_layout.addStretch()
            
            self._category_tabs.addTab(tab, category_name)
            self._editors[category_name] = (keywords_edit, exact_edit)
        
        layout.addWidget(self._category_tabs)
        
        # Buttons
        button_layout = QtWidgets.QHBoxLayout()
        
        reset_button = QtWidgets.QPushButton("Przywróć domyślne")
        reset_button.clicked.connect(self._reset_to_defaults)
        button_layout.addWidget(reset_button)
        
        button_layout.addStretch()
        
        save_button = QtWidgets.QPushButton("Zapisz")
        save_button.clicked.connect(self.accept)
        button_layout.addWidget(save_button)
        
        cancel_button = QtWidgets.QPushButton("Anuluj")
        cancel_button.clicked.connect(self.reject)
        button_layout.addWidget(cancel_button)
        
        layout.addLayout(button_layout)
    
    def _reset_to_defaults(self) -> None:
        """Reset all categories to defaults."""
        reply = QtWidgets.QMessageBox.question(
            self,
            "Przywróć domyślne",
            "Czy na pewno chcesz przywrócić domyślne kategorie? Obecne ustawienia zostaną utracone.",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No
        )
        
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self._config.reset_to_defaults()
            self.reject()  # Close dialog, user needs to reopen to see defaults
            QtWidgets.QMessageBox.information(self, "Gotowe", "Przywrócono domyślne kategorie.")
    
    def accept(self) -> None:
        """Save configuration and close."""
        # Update config from editors
        for category_name, (keywords_edit, exact_edit) in self._editors.items():
            # Parse keywords
            keywords_text = keywords_edit.toPlainText().strip()
            keywords = [line.strip() for line in keywords_text.split("\n") if line.strip()]
            
            # Parse exact keywords (remove quotes)
            exact_text = exact_edit.toPlainText().strip()
            exact_keywords = []
            for line in exact_text.split("\n"):
                line = line.strip()
                if line:
                    # Remove quotes if present
                    cleaned = line.strip('"').strip("'")
                    if cleaned:
                        exact_keywords.append(cleaned)
            
            self._config.categories[category_name] = {
                "keywords": keywords,
                "exact_keywords": exact_keywords
            }
        
        # Save to file
        self._config.save()
        super().accept()


class DragSelectListWidget(QtWidgets.QListWidget):
    """List widget supporting drag-to-select functionality."""
    
    def __init__(self, parent: QtWidgets.QWidget | None = None):
        super().__init__(parent)
        self._is_dragging = False
        self._drag_start_state = None
        self._last_toggled_item = None
        self.setMouseTracking(True)
    
    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        """Start drag selection."""
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            item = self.itemAt(event.pos())
            if item and item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable:
                # Toggle the clicked item and remember the state for dragging
                current_state = item.checkState()
                new_state = (QtCore.Qt.CheckState.Unchecked 
                           if current_state == QtCore.Qt.CheckState.Checked 
                           else QtCore.Qt.CheckState.Checked)
                
                # Block signals temporarily to prevent double-toggle
                item.setCheckState(new_state)
                
                self._is_dragging = True
                self._drag_start_state = new_state
                self._last_toggled_item = item
                
                # Don't call super to avoid default checkbox handling
                event.accept()
                return
        
        super().mousePressEvent(event)
    
    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        """Continue drag selection."""
        if self._is_dragging and self._drag_start_state is not None:
            item = self.itemAt(event.pos())
            if item and item.flags() & QtCore.Qt.ItemFlag.ItemIsUserCheckable:
                # Apply the same state as the initial click, but only if different item
                if item != self._last_toggled_item and item.checkState() != self._drag_start_state:
                    item.setCheckState(self._drag_start_state)
                    self._last_toggled_item = item
        super().mouseMoveEvent(event)
    
    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        """End drag selection."""
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._is_dragging = False
            self._drag_start_state = None
            self._last_toggled_item = None
        super().mouseReleaseEvent(event)


