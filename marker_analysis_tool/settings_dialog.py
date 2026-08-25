"""
Settings dialog for configuring hotkeys and other options.
"""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from .hotkey_manager import HotkeyBinding, HotkeySettings, KEY_CODES, CGEVENT_AVAILABLE
from .mega_categories import MegaCategoriesConfig, DEFAULT_MEGA_CATEGORIES
from .cue_config import CueMessagesConfig, CueMessageBinding
from .cue_overlay import get_available_screens
from .analysis import get_h_patterns, set_h_patterns, save_h_patterns, DEFAULT_H_PATTERNS
from . import log_utils

_LOGGER = logging.getLogger(__name__)


class HotkeyEditWidget(QtWidgets.QWidget):
    """Widget for editing a single hotkey binding."""
    
    changed = QtCore.Signal()
    
    def __init__(self, label: str, binding: HotkeyBinding, parent=None):
        super().__init__(parent)
        self._binding = binding
        self._recording = False
        
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        
        # Enable toggle per shortcut
        self._enabled_cb = QtWidgets.QCheckBox("Aktywny")
        self._enabled_cb.setChecked(binding.enabled)
        self._enabled_cb.toggled.connect(self._on_enabled_toggled)
        layout.addWidget(self._enabled_cb)
        
        # Label
        self._label = QtWidgets.QLabel(label)
        self._label.setMinimumWidth(150)
        layout.addWidget(self._label)
        
        # Hotkey display/edit button
        self._hotkey_btn = QtWidgets.QPushButton(binding.display_string())
        self._hotkey_btn.setMinimumWidth(200)
        self._hotkey_btn.setCheckable(True)
        self._hotkey_btn.clicked.connect(self._on_button_clicked)
        self._hotkey_btn.setStyleSheet("""
            QPushButton {
                background-color: #2b2b2b;
                color: #ffffff;
                border: 2px solid #555;
                padding: 8px 12px;
                font-family: Menlo, Monaco, 'Courier New', monospace;
                font-size: 12pt;
            }
            QPushButton:checked {
                border: 2px solid #ff9500;
                background-color: #3a3a3a;
            }
            QPushButton:hover {
                border: 2px solid #888;
            }
        """)
        layout.addWidget(self._hotkey_btn)
        
        # Consume checkbox
        self._consume_cb = QtWidgets.QCheckBox("Blokuj dla innych")
        self._consume_cb.setToolTip(
            "Gdy zaznaczone, skrót nie zostanie przekazany do innych aplikacji (np. Pro Tools)"
        )
        self._consume_cb.setChecked(binding.consume)
        self._consume_cb.toggled.connect(self._on_consume_changed)
        layout.addWidget(self._consume_cb)
        
        # Pro Tools only checkbox
        self._protools_only_cb = QtWidgets.QCheckBox("Tylko Pro Tools")
        self._protools_only_cb.setToolTip(
            "Gdy zaznaczone, skrót działa tylko gdy Pro Tools jest aktywną aplikacją"
        )
        self._protools_only_cb.setChecked(binding.protools_only)
        self._protools_only_cb.toggled.connect(self._on_protools_only_changed)
        layout.addWidget(self._protools_only_cb)
        
        layout.addStretch()
        
        # Clear button
        clear_btn = QtWidgets.QPushButton("✕")
        clear_btn.setFixedSize(30, 30)
        clear_btn.setToolTip("Wyczyść skrót")
        clear_btn.clicked.connect(self._clear_binding)
        layout.addWidget(clear_btn)

        self._set_controls_enabled(binding.enabled)
    
    @property
    def binding(self) -> HotkeyBinding:
        return self._binding
    
    def _on_button_clicked(self, checked: bool):
        """Start or stop recording hotkey."""
        if checked:
            if not self._binding.enabled:
                self._hotkey_btn.setChecked(False)
                return
            self._recording = True
            self._hotkey_btn.setText("Naciśnij klawisz...")
            self._hotkey_btn.setFocus()
            # Install event filter
            self._hotkey_btn.installEventFilter(self)
        else:
            self._stop_recording()
    
    def _stop_recording(self):
        """Stop recording and update display."""
        self._recording = False
        self._hotkey_btn.setChecked(False)
        self._update_hotkey_button_text()
        self._hotkey_btn.removeEventFilter(self)
    
    def eventFilter(self, obj, event: QtCore.QEvent) -> bool:
        """Capture key press when recording."""
        if not self._recording:
            return False
        
        if event.type() == QtCore.QEvent.Type.KeyPress:
            key_event = event
            
            # Ignore lone modifier keys
            if key_event.key() in (
                QtCore.Qt.Key.Key_Control,
                QtCore.Qt.Key.Key_Shift,
                QtCore.Qt.Key.Key_Alt,
                QtCore.Qt.Key.Key_Meta,
                QtCore.Qt.Key.Key_AltGr,
            ):
                return True
            
            # Escape cancels
            if key_event.key() == QtCore.Qt.Key.Key_Escape:
                self._stop_recording()
                return True
            
            # Get modifiers - on macOS Qt swaps Command and Control:
            # ControlModifier = Command key (⌘) on macOS
            # MetaModifier = Control key (^) on macOS
            # This is opposite to what the names suggest!
            import platform
            modifiers = key_event.modifiers()
            if platform.system() == 'Darwin':
                # macOS: Qt swaps these
                cmd = bool(modifiers & QtCore.Qt.KeyboardModifier.ControlModifier)  # Actually Command ⌘
                ctrl = bool(modifiers & QtCore.Qt.KeyboardModifier.MetaModifier)    # Actually Control ^
            else:
                # Windows/Linux: normal mapping
                cmd = bool(modifiers & QtCore.Qt.KeyboardModifier.MetaModifier)
                ctrl = bool(modifiers & QtCore.Qt.KeyboardModifier.ControlModifier)
            alt = bool(modifiers & QtCore.Qt.KeyboardModifier.AltModifier)   # Option ⌥
            shift = bool(modifiers & QtCore.Qt.KeyboardModifier.ShiftModifier)
            
            _LOGGER.info(f"Key recorded: key={key_event.key()} cmd={cmd} alt={alt} ctrl={ctrl} shift={shift}")
            
            # Convert Qt key to our key name
            key_name = self._qt_key_to_name(key_event.key())
            if key_name:
                self._binding = HotkeyBinding(
                    key=key_name,
                    enabled=self._binding.enabled,
                    cmd=cmd,
                    alt=alt,
                    ctrl=ctrl,
                    shift=shift,
                    consume=self._consume_cb.isChecked(),
                    protools_only=self._protools_only_cb.isChecked()
                )
                self._stop_recording()
                self.changed.emit()
                return True
        
        return False
    
    def _qt_key_to_name(self, qt_key: int) -> str | None:
        """Convert Qt key code to our key name."""
        # Letters
        if QtCore.Qt.Key.Key_A <= qt_key <= QtCore.Qt.Key.Key_Z:
            return chr(ord('a') + qt_key - QtCore.Qt.Key.Key_A)
        
        # Numbers
        if QtCore.Qt.Key.Key_0 <= qt_key <= QtCore.Qt.Key.Key_9:
            return chr(ord('0') + qt_key - QtCore.Qt.Key.Key_0)
        
        # Special keys mapping
        special_keys = {
            QtCore.Qt.Key.Key_Space: 'space',
            QtCore.Qt.Key.Key_Return: 'return',
            QtCore.Qt.Key.Key_Enter: 'return',
            QtCore.Qt.Key.Key_Tab: 'tab',
            QtCore.Qt.Key.Key_Backspace: 'delete',
            QtCore.Qt.Key.Key_Left: 'left',
            QtCore.Qt.Key.Key_Right: 'right',
            QtCore.Qt.Key.Key_Up: 'up',
            QtCore.Qt.Key.Key_Down: 'down',
            QtCore.Qt.Key.Key_F1: 'f1',
            QtCore.Qt.Key.Key_F2: 'f2',
            QtCore.Qt.Key.Key_F3: 'f3',
            QtCore.Qt.Key.Key_F4: 'f4',
            QtCore.Qt.Key.Key_F5: 'f5',
            QtCore.Qt.Key.Key_F6: 'f6',
            QtCore.Qt.Key.Key_F7: 'f7',
            QtCore.Qt.Key.Key_F8: 'f8',
            QtCore.Qt.Key.Key_F9: 'f9',
            QtCore.Qt.Key.Key_F10: 'f10',
            QtCore.Qt.Key.Key_F11: 'f11',
            QtCore.Qt.Key.Key_F12: 'f12',
            QtCore.Qt.Key.Key_Home: 'home',
            QtCore.Qt.Key.Key_End: 'end',
            QtCore.Qt.Key.Key_PageUp: 'pageup',
            QtCore.Qt.Key.Key_PageDown: 'pagedown',
            QtCore.Qt.Key.Key_BracketLeft: '[',
            QtCore.Qt.Key.Key_BracketRight: ']',
            QtCore.Qt.Key.Key_Backslash: '\\',
            QtCore.Qt.Key.Key_Semicolon: ';',
            QtCore.Qt.Key.Key_Apostrophe: "'",
            QtCore.Qt.Key.Key_Comma: ',',
            QtCore.Qt.Key.Key_Period: '.',
            QtCore.Qt.Key.Key_Slash: '/',
            QtCore.Qt.Key.Key_Minus: '-',
            QtCore.Qt.Key.Key_Equal: '=',
            QtCore.Qt.Key.Key_QuoteLeft: '`',
        }
        
        return special_keys.get(qt_key)
    
    def _on_consume_changed(self, checked: bool):
        """Update consume flag."""
        self._binding = HotkeyBinding(
            key=self._binding.key,
            enabled=self._binding.enabled,
            cmd=self._binding.cmd,
            alt=self._binding.alt,
            ctrl=self._binding.ctrl,
            shift=self._binding.shift,
            consume=checked,
            protools_only=self._protools_only_cb.isChecked()
        )
        self.changed.emit()
    
    def _on_protools_only_changed(self, checked: bool):
        """Update protools_only flag."""
        self._binding = HotkeyBinding(
            key=self._binding.key,
            enabled=self._binding.enabled,
            cmd=self._binding.cmd,
            alt=self._binding.alt,
            ctrl=self._binding.ctrl,
            shift=self._binding.shift,
            consume=self._consume_cb.isChecked(),
            protools_only=checked
        )
        self.changed.emit()
    
    def _clear_binding(self):
        """Clear the hotkey binding."""
        self._binding = HotkeyBinding(
            key='',
            enabled=self._binding.enabled,
            consume=self._consume_cb.isChecked(),
            protools_only=self._protools_only_cb.isChecked()
        )
        self._update_hotkey_button_text()
        self.changed.emit()

    def _on_enabled_toggled(self, checked: bool) -> None:
        """Enable/disable this hotkey without losing its key."""
        self._binding.enabled = checked
        self._set_controls_enabled(checked)
        self._update_hotkey_button_text()
        self.changed.emit()

    def _set_controls_enabled(self, enabled: bool) -> None:
        """Toggle controls availability based on enabled state."""
        if not enabled and self._recording:
            self._stop_recording()
        self._hotkey_btn.setEnabled(enabled)
        self._consume_cb.setEnabled(enabled)
        self._protools_only_cb.setEnabled(enabled)

    def _update_hotkey_button_text(self) -> None:
        """Refresh button label based on current binding state."""
        self._hotkey_btn.setText(self._binding.display_string())


