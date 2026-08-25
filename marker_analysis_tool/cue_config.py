"""
Cue message configuration for displaying messages to the imitator.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PySide6 import QtCore

_LOGGER = logging.getLogger(__name__)


@dataclass
class CueMessageBinding:
    """Configuration for a single cue message."""
    text: str = ""
    key: str = ""  # Key name (e.g., '1', 'f1')
    cmd: bool = False
    alt: bool = False
    ctrl: bool = False
    shift: bool = False
    screen_index: int = 0  # Which monitor to display on
    enabled: bool = False  # Whether this cue is configured
    color: str = "#00FF00"  # Default green
    consume: bool = False  # Whether to block the key from other apps
    protools_only: bool = False  # Whether to only trigger when Pro Tools is active
    
    def to_dict(self) -> dict:
        return {
            'text': self.text,
            'key': self.key,
            'cmd': self.cmd,
            'alt': self.alt,
            'ctrl': self.ctrl,
            'shift': self.shift,
            'screen_index': self.screen_index,
            'enabled': self.enabled,
            'color': self.color,
            'consume': self.consume,
            'protools_only': self.protools_only,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'CueMessageBinding':
        return cls(
            text=data.get('text', ''),
            key=data.get('key', ''),
            cmd=data.get('cmd', False),
            alt=data.get('alt', False),
            ctrl=data.get('ctrl', False),
            shift=data.get('shift', False),
            screen_index=data.get('screen_index', 0),
            enabled=data.get('enabled', False),
            color=data.get('color', '#00FF00'),
            consume=data.get('consume', False),
            protools_only=data.get('protools_only', False),
        )
    
    def display_string(self) -> str:
        """Return human-readable string like 'Cmd+Alt+1'."""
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
        parts.append(key_display)
        return '+'.join(parts)
    
    def get_keycode(self) -> int | None:
        """Get macOS virtual keycode for this binding."""
        from .hotkey_manager import KEY_CODES
        return KEY_CODES.get(self.key.lower())
    
    def matches_event(self, keycode: int, flags: int) -> bool:
        """Check if this binding matches a key event."""
        if not self.enabled or not self.key:
            return False
        
        from .hotkey_manager import KEY_CODES, CGEVENT_AVAILABLE
        if CGEVENT_AVAILABLE:
            from Quartz import (
                kCGEventFlagMaskCommand,
                kCGEventFlagMaskAlternate,
                kCGEventFlagMaskControl,
                kCGEventFlagMaskShift,
            )
        
        if self.key.lower() not in KEY_CODES:
            return False
        if KEY_CODES[self.key.lower()] != keycode:
            return False
        
        # Check modifiers
        if CGEVENT_AVAILABLE:
            cmd_pressed = bool(flags & kCGEventFlagMaskCommand)
            alt_pressed = bool(flags & kCGEventFlagMaskAlternate)
            ctrl_pressed = bool(flags & kCGEventFlagMaskControl)
            shift_pressed = bool(flags & kCGEventFlagMaskShift)
        else:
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
class CueMessagesConfig:
    """Configuration for all cue messages."""
    cue1: CueMessageBinding = field(default_factory=lambda: CueMessageBinding(
        text="DALEJ", key="1", cmd=True, alt=True, shift=True, enabled=False, color="#00FF00"
    ))
    cue2: CueMessageBinding = field(default_factory=lambda: CueMessageBinding(
        text="STOP", key="2", cmd=True, alt=True, shift=True, enabled=False, color="#FF0000"
    ))
    cue3: CueMessageBinding = field(default_factory=lambda: CueMessageBinding(
        text="POWTORZ", key="3", cmd=True, alt=True, shift=True, enabled=False, color="#FFFF00"
    ))
    cue4: CueMessageBinding = field(default_factory=lambda: CueMessageBinding(
        text="OK", key="4", cmd=True, alt=True, shift=True, enabled=False, color="#00FFFF"
    ))
    
    def to_dict(self) -> dict:
        return {
            'cue1': self.cue1.to_dict(),
            'cue2': self.cue2.to_dict(),
            'cue3': self.cue3.to_dict(),
            'cue4': self.cue4.to_dict(),
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> 'CueMessagesConfig':
        config = cls()
        if 'cue1' in data:
            config.cue1 = CueMessageBinding.from_dict(data['cue1'])
        if 'cue2' in data:
            config.cue2 = CueMessageBinding.from_dict(data['cue2'])
        if 'cue3' in data:
            config.cue3 = CueMessageBinding.from_dict(data['cue3'])
        if 'cue4' in data:
            config.cue4 = CueMessageBinding.from_dict(data['cue4'])
        return config
    
    @classmethod
    def get_config_path(cls) -> Path:
        """Get path to cue messages config file."""
        config_dir = Path.home() / '.marker_analysis_tool'
        config_dir.mkdir(parents=True, exist_ok=True)
        return config_dir / 'cue_messages.json'
    
    def save(self) -> None:
        """Save config to disk."""
        path = self.get_config_path()
        with open(path, 'w') as f:
            json.dump(self.to_dict(), f, indent=2)
        _LOGGER.info(f"Cue messages config saved to {path}")
    
    @classmethod
    def load(cls) -> 'CueMessagesConfig':
        """Load config from disk or return defaults."""
        path = cls.get_config_path()
        if path.exists():
            try:
                with open(path) as f:
                    data = json.load(f)
                config = cls.from_dict(data)
                _LOGGER.info(f"Cue messages config loaded from {path}")
                return config
            except Exception as e:
                _LOGGER.warning(f"Failed to load cue messages config: {e}")
        return cls()
    
    def get_all_cues(self) -> list[tuple[str, CueMessageBinding]]:
        """Get all cues as list of (name, binding) tuples."""
        return [
            ('cue1', self.cue1),
            ('cue2', self.cue2),
            ('cue3', self.cue3),
            ('cue4', self.cue4),
        ]
    
    def check_event(self, keycode: int, flags: int) -> CueMessageBinding | None:
        """Check if any cue matches the event. Returns the matching cue or None."""
        for name, cue in self.get_all_cues():
            if cue.matches_event(keycode, flags):
                return cue
        return None
