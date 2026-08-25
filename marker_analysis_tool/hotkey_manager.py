"""
Global hotkey manager with event consumption support.

Uses CGEventTap to intercept and consume keyboard events before they reach
other applications like Pro Tools. This allows us to use the same keyboard
shortcuts without conflicts.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6 import QtCore

_LOGGER = logging.getLogger(__name__)

# CGEventTap imports
try:
    from Quartz import (
        CGEventTapCreate,
        CGEventTapEnable,
        CGEventTapIsEnabled,
        CGEventGetFlags,
        CGEventGetIntegerValueField,
        kCGSessionEventTap,
        kCGHeadInsertEventTap,
        kCGEventKeyDown,
        kCGKeyboardEventKeycode,
        kCGEventFlagMaskCommand,
        kCGEventFlagMaskAlternate,
        kCGEventFlagMaskControl,
        kCGEventFlagMaskShift,
        CFMachPortCreateRunLoopSource,
        CFRunLoopGetCurrent,
        CFRunLoopAddSource,
        CFRunLoopRun,
        CFRunLoopStop,
        kCFRunLoopCommonModes,
        CFRunLoopGetMain,
    )
    from Quartz import CGPreflightListenEventAccess, CGRequestListenEventAccess
    CGEVENT_AVAILABLE = True
except ImportError:
    CGEVENT_AVAILABLE = False
    _LOGGER.warning("Quartz CGEventTap not available - hotkeys will not consume events")

# Fallback to NSEvent if CGEventTap not available
try:
    from Cocoa import NSEvent, NSEventMaskKeyDown
    from AppKit import NSApp, NSApplication, NSWorkspace
    NSEVENT_AVAILABLE = True
except ImportError:
    NSEVENT_AVAILABLE = False


def is_protools_active() -> bool:
    """Check if Pro Tools is the frontmost application."""
    try:
        workspace = NSWorkspace.sharedWorkspace()
        active_app = workspace.frontmostApplication()
        if active_app:
            bundle_id = active_app.bundleIdentifier()
            # Pro Tools bundle ID
            return bundle_id == "com.avid.ProTools"
    except Exception as e:
        _LOGGER.debug(f"Error checking active app: {e}")
    return False


# Key code mappings (macOS virtual key codes)
KEY_CODES = {
    # Letters
    'a': 0, 'b': 11, 'c': 8, 'd': 2, 'e': 14, 'f': 3, 'g': 5, 'h': 4,
    'i': 34, 'j': 38, 'k': 40, 'l': 37, 'm': 46, 'n': 45, 'o': 31, 'p': 35,
    'q': 12, 'r': 15, 's': 1, 't': 17, 'u': 32, 'v': 9, 'w': 13, 'x': 7,
    'y': 16, 'z': 6,
    # Numbers
    '0': 29, '1': 18, '2': 19, '3': 20, '4': 21, '5': 23, '6': 22, '7': 26,
    '8': 28, '9': 25,
    # Special keys
    'space': 49, 'return': 36, 'tab': 48, 'escape': 53, 'delete': 51,
    'left': 123, 'right': 124, 'up': 126, 'down': 125,
    'f1': 122, 'f2': 120, 'f3': 99, 'f4': 118, 'f5': 96, 'f6': 97,
    'f7': 98, 'f8': 100, 'f9': 101, 'f10': 109, 'f11': 103, 'f12': 111,
    'home': 115, 'end': 119, 'pageup': 116, 'pagedown': 121,
    '[': 33, ']': 30, '\\': 42, ';': 41, "'": 39, ',': 43, '.': 47, '/': 44,
    '-': 27, '=': 24, '`': 50,
}

# Reverse mapping
KEY_NAMES = {v: k for k, v in KEY_CODES.items()}


@dataclass
class HotkeyBinding:
    """Represents a keyboard shortcut binding."""
    key: str  # Key name (e.g., 'f', 'left', 'space')
    enabled: bool = True
    cmd: bool = False
    alt: bool = False  # Option key on Mac
    ctrl: bool = False
    shift: bool = False
    consume: bool = True  # Whether to block the event from reaching other apps
    protools_only: bool = False  # Whether hotkey works only when Pro Tools is active
    
    def to_dict(self) -> dict:
        return {
            'key': self.key,
            'enabled': self.enabled,
            'cmd': self.cmd,
            'alt': self.alt,
            'ctrl': self.ctrl,
            'shift': self.shift,
            'consume': self.consume,
            'protools_only': self.protools_only,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'HotkeyBinding':
        return cls(
            key=data.get('key', ''),
            enabled=data.get('enabled', True),
            cmd=data.get('cmd', False),
            alt=data.get('alt', False),
            ctrl=data.get('ctrl', False),
            shift=data.get('shift', False),
            consume=data.get('consume', True),
            protools_only=data.get('protools_only', False),
        )
    
    def display_string(self) -> str:
        """Return human-readable string like 'Cmd+Alt+Ctrl+F'."""
        if not self.enabled:
            return "(wyłączony)"
        if not self.key:
            return "(brak)"

        parts = []
        if self.ctrl:
            parts.append('Ctrl')
        if self.alt:
            parts.append('Alt')
        if self.shift:
            parts.append('Shift')
        if self.cmd:
            parts.append('Cmd')
        
        key_display = self.key.upper() if len(self.key) == 1 else self.key.capitalize()
        if self.key == 'left':
            key_display = '←'
        elif self.key == 'right':
            key_display = '→'
        elif self.key == 'up':
            key_display = '↑'
        elif self.key == 'down':
            key_display = '↓'
        elif self.key == 'space':
            key_display = 'Space'
        
        parts.append(key_display)
        return '+'.join(parts)
    
    def matches_event(self, keycode: int, flags: int) -> bool:
        """Check if this binding matches a key event."""
        if not self.enabled:
            return False
        if self.key not in KEY_CODES:
            return False
        if KEY_CODES[self.key] != keycode:
            return False
        
        # Check modifiers
        if CGEVENT_AVAILABLE:
            cmd_pressed = bool(flags & kCGEventFlagMaskCommand)
            alt_pressed = bool(flags & kCGEventFlagMaskAlternate)
            ctrl_pressed = bool(flags & kCGEventFlagMaskControl)
            shift_pressed = bool(flags & kCGEventFlagMaskShift)
        else:
            # NSEvent flags (different bit positions)
            cmd_pressed = bool(flags & (1 << 20))
            alt_pressed = bool(flags & (1 << 19))
            ctrl_pressed = bool(flags & (1 << 18))
            shift_pressed = bool(flags & (1 << 17))
        
        return (
            self.cmd == cmd_pressed and
            self.alt == alt_pressed and
            self.ctrl == ctrl_pressed and
            self.shift == shift_pressed
        )


@dataclass 
class HotkeySettings:
    """All hotkey settings for the application."""
    search_markers: HotkeyBinding = field(
        default_factory=lambda: HotkeyBinding('f', cmd=True, alt=True, ctrl=True, consume=True, enabled=True)
    )
    next_marker: HotkeyBinding = field(
        default_factory=lambda: HotkeyBinding('right', consume=True, enabled=True)
    )
    prev_marker: HotkeyBinding = field(
        default_factory=lambda: HotkeyBinding('left', consume=True, enabled=True)
    )
    rename_track: HotkeyBinding = field(
        default_factory=lambda: HotkeyBinding('m', cmd=True, shift=True, consume=True, enabled=True)
    )
    
    def to_dict(self) -> dict:
        return {
            'search_markers': self.search_markers.to_dict(),
            'next_marker': self.next_marker.to_dict(),
            'prev_marker': self.prev_marker.to_dict(),
            'rename_track': self.rename_track.to_dict(),
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'HotkeySettings':
        settings = cls()

        def _merge(default_binding: HotkeyBinding, incoming: dict | None) -> HotkeyBinding:
            merged = default_binding.to_dict()
            if incoming:
                merged.update(incoming)
            return HotkeyBinding.from_dict(merged)

        if 'search_markers' in data:
            settings.search_markers = _merge(settings.search_markers, data.get('search_markers'))
        if 'next_marker' in data:
            settings.next_marker = _merge(settings.next_marker, data.get('next_marker'))
        if 'prev_marker' in data:
            settings.prev_marker = _merge(settings.prev_marker, data.get('prev_marker'))
        if 'rename_track' in data:
            settings.rename_track = _merge(settings.rename_track, data.get('rename_track'))
        return settings
    
    @classmethod
    def get_config_path(cls) -> Path:
        """Get path to hotkey settings file."""
        config_dir = Path.home() / '.marker_analysis_tool'
        config_dir.mkdir(parents=True, exist_ok=True)
        return config_dir / 'hotkey_settings.json'
    
    def save(self) -> None:
        """Save settings to disk."""
        path = self.get_config_path()
        with open(path, 'w') as f:
            json.dump(self.to_dict(), f, indent=2)
        _LOGGER.info(f"Hotkey settings saved to {path}")
    
    @classmethod
    def load(cls) -> 'HotkeySettings':
        """Load settings from disk or return defaults."""
        path = cls.get_config_path()
        if path.exists():
            try:
                with open(path) as f:
                    data = json.load(f)
                settings = cls.from_dict(data)
                _LOGGER.info(f"Hotkey settings loaded from {path}")
                return settings
            except Exception as e:
                _LOGGER.warning(f"Failed to load hotkey settings: {e}")
        return cls()


class HotkeyManager(QtCore.QObject):
    """
    Global hotkey manager that can intercept and consume keyboard events.
    
    Uses CGEventTap for event consumption (blocks events from reaching Pro Tools),
    falls back to NSEvent monitoring if CGEventTap is not available.
    """
    
    # Signals emitted when hotkeys are pressed
    search_activated = QtCore.Signal()
    next_activated = QtCore.Signal()
    prev_activated = QtCore.Signal()
    rename_track_activated = QtCore.Signal()
    
    def __init__(self, settings: HotkeySettings | None = None):
        super().__init__()
        self._settings = settings or HotkeySettings.load()
        self._running = False
        self._enabled = True  # Can be disabled during automation
        self._tap = None
        self._run_loop_source = None
        self._thread: threading.Thread | None = None
        self._run_loop = None
        self._permission_missing = False
        
        # Cue messages config
        from .cue_config import CueMessagesConfig
        self._cue_config: CueMessagesConfig | None = None
        self._pending_cue: tuple[str, int, str] | None = None  # (text, screen_index, color)
        
        # NSEvent fallback monitors
        self._global_monitor = None
        self._local_monitor = None
    
    @property
    def settings(self) -> HotkeySettings:
        return self._settings
    
    @settings.setter
    def settings(self, value: HotkeySettings) -> None:
        self._settings = value
        # Restart if running to apply new settings
        if self._running:
            self.stop()
            self.start()
    
    @property
    def cue_config(self):
        """Get cue messages config."""
        return self._cue_config
    
    @cue_config.setter
    def cue_config(self, value) -> None:
        """Set cue messages config."""
        from .cue_config import CueMessagesConfig
        self._cue_config = value
        _LOGGER.info(f"Cue messages config updated")
    
    @property
    def permission_missing(self) -> bool:
        return self._permission_missing
    
    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable hotkey processing temporarily.
        
        When disabled, events are not consumed and pass through to other apps.
        Used during automation sequences that need to send keystrokes.
        """
        self._enabled = enabled
        _LOGGER.info(f"Hotkey manager {'enabled' if enabled else 'disabled'}")
    
    def _check_permissions(self) -> bool:
        """Check and request Input Monitoring permissions."""
        if not CGEVENT_AVAILABLE:
            return True  # Can't check, assume OK
        
        try:
            has_access = CGPreflightListenEventAccess()
        except Exception as e:
            _LOGGER.warning(f"Failed to check Input Monitoring access: {e}")
            return True  # Assume OK if check fails
        
        if not has_access:
            _LOGGER.warning("Input Monitoring access not granted - requesting...")
            try:
                CGRequestListenEventAccess()
            except Exception as e:
                _LOGGER.warning(f"Failed to request Input Monitoring access: {e}")
            
            # Check again
            try:
                has_access = CGPreflightListenEventAccess()
            except Exception:
                has_access = False
            
            if not has_access:
                self._permission_missing = True
                _LOGGER.error("Input Monitoring access denied - hotkeys will not work")
                return False
        
        return True
    
    def start(self) -> bool:
        """Start listening for hotkeys."""
        if self._running:
            return True
        
        self._permission_missing = False
        
        if not self._check_permissions():
            return False
        
        if CGEVENT_AVAILABLE:
            return self._start_cgevent_tap()
        elif NSEVENT_AVAILABLE:
            return self._start_nsevent_monitor()
        else:
            _LOGGER.error("No hotkey backend available")
            return False
    
    def _start_cgevent_tap(self) -> bool:
        """Start CGEventTap for event interception with consumption."""
        
        def event_callback(proxy, event_type, event, refcon):
            """CGEventTap callback - can consume events by returning None."""
            try:
                if event_type != kCGEventKeyDown:
                    return event
                
                # If disabled, pass through all events
                if not self._enabled:
                    return event
                
                keycode = CGEventGetIntegerValueField(event, kCGKeyboardEventKeycode)
                flags = CGEventGetFlags(event)
                
                # Debug: log all key presses with modifiers
                key_name = KEY_NAMES.get(keycode, f"unknown({keycode})")
                cmd = bool(flags & kCGEventFlagMaskCommand)
                alt = bool(flags & kCGEventFlagMaskAlternate)
                ctrl = bool(flags & kCGEventFlagMaskControl)
                shift = bool(flags & kCGEventFlagMaskShift)
                _LOGGER.debug(f"Key pressed: {key_name} (code={keycode}) cmd={cmd} alt={alt} ctrl={ctrl} shift={shift}")
                
                # Cache Pro Tools active state for this event (check once per keypress)
                protools_active = None
                
                def should_handle_binding(binding: HotkeyBinding) -> bool:
                    """Check if binding should be handled based on protools_only flag."""
                    nonlocal protools_active
                    if not binding.protools_only:
                        return True
                    # Lazy evaluation - only check Pro Tools state if needed
                    if protools_active is None:
                        protools_active = is_protools_active()
                    return protools_active
                
                # Check each binding
                if self._settings.search_markers.matches_event(keycode, flags):
                    if should_handle_binding(self._settings.search_markers):
                        _LOGGER.info(f"Hotkey MATCH: {self._settings.search_markers.display_string()}")
                        # Emit signal in main thread
                        QtCore.QMetaObject.invokeMethod(
                            self, "_emit_search", QtCore.Qt.ConnectionType.QueuedConnection
                        )
                        if self._settings.search_markers.consume:
                            return None  # Consume event!
                    return event
                
                if self._settings.next_marker.matches_event(keycode, flags):
                    if should_handle_binding(self._settings.next_marker):
                        _LOGGER.debug(f"Hotkey MATCH: {self._settings.next_marker.display_string()}")
                        QtCore.QMetaObject.invokeMethod(
                            self, "_emit_next", QtCore.Qt.ConnectionType.QueuedConnection
                        )
                        if self._settings.next_marker.consume:
                            return None  # Consume event!
                    return event
                
                if self._settings.prev_marker.matches_event(keycode, flags):
                    if should_handle_binding(self._settings.prev_marker):
                        _LOGGER.debug(f"Hotkey: {self._settings.prev_marker.display_string()}")
                        QtCore.QMetaObject.invokeMethod(
                            self, "_emit_prev", QtCore.Qt.ConnectionType.QueuedConnection
                        )
                        if self._settings.prev_marker.consume:
                            return None  # Consume event!
                    return event
                
                if self._settings.rename_track.matches_event(keycode, flags):
                    if should_handle_binding(self._settings.rename_track):
                        _LOGGER.info(f"Hotkey MATCH: {self._settings.rename_track.display_string()}")
                        QtCore.QMetaObject.invokeMethod(
                            self, "_emit_rename_track", QtCore.Qt.ConnectionType.QueuedConnection
                        )
                        if self._settings.rename_track.consume:
                            return None  # Consume event!
                    return event
                
            except Exception as e:
                _LOGGER.error(f"Error in event callback: {e}")
            
            return event  # Pass through
        
        # Create event tap
        self._tap = CGEventTapCreate(
            kCGSessionEventTap,  # Tap at session level
            kCGHeadInsertEventTap,  # Insert at head to intercept first
            0,  # Active tap (can modify/consume events)
            (1 << kCGEventKeyDown),  # Only key down events
            event_callback,
            None  # User info
        )
        
        if self._tap is None:
            _LOGGER.error("Failed to create CGEventTap - check accessibility permissions")
            self._permission_missing = True
            return False
        
        # Create run loop source
        self._run_loop_source = CFMachPortCreateRunLoopSource(None, self._tap, 0)
        
        # Enable the tap
        CGEventTapEnable(self._tap, True)
        
        # Run in background thread
        def run_tap():
            self._run_loop = CFRunLoopGetCurrent()
            CFRunLoopAddSource(self._run_loop, self._run_loop_source, kCFRunLoopCommonModes)
            _LOGGER.info("CGEventTap started - hotkeys active with event consumption")
            CFRunLoopRun()
            _LOGGER.info("CGEventTap run loop stopped")
        
        self._thread = threading.Thread(target=run_tap, daemon=True)
        self._thread.start()
        self._running = True
        
        _LOGGER.info(f"Hotkeys registered: {self._settings.search_markers.display_string()} (search), "
                     f"{self._settings.prev_marker.display_string()}/{self._settings.next_marker.display_string()} (navigation), "
                     f"{self._settings.rename_track.display_string()} (rename track)")
        return True
    
    def _start_nsevent_monitor(self) -> bool:
        """Fallback to NSEvent monitoring (cannot consume events)."""
        
        def hotkey_handler(event):
            """Handle key events."""
            try:
                keycode = event.keyCode()
                flags = event.modifierFlags()
                
                if self._settings.search_markers.matches_event(keycode, flags):
                    _LOGGER.info(f"Hotkey (NSEvent): {self._settings.search_markers.display_string()}")
                    self.search_activated.emit()
                elif self._settings.next_marker.matches_event(keycode, flags):
                    _LOGGER.debug(f"Hotkey (NSEvent): {self._settings.next_marker.display_string()}")
                    self.next_activated.emit()
                elif self._settings.prev_marker.matches_event(keycode, flags):
                    _LOGGER.debug(f"Hotkey (NSEvent): {self._settings.prev_marker.display_string()}")
                    self.prev_activated.emit()
                    
            except Exception as e:
                _LOGGER.error(f"Error in NSEvent handler: {e}")
        
        def local_handler(event):
            hotkey_handler(event)
            return event
        
        self._global_monitor = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
            NSEventMaskKeyDown, hotkey_handler
        )
        self._local_monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            NSEventMaskKeyDown, local_handler
        )
        
        self._running = True
        _LOGGER.info(f"Hotkeys registered (NSEvent fallback - no event consumption): "
                     f"{self._settings.search_markers.display_string()} (search), "
                     f"{self._settings.prev_marker.display_string()}/{self._settings.next_marker.display_string()} (navigation)")
        return True
    
    @property
    def tap_alive(self) -> bool:
        """Return True if the background event-tap thread is currently running."""
        return self._thread is not None and self._thread.is_alive()

    @property
    def tap_enabled(self) -> bool:
        """Return True if the CGEventTap is currently enabled by macOS.

        macOS automatically *disables* a tap when the process is unresponsive
        (e.g. a brief Pro Tools freeze blocks the gRPC call in the main thread).
        The background thread continues running but no events are delivered.
        """
        if not CGEVENT_AVAILABLE or self._tap is None:
            return self._thread is not None and self._thread.is_alive()
        try:
            return bool(CGEventTapIsEnabled(self._tap))
        except Exception:
            return False

    def re_enable_tap(self) -> bool:
        """Re-enable a tap that macOS disabled without restarting the whole thread.

        Returns True if the tap was successfully re-enabled.
        """
        if not CGEVENT_AVAILABLE or self._tap is None:
            return False
        try:
            CGEventTapEnable(self._tap, True)
            _LOGGER.info("[WATCHDOG] CGEventTap re-enabled (was disabled by macOS)")
            return True
        except Exception as exc:
            _LOGGER.warning("[WATCHDOG] Failed to re-enable CGEventTap: %s", exc)
            return False

    def stop(self) -> None:
        """Stop listening for hotkeys."""
        if not self._running:
            return
        
        # Stop CGEventTap
        if self._tap:
            CGEventTapEnable(self._tap, False)
            if self._run_loop:
                CFRunLoopStop(self._run_loop)
            self._tap = None
            self._run_loop_source = None
            self._run_loop = None
        
        # Stop NSEvent monitors
        if NSEVENT_AVAILABLE:
            if self._global_monitor:
                NSEvent.removeMonitor_(self._global_monitor)
                self._global_monitor = None
            if self._local_monitor:
                NSEvent.removeMonitor_(self._local_monitor)
                self._local_monitor = None
        
        # Wait for thread
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
        
        self._running = False
        _LOGGER.info("Hotkeys unregistered")
    
    # Slots for thread-safe signal emission
    @QtCore.Slot()
    def _emit_search(self):
        _LOGGER.info("Emitting search_activated signal")
        self.search_activated.emit()
    
    @QtCore.Slot()
    def _emit_next(self):
        _LOGGER.debug("Emitting next_activated signal")
        self.next_activated.emit()
    
    @QtCore.Slot()
    def _emit_prev(self):
        _LOGGER.debug("Emitting prev_activated signal")
        self.prev_activated.emit()
    
    @QtCore.Slot()
    def _emit_rename_track(self):
        _LOGGER.info("Emitting rename_track_activated signal")
        self.rename_track_activated.emit()