class CueMessageEditor(QtWidgets.QFrame):
    """Widget for editing a single cue message configuration."""
    
    changed = QtCore.Signal()
    
    def __init__(self, label: str, cue: CueMessageBinding, parent=None):
        super().__init__(parent)
        self._cue = cue
        self._recording = False
        
        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setStyleSheet("""
            QFrame {
                background-color: #2a2a2a;
                border: 1px solid #444;
                border-radius: 8px;
                padding: 10px;
            }
        """)
        
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setSpacing(8)
        
        # Header with enable checkbox and label
        header_layout = QtWidgets.QHBoxLayout()
        
        self._enable_cb = QtWidgets.QCheckBox(label)
        self._enable_cb.setChecked(cue.enabled)
        self._enable_cb.setStyleSheet("font-weight: bold; font-size: 11pt;")
        self._enable_cb.toggled.connect(self._on_enable_changed)
        header_layout.addWidget(self._enable_cb)
        
        header_layout.addStretch()
        
        # Color picker button
        self._color_btn = QtWidgets.QPushButton()
        self._color_btn.setFixedSize(30, 30)
        self._color_btn.setToolTip("Wybierz kolor komunikatu")
        self._update_color_button()
        self._color_btn.clicked.connect(self._pick_color)
        header_layout.addWidget(self._color_btn)
        
        main_layout.addLayout(header_layout)
        
        # Content grid
        content_layout = QtWidgets.QGridLayout()
        content_layout.setSpacing(8)
        
        # Row 1: Text input
        content_layout.addWidget(QtWidgets.QLabel("Tekst:"), 0, 0)
        self._text_edit = QtWidgets.QLineEdit(cue.text)
        self._text_edit.setPlaceholderText("np. DALEJ, STOP, POWTÓRZ")
        self._text_edit.textChanged.connect(self._on_text_changed)
        content_layout.addWidget(self._text_edit, 0, 1, 1, 2)
        
        # Row 2: Hotkey
        content_layout.addWidget(QtWidgets.QLabel("Skrót:"), 1, 0)
        self._hotkey_btn = QtWidgets.QPushButton(self._display_hotkey())
        self._hotkey_btn.setMinimumWidth(150)
        self._hotkey_btn.setCheckable(True)
        self._hotkey_btn.clicked.connect(self._on_hotkey_clicked)
        self._hotkey_btn.setStyleSheet("""
            QPushButton {
                background-color: #333;
                color: #fff;
                border: 2px solid #555;
                padding: 6px 12px;
                font-family: Menlo, Monaco, monospace;
            }
            QPushButton:checked {
                border-color: #ff9500;
                background-color: #3a3a3a;
            }
        """)
        content_layout.addWidget(self._hotkey_btn, 1, 1)
        
        # Row 2: Options (consume and protools_only)
        options_layout = QtWidgets.QHBoxLayout()
        
        self._consume_cb = QtWidgets.QCheckBox("Blokuj dla innych")
        self._consume_cb.setToolTip("Gdy zaznaczone, skrót nie zostanie przekazany do innych aplikacji")
        self._consume_cb.setChecked(cue.consume)
        self._consume_cb.toggled.connect(self._on_consume_changed)
        options_layout.addWidget(self._consume_cb)
        
        self._protools_only_cb = QtWidgets.QCheckBox("Tylko Pro Tools")
        self._protools_only_cb.setToolTip("Gdy zaznaczone, skrót działa tylko gdy Pro Tools jest aktywny")
        self._protools_only_cb.setChecked(cue.protools_only)
        self._protools_only_cb.toggled.connect(self._on_protools_only_changed)
        options_layout.addWidget(self._protools_only_cb)
        
        options_layout.addStretch()
        content_layout.addLayout(options_layout, 1, 2)
        
        # Row 3: Screen selector
        content_layout.addWidget(QtWidgets.QLabel("Monitor:"), 2, 0)
        self._screen_combo = QtWidgets.QComboBox()
        self._populate_screens()
        self._screen_combo.setCurrentIndex(min(cue.screen_index, self._screen_combo.count() - 1))
        self._screen_combo.currentIndexChanged.connect(self._on_screen_changed)
        content_layout.addWidget(self._screen_combo, 2, 1, 1, 2)
        
        main_layout.addLayout(content_layout)
        
        # Update enabled state
        self._update_enabled_state()
    
    def _populate_screens(self) -> None:
        """Populate screen combo with available monitors."""
        screens = get_available_screens()
        self._screen_combo.clear()
        for idx, desc in screens:
            self._screen_combo.addItem(desc, idx)
    
    def _display_hotkey(self) -> str:
        """Get display string for current hotkey."""
        if not self._cue.key:
            return "(brak)"
        return self._cue.display_string()
    
    def _update_color_button(self) -> None:
        """Update color button appearance."""
        self._color_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {self._cue.color};
                border: 2px solid #666;
                border-radius: 4px;
            }}
            QPushButton:hover {{
                border-color: #fff;
            }}
        """)
    
    def _update_enabled_state(self) -> None:
        """Enable/disable controls based on checkbox."""
        enabled = self._enable_cb.isChecked()
        self._text_edit.setEnabled(enabled)
        self._hotkey_btn.setEnabled(enabled)
        self._screen_combo.setEnabled(enabled)
        self._color_btn.setEnabled(enabled)
        self._consume_cb.setEnabled(enabled)
        self._protools_only_cb.setEnabled(enabled)
    
    def _on_enable_changed(self, checked: bool) -> None:
        """Handle enable checkbox change."""
        self._cue.enabled = checked
        self._update_enabled_state()
        self.changed.emit()
    
    def _on_text_changed(self, text: str) -> None:
        """Handle text change."""
        self._cue.text = text
        self.changed.emit()
    
    def _on_screen_changed(self, index: int) -> None:
        """Handle screen selection change."""
        self._cue.screen_index = self._screen_combo.currentData() or 0
        self.changed.emit()
    
    def _on_consume_changed(self, checked: bool) -> None:
        """Handle consume checkbox change."""
        self._cue.consume = checked
        self.changed.emit()
    
    def _on_protools_only_changed(self, checked: bool) -> None:
        """Handle protools_only checkbox change."""
        self._cue.protools_only = checked
        self.changed.emit()
    
    def _pick_color(self) -> None:
        """Open color picker dialog."""
        color = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(self._cue.color),
            self,
            "Wybierz kolor komunikatu"
        )
        if color.isValid():
            self._cue.color = color.name()
            self._update_color_button()
            self.changed.emit()
    
    def _on_hotkey_clicked(self, checked: bool) -> None:
        """Start or stop recording hotkey."""
        if checked:
            self._recording = True
            self._hotkey_btn.setText("Naciśnij klawisz...")
            self._hotkey_btn.setFocus()
            self._hotkey_btn.installEventFilter(self)
        else:
            self._stop_recording()
    
    def _stop_recording(self) -> None:
        """Stop recording hotkey."""
        self._recording = False
        self._hotkey_btn.setChecked(False)
        self._hotkey_btn.setText(self._display_hotkey())
        self._hotkey_btn.removeEventFilter(self)
    
    def eventFilter(self, obj, event: QtCore.QEvent) -> bool:
        """Capture key events when recording."""
        if not self._recording or obj != self._hotkey_btn:
            return super().eventFilter(obj, event)
        
        if event.type() == QtCore.QEvent.Type.KeyPress:
            key_event = event
            
            # Ignore modifiers alone
            if key_event.key() in (
                QtCore.Qt.Key.Key_Control, QtCore.Qt.Key.Key_Alt,
                QtCore.Qt.Key.Key_Shift, QtCore.Qt.Key.Key_Meta
            ):
                return True
            
            # Escape cancels
            if key_event.key() == QtCore.Qt.Key.Key_Escape:
                self._stop_recording()
                return True
            
            # Get modifiers - on macOS Qt swaps Command and Control:
            # ControlModifier = Command key (⌘) on macOS
            # MetaModifier = Control key (^) on macOS
            import platform
            modifiers = key_event.modifiers()
            if platform.system() == 'Darwin':
                # macOS: Qt swaps these
                cmd = bool(modifiers & QtCore.Qt.KeyboardModifier.ControlModifier)  # Actually Command ⌘
                ctrl = bool(modifiers & QtCore.Qt.KeyboardModifier.MetaModifier)    # Actually Control ^
            else:
                # Windows/Linux: normal mapping
                cmd = bool(modifiers & QtCore.Qt.KeyboardModifier.MetaModifier)
                ctrl = bool(modifiers & QtCore.Qt.KeyboardModifier.ControlModifier)
            alt = bool(modifiers & QtCore.Qt.KeyboardModifier.AltModifier)
            shift = bool(modifiers & QtCore.Qt.KeyboardModifier.ShiftModifier)
            
            key_name = self._qt_key_to_name(key_event.key())
            if key_name:
                self._cue.key = key_name
                self._cue.cmd = cmd
                self._cue.alt = alt
                self._cue.ctrl = ctrl
                self._cue.shift = shift
                self._stop_recording()
                self.changed.emit()
            
            return True
        
        return super().eventFilter(obj, event)
    
    def _qt_key_to_name(self, qt_key: int) -> str | None:
        """Convert Qt key code to key name."""
        # Letters and numbers
        if QtCore.Qt.Key.Key_A <= qt_key <= QtCore.Qt.Key.Key_Z:
            return chr(qt_key).lower()
        if QtCore.Qt.Key.Key_0 <= qt_key <= QtCore.Qt.Key.Key_9:
            return chr(qt_key)
        
        # Function keys
        if QtCore.Qt.Key.Key_F1 <= qt_key <= QtCore.Qt.Key.Key_F12:
            return f"f{qt_key - QtCore.Qt.Key.Key_F1 + 1}"
        
        # Special keys
        special_keys = {
            QtCore.Qt.Key.Key_Space: 'space',
            QtCore.Qt.Key.Key_Return: 'return',
            QtCore.Qt.Key.Key_Tab: 'tab',
            QtCore.Qt.Key.Key_Escape: 'escape',
            QtCore.Qt.Key.Key_Backspace: 'delete',
            QtCore.Qt.Key.Key_Left: 'left',
            QtCore.Qt.Key.Key_Right: 'right',
            QtCore.Qt.Key.Key_Up: 'up',
            QtCore.Qt.Key.Key_Down: 'down',
        }
        
        return special_keys.get(qt_key)
    
    @property
    def cue(self) -> CueMessageBinding:
        return self._cue
    
    def set_cue(self, cue: CueMessageBinding) -> None:
        """Set the cue binding and update UI."""
        self._cue = cue
        self._enable_cb.setChecked(cue.enabled)
        self._text_edit.setText(cue.text)
        self._hotkey_btn.setText(self._display_hotkey())
        self._screen_combo.setCurrentIndex(min(cue.screen_index, self._screen_combo.count() - 1))
        self._consume_cb.setChecked(cue.consume)
        self._protools_only_cb.setChecked(cue.protools_only)
        self._update_color_button()
        self._update_enabled_state()


class SettingsDialog(QtWidgets.QDialog):
    """Settings dialog for the application with tabs for hotkeys, mega categories, and cue messages."""
    
    settings_changed = QtCore.Signal(HotkeySettings)
    cue_messages_changed = QtCore.Signal(CueMessagesConfig)
    
    def __init__(
        self,
        settings: HotkeySettings,
        mega_categories: MegaCategoriesConfig,
        cue_messages: CueMessagesConfig | None = None,
        parent=None
    ):
        super().__init__(parent)
        self._settings = settings
        self._mega_categories = mega_categories
        self._cue_messages = cue_messages or CueMessagesConfig()
        self._modified = False
        
        self.setWindowTitle("Ustawienia")
        self.setMinimumWidth(700)
        self.setMinimumHeight(550)
        
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(15, 15, 15, 15)
        layout.setSpacing(10)
        
        # Tab widget
        self._tabs = QtWidgets.QTabWidget()
        layout.addWidget(self._tabs)
        
        # Tab 1: Hotkeys
        self._hotkeys_tab = QtWidgets.QWidget()
        self._setup_hotkeys_tab()
        self._tabs.addTab(self._hotkeys_tab, "⌨️ Skróty")
        
        # Tab 2: Mega Categories
        self._categories_tab = QtWidgets.QWidget()
        self._setup_categories_tab()
        self._tabs.addTab(self._categories_tab, "📂 Giga Kategorie")
        
        # Tab 3: Cue Messages
        self._cue_messages_tab = QtWidgets.QWidget()
        self._setup_cue_messages_tab()
        self._tabs.addTab(self._cue_messages_tab, "📢 Komunikaty")
        
        # Tab 4: H Marker Patterns
        self._h_patterns_tab = QtWidgets.QWidget()
        self._setup_h_patterns_tab()
        self._tabs.addTab(self._h_patterns_tab, "🏷️ Wzorce H")
        
        # Buttons
        button_layout = QtWidgets.QHBoxLayout()
        
        reset_btn = QtWidgets.QPushButton("Przywróć domyślne")
        reset_btn.clicked.connect(self._reset_current_tab)
        button_layout.addWidget(reset_btn)

        save_logs_btn = QtWidgets.QPushButton("💾 Zapisz logi")
        save_logs_btn.clicked.connect(self._save_logs_to_file)
        button_layout.addWidget(save_logs_btn)
        
        button_layout.addStretch()
        
        cancel_btn = QtWidgets.QPushButton("Anuluj")
        cancel_btn.clicked.connect(self.reject)
        button_layout.addWidget(cancel_btn)
        
        save_btn = QtWidgets.QPushButton("Zapisz")
        save_btn.setDefault(True)
        save_btn.clicked.connect(self._save_and_close)
        save_btn.setStyleSheet("""
            QPushButton {
                background-color: #007aff;
                color: white;
                padding: 8px 20px;
                border: none;
                border-radius: 4px;
            }
            QPushButton:hover {
                background-color: #0066cc;
            }
        """)
        button_layout.addWidget(save_btn)
        
        layout.addLayout(button_layout)
    
    def _setup_hotkeys_tab(self) -> None:
        """Set up the hotkeys configuration tab."""
        layout = QtWidgets.QVBoxLayout(self._hotkeys_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(12)
        
        # Description
        desc = QtWidgets.QLabel(
            "Kliknij przycisk i naciśnij nowy skrót. "
            "Zaznacz 'Blokuj dla innych' aby skrót nie był przekazywany do Pro Tools."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #888; margin-bottom: 5px;")
        layout.addWidget(desc)

        # Scroll area for hotkey editors (many shortcuts now)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._hotkeys_scroll = scroll
        
        scroll_content = QtWidgets.QWidget()
        scroll_layout = QtWidgets.QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(8)
        scroll_layout.setContentsMargins(0, 0, 10, 0)
        
        # Hotkey editors
        self._search_edit = HotkeyEditWidget(
            "Szukaj markerów:", self._settings.search_markers
        )
        self._search_edit.changed.connect(self._on_changed)
        scroll_layout.addWidget(self._search_edit)
        
        self._next_edit = HotkeyEditWidget(
            "Następny marker:", self._settings.next_marker
        )
        self._next_edit.changed.connect(self._on_changed)
        scroll_layout.addWidget(self._next_edit)
        
        self._prev_edit = HotkeyEditWidget(
            "Poprzedni marker:", self._settings.prev_marker
        )
        self._prev_edit.changed.connect(self._on_changed)
        scroll_layout.addWidget(self._prev_edit)
        
        self._rename_track_edit = HotkeyEditWidget(
            "Zmień nazwę ścieżki:", self._settings.rename_track
        )
        self._rename_track_edit.changed.connect(self._on_changed)
        scroll_layout.addWidget(self._rename_track_edit)
        
        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)
        
        # Info about CGEventTap and permissions
        self._setup_permission_info(layout)

    def _setup_categories_tab(self) -> None:
        """Set up the mega categories configuration tab."""
        layout = QtWidgets.QVBoxLayout(self._categories_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        
        # Info label
        info = QtWidgets.QLabel(
            "Edytuj kategorie do grupowania markerów. Słowa w cudzysłowie \"\" muszą być dokładnym dopasowaniem.\n"
            "Inne słowa są wyszukiwane jako część nazwy markera."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #888; margin-bottom: 5px;")
        layout.addWidget(info)
        
        # Category editor as inner tab widget
        self._category_tabs = QtWidgets.QTabWidget()
        self._category_editors: dict[str, tuple[QtWidgets.QTextEdit, QtWidgets.QTextEdit]] = {}
        
        for category_name, category_data in self._mega_categories.categories.items():
            tab = QtWidgets.QWidget()
            tab_layout = QtWidgets.QVBoxLayout(tab)
            tab_layout.setContentsMargins(5, 5, 5, 5)
            
            # Substring keywords
            tab_layout.addWidget(QtWidgets.QLabel("Słowa kluczowe (część nazwy):"))
            keywords_edit = QtWidgets.QTextEdit()
            keywords_edit.setPlaceholderText("Wpisz słowa, każde w nowej linii")
            keywords_edit.setPlainText("\n".join(category_data.get("keywords", [])))
            keywords_edit.setMaximumHeight(120)
            tab_layout.addWidget(keywords_edit)
            
            # Exact keywords
            tab_layout.addWidget(QtWidgets.QLabel("Dokładne dopasowanie (otocz cudzysłowem):"))
            exact_edit = QtWidgets.QTextEdit()
            exact_edit.setPlaceholderText('Wpisz słowa, każde w nowej linii, np: "je"')
            exact_keywords = [f'"{kw}"' for kw in category_data.get("exact_keywords", [])]
            exact_edit.setPlainText("\n".join(exact_keywords))
            exact_edit.setMaximumHeight(80)
            tab_layout.addWidget(exact_edit)
            
            tab_layout.addStretch()
            
            self._category_tabs.addTab(tab, category_name)
            self._category_editors[category_name] = (keywords_edit, exact_edit)
        
        layout.addWidget(self._category_tabs)
    
    def _setup_cue_messages_tab(self) -> None:
        """Set up the cue messages configuration tab."""
        layout = QtWidgets.QVBoxLayout(self._cue_messages_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        
        # Info label
        info = QtWidgets.QLabel(
            "Skonfiguruj komunikaty wyświetlane na ekranie dla imitatora. "
            "Każdy komunikat może mieć własny skrót klawiszowy, tekst i monitor docelowy."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #888; margin-bottom: 5px;")
        layout.addWidget(info)
        
        # Scroll area for cue editors
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        
        scroll_content = QtWidgets.QWidget()
        scroll_layout = QtWidgets.QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(15)
        
        # Cue message editors
        self._cue_editors: list[CueMessageEditor] = []
        
        for i, (name, cue) in enumerate(self._cue_messages.get_all_cues(), 1):
            editor = CueMessageEditor(f"Komunikat {i}", cue, self)
            editor.changed.connect(self._on_changed)
            scroll_layout.addWidget(editor)
            self._cue_editors.append(editor)
        
        scroll_layout.addStretch()
        scroll.setWidget(scroll_content)
        layout.addWidget(scroll)
    
    def _setup_h_patterns_tab(self) -> None:
        """Set up the H marker patterns configuration tab."""
        layout = QtWidgets.QVBoxLayout(self._h_patterns_tab)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        
        # Info label
        info = QtWidgets.QLabel(
            "Wzorce markerów H, które mają być klasyfikowane do kategorii \"h\".\n"
            "Markery \"H xxx\" pasujące do wzorca → kategoria \"h\".\n"
            "Markery \"H xxx\" NIE pasujące do żadnego wzorca → kategoria wg drugiego słowa "
            "(np. \"H DREWNO\" → \"drewno\").\n\n"
            "Wpisz każdy wzorzec w osobnej linii (np. h pat, h klask, h x2)."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #888; margin-bottom: 5px;")
        layout.addWidget(info)
        
        # Patterns editor
        self._h_patterns_edit = QtWidgets.QTextEdit()
        self._h_patterns_edit.setPlaceholderText("Wpisz wzorce, każdy w nowej linii")
        current_patterns = get_h_patterns()
        self._h_patterns_edit.setPlainText("\n".join(current_patterns))
        self._h_patterns_edit.setStyleSheet("""
            QTextEdit {
                background-color: #2a2a2a;
                color: #e0e0e0;
                border: 1px solid #555;
                border-radius: 4px;
                padding: 8px;
                font-size: 12pt;
                font-family: Menlo, Monaco, 'Courier New', monospace;
            }
        """)
        layout.addWidget(self._h_patterns_edit)
    
    def _save_logs_to_file(self) -> None:
        """Save recent application logs to a chosen file."""
        default_path = Path.home() / "markerpilot-log.txt"
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Zapisz logi",
            str(default_path),
            "Pliki tekstowe (*.txt);;Wszystkie pliki (*)",
        )
        if not file_path:
            return

        try:
            saved_path = log_utils.save_logs(Path(file_path))
            QtWidgets.QMessageBox.information(
                self,
                "Logi zapisane",
                f"Logi zapisane do:\n{saved_path}",
            )
        except Exception as exc:  # pragma: no cover - UI error path
            _LOGGER.error("Nie udało się zapisać logów: %s", exc, exc_info=True)
            QtWidgets.QMessageBox.warning(
                self,
                "Błąd zapisu",
                f"Nie udało się zapisać logów:\n{exc}",
            )
    
    def _setup_permission_info(self, layout: QtWidgets.QVBoxLayout) -> None:
        """Set up permission info panel with status and instructions."""
        # Check if we can intercept events
        has_permission = False
        try:
            from Quartz import CGPreflightListenEventAccess
            has_permission = CGPreflightListenEventAccess()
        except Exception:
            pass
        
        if CGEVENT_AVAILABLE and has_permission:
            # All good - just show green status
            info_label = QtWidgets.QLabel("✅ Blokowanie skrótów aktywne - Pro Tools nie otrzyma zablokowanych skrótów")
            info_label.setStyleSheet("color: #4caf50; font-size: 10pt; margin-top: 10px;")
            layout.addWidget(info_label)
        else:
            # Need permissions - show warning panel with instructions
            panel = QtWidgets.QFrame()
            panel.setStyleSheet("""
                QFrame {
                    background-color: #3a3a00;
                    border: 1px solid #ff9800;
                    border-radius: 8px;
                    padding: 10px;
                    margin-top: 10px;
                }
            """)
            panel_layout = QtWidgets.QVBoxLayout(panel)
            panel_layout.setSpacing(8)
            
            # Warning header
            header = QtWidgets.QLabel("⚠️ Blokowanie skrótów wymaga uprawnień")
            header.setStyleSheet("color: #ff9800; font-size: 11pt; font-weight: bold; border: none;")
            panel_layout.addWidget(header)
            
            # Instructions
            instructions = QtWidgets.QLabel(
                "Aby skróty nie były przekazywane do Pro Tools, aplikacja potrzebuje "
                "uprawnień do Ułatwień dostępu (Accessibility) w macOS.\n\n"
                "1. Kliknij przycisk poniżej, aby otworzyć ustawienia\n"
                "2. Znajdź \"MarkerPilot\" lub \"Terminal\" i włącz checkbox\n"
                "3. Uruchom ponownie aplikację"
            )
            instructions.setWordWrap(True)
            instructions.setStyleSheet("color: #e0e0e0; font-size: 10pt; border: none;")
            panel_layout.addWidget(instructions)
            
            # Button row
            btn_layout = QtWidgets.QHBoxLayout()
            
            open_btn = QtWidgets.QPushButton("🔧 Otwórz Ułatwienia dostępu")
            open_btn.setStyleSheet("""
                QPushButton {
                    background-color: #ff9800;
                    color: black;
                    padding: 8px 16px;
                    border: none;
                    border-radius: 4px;
                    font-weight: bold;
                }
                QPushButton:hover {
                    background-color: #ffa726;
                }
            """)
            open_btn.clicked.connect(self._open_accessibility_settings)
            btn_layout.addWidget(open_btn)
            
            btn_layout.addStretch()
            panel_layout.addLayout(btn_layout)
            
            layout.addWidget(panel)
    
    def _open_accessibility_settings(self) -> None:
        """Open macOS Accessibility settings."""
        urls = [
            "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
            "x-apple.systempreferences:com.apple.preference.security?Privacy_InputMonitoring",
        ]
        for url in urls:
            try:
                subprocess.run(["open", url], check=False)
            except Exception as e:
                _LOGGER.warning(f"Nie udało się otworzyć ustawień: {e}")

    def _on_changed(self):
        """Mark settings as modified."""
        self._modified = True
    
    def _reset_current_tab(self):
        """Reset current tab to defaults."""
        current_tab = self._tabs.currentIndex()
        
        if current_tab == 0:
            # Reset hotkeys
            self._reset_hotkey_defaults()
        elif current_tab == 1:
            # Reset mega categories
            self._reset_categories_defaults()
        elif current_tab == 2:
            # Reset cue messages
            self._reset_cue_messages_defaults()
        elif current_tab == 3:
            # Reset H patterns
            self._reset_h_patterns_defaults()
    
    def _reset_hotkey_defaults(self):
        """Reset to default hotkey settings."""
        defaults = HotkeySettings()
        self._settings = defaults
        
        # Update widgets
        self._search_edit._binding = defaults.search_markers
        self._search_edit._enabled_cb.setChecked(defaults.search_markers.enabled)
        self._search_edit._set_controls_enabled(defaults.search_markers.enabled)
        self._search_edit._consume_cb.setChecked(defaults.search_markers.consume)
        self._search_edit._protools_only_cb.setChecked(defaults.search_markers.protools_only)
        self._search_edit._update_hotkey_button_text()
        
        self._next_edit._binding = defaults.next_marker
        self._next_edit._enabled_cb.setChecked(defaults.next_marker.enabled)
        self._next_edit._set_controls_enabled(defaults.next_marker.enabled)
        self._next_edit._consume_cb.setChecked(defaults.next_marker.consume)
        self._next_edit._protools_only_cb.setChecked(defaults.next_marker.protools_only)
        self._next_edit._update_hotkey_button_text()
        
        self._prev_edit._binding = defaults.prev_marker
        self._prev_edit._enabled_cb.setChecked(defaults.prev_marker.enabled)
        self._prev_edit._set_controls_enabled(defaults.prev_marker.enabled)
        self._prev_edit._consume_cb.setChecked(defaults.prev_marker.consume)
        self._prev_edit._protools_only_cb.setChecked(defaults.prev_marker.protools_only)
        self._prev_edit._update_hotkey_button_text()
        
        self._rename_track_edit._binding = defaults.rename_track
        self._rename_track_edit._enabled_cb.setChecked(defaults.rename_track.enabled)
        self._rename_track_edit._set_controls_enabled(defaults.rename_track.enabled)
        self._rename_track_edit._consume_cb.setChecked(defaults.rename_track.consume)
        self._rename_track_edit._protools_only_cb.setChecked(defaults.rename_track.protools_only)
        self._rename_track_edit._update_hotkey_button_text()
        
        self._delete_empty_tracks_edit._binding = defaults.delete_empty_tracks
        self._delete_empty_tracks_edit._enabled_cb.setChecked(defaults.delete_empty_tracks.enabled)
        self._delete_empty_tracks_edit._set_controls_enabled(defaults.delete_empty_tracks.enabled)
        self._delete_empty_tracks_edit._consume_cb.setChecked(defaults.delete_empty_tracks.consume)
        self._delete_empty_tracks_edit._protools_only_cb.setChecked(defaults.delete_empty_tracks.protools_only)
        self._delete_empty_tracks_edit._update_hotkey_button_text()
        
        self._quick_export_edit._binding = defaults.quick_export
        self._quick_export_edit._enabled_cb.setChecked(defaults.quick_export.enabled)
        self._quick_export_edit._set_controls_enabled(defaults.quick_export.enabled)
        self._quick_export_edit._consume_cb.setChecked(defaults.quick_export.consume)
        self._quick_export_edit._protools_only_cb.setChecked(defaults.quick_export.protools_only)
        self._quick_export_edit._update_hotkey_button_text()
        
        self._launch_project_edit._binding = defaults.launch_project
        self._launch_project_edit._enabled_cb.setChecked(defaults.launch_project.enabled)
        self._launch_project_edit._set_controls_enabled(defaults.launch_project.enabled)
        self._launch_project_edit._consume_cb.setChecked(defaults.launch_project.consume)
        self._launch_project_edit._protools_only_cb.setChecked(defaults.launch_project.protools_only)
        self._launch_project_edit._update_hotkey_button_text()
        
        self._transfer_bobro_edit._binding = defaults.transfer_bobro
        self._transfer_bobro_edit._enabled_cb.setChecked(defaults.transfer_bobro.enabled)
        self._transfer_bobro_edit._set_controls_enabled(defaults.transfer_bobro.enabled)
        self._transfer_bobro_edit._consume_cb.setChecked(defaults.transfer_bobro.consume)
        self._transfer_bobro_edit._protools_only_cb.setChecked(defaults.transfer_bobro.protools_only)
        self._transfer_bobro_edit._update_hotkey_button_text()
        
        self._color_clips_edit._binding = defaults.color_clips
        self._color_clips_edit._enabled_cb.setChecked(defaults.color_clips.enabled)
        self._color_clips_edit._set_controls_enabled(defaults.color_clips.enabled)
        self._color_clips_edit._consume_cb.setChecked(defaults.color_clips.consume)
        self._color_clips_edit._protools_only_cb.setChecked(defaults.color_clips.protools_only)
        self._color_clips_edit._update_hotkey_button_text()
        
        self._modified = True
    
    def _reset_categories_defaults(self):
        """Reset mega categories to defaults."""
        reply = QtWidgets.QMessageBox.question(
            self,
            "Przywróć domyślne",
            "Czy na pewno chcesz przywrócić domyślne kategorie? Obecne ustawienia zostaną utracone.",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No
        )
        
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            # Update editors with default values
            for category_name, (keywords_edit, exact_edit) in self._category_editors.items():
                if category_name in DEFAULT_MEGA_CATEGORIES:
                    default_data = DEFAULT_MEGA_CATEGORIES[category_name]
                    keywords_edit.setPlainText("\n".join(default_data.get("keywords", [])))
                    exact_keywords = [f'"{kw}"' for kw in default_data.get("exact_keywords", [])]
                    exact_edit.setPlainText("\n".join(exact_keywords))
            
            self._modified = True
    
    def _reset_cue_messages_defaults(self):
        """Reset cue messages to defaults."""
        reply = QtWidgets.QMessageBox.question(
            self,
            "Przywróć domyślne",
            "Czy na pewno chcesz przywrócić domyślne komunikaty? Obecne ustawienia zostaną utracone.",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No
        )
        
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            defaults = CueMessagesConfig()
            default_cues = defaults.get_all_cues()
            for i, (name, cue) in enumerate(default_cues):
                if i < len(self._cue_editors):
                    editor = self._cue_editors[i]
                    editor.set_cue(cue)
            self._modified = True
    
    def _reset_h_patterns_defaults(self):
        """Reset H marker patterns to defaults."""
        reply = QtWidgets.QMessageBox.question(
            self,
            "Przywróć domyślne",
            "Czy na pewno chcesz przywrócić domyślne wzorce H? Obecne ustawienia zostaną utracone.",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No
        )
        
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self._h_patterns_edit.setPlainText("\n".join(DEFAULT_H_PATTERNS))
            self._modified = True
    
    def _save_and_close(self):
        """Save settings and close dialog."""
        # Save hotkeys
        new_settings = HotkeySettings(
            search_markers=self._search_edit.binding,
            next_marker=self._next_edit.binding,
            prev_marker=self._prev_edit.binding,
            rename_track=self._rename_track_edit.binding,
        )
        new_settings.save()
        
        # Save mega categories
        for category_name, (keywords_edit, exact_edit) in self._category_editors.items():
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
            
            self._mega_categories.categories[category_name] = {
                "keywords": keywords,
                "exact_keywords": exact_keywords
            }
        self._mega_categories.save()
        
        # Save cue messages
        if hasattr(self, '_cue_editors') and self._cue_editors:
            self._cue_messages.cue1 = self._cue_editors[0].cue
            self._cue_messages.cue2 = self._cue_editors[1].cue
            self._cue_messages.cue3 = self._cue_editors[2].cue
            self._cue_messages.cue4 = self._cue_editors[3].cue
            self._cue_messages.save()
            self.cue_messages_changed.emit(self._cue_messages)
        
        # Save H patterns
        if hasattr(self, '_h_patterns_edit'):
            h_text = self._h_patterns_edit.toPlainText().strip()
            h_patterns = [line.strip() for line in h_text.split("\n") if line.strip()]
            set_h_patterns(h_patterns)
            save_h_patterns(h_patterns)
        
        self.settings_changed.emit(new_settings)
        self.accept()
    
    def get_settings(self) -> HotkeySettings:
        """Get the current settings from the dialog."""
        return HotkeySettings(
            search_markers=self._search_edit.binding,
            next_marker=self._next_edit.binding,
            prev_marker=self._prev_edit.binding,
            rename_track=self._rename_track_edit.binding,
        )
