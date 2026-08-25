"""Mega categories configuration for grouping markers by themes."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)

# Default mega categories configuration
DEFAULT_MEGA_CATEGORIES = {
    "BIURO": {
        "keywords": [
            "dlugopis", "olowek", "papier", "teczka", "zeszyt", "pisze", 
            "foto", "kartka", "pioro", "klawiatura", "myszka", "laptop", 
            "stol", "ksiazka", "karteczka"
        ],
        "exact_keywords": []  # Keywords that must match exactly (not as substring)
    },
    "DIRT": {
        "keywords": [
            "dirt", "drzewo", "galaz", "roslina", "krzak", "lisc", "kwiat",
            "trawa", "ziemia", "sypie", "kopie", "lopata", "leje", "konewka", "bloto"
        ],
        "exact_keywords": []
    },
    "KUCHNIA": {
        "keywords": [
            "pije", "nalewa", "szkl", "kubek", "kawa", "fili", "lyzka", 
            "widelec", "sztucce", "lize", "kroi", "talerz", "miska", "jedzenie"
        ],
        "exact_keywords": ["je"]  # "je" must be exact word, not part of "jedzenie"
    }
}


class MegaCategoriesConfig:
    """Manages mega categories configuration."""
    
    def __init__(self, config_path: Path | None = None):
        if config_path is None:
            # Default to user's home directory
            config_dir = Path.home() / ".marker_analysis_tool"
            config_dir.mkdir(exist_ok=True)
            config_path = config_dir / "mega_categories.json"
        
        self.config_path = config_path
        self.categories = self._load_config()
    
    def _load_config(self) -> dict[str, dict[str, list[str]]]:
        """Load configuration from file or use defaults."""
        if not self.config_path.exists():
            _LOGGER.info("Creating default mega categories config at %s", self.config_path)
            self._save_config(DEFAULT_MEGA_CATEGORIES)
            return DEFAULT_MEGA_CATEGORIES.copy()
        
        try:
            with open(self.config_path, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                if not content:  # Empty file
                    _LOGGER.warning("Config file is empty, using defaults")
                    self._save_config(DEFAULT_MEGA_CATEGORIES)
                    return DEFAULT_MEGA_CATEGORIES.copy()
                config = json.loads(content)
                if not config or not isinstance(config, dict):  # Invalid or empty dict
                    _LOGGER.warning("Config file has invalid content, using defaults")
                    self._save_config(DEFAULT_MEGA_CATEGORIES)
                    return DEFAULT_MEGA_CATEGORIES.copy()
            _LOGGER.info("Loaded mega categories config from %s", self.config_path)
            return config
        except Exception as exc:
            _LOGGER.warning("Failed to load config, using defaults: %s", exc)
            return DEFAULT_MEGA_CATEGORIES.copy()
    
    def _save_config(self, config: dict[str, dict[str, list[str]]]) -> None:
        """Save configuration to file."""
        try:
            with open(self.config_path, 'w', encoding='utf-8') as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
            _LOGGER.info("Saved mega categories config to %s", self.config_path)
        except Exception as exc:
            _LOGGER.error("Failed to save config: %s", exc)
    
    def save(self) -> None:
        """Save current configuration."""
        self._save_config(self.categories)
    
    def reset_to_defaults(self) -> None:
        """Reset configuration to defaults."""
        self.categories = DEFAULT_MEGA_CATEGORIES.copy()
        self.save()
    
    def matches_category(self, marker_name: str, category_name: str) -> bool:
        """Check if marker name matches any keyword in the category."""
        if category_name not in self.categories:
            return False
        
        category = self.categories[category_name]
        marker_lower = marker_name.lower()
        marker_words = marker_lower.split()
        
        # Check exact keywords (must be exact word match)
        for exact_keyword in category.get("exact_keywords", []):
            if exact_keyword.lower() in marker_words:
                return True
        
        # Check substring keywords
        for keyword in category.get("keywords", []):
            if keyword.lower() in marker_lower:
                return True
        
        return False
    
    def count_markers_in_category(self, markers: list[Any], category_name: str) -> int:
        """Count how many markers belong to this mega category."""
        count = 0
        for marker in markers:
            name = getattr(marker, "name", "") or ""
            if self.matches_category(name, category_name):
                count += 1
        return count
    
    def get_markers_in_category(self, markers: list[Any], category_name: str) -> list[Any]:
        """Get all markers that belong to this mega category."""
        matching_markers = []
        for marker in markers:
            name = getattr(marker, "name", "") or ""
            if self.matches_category(name, category_name):
                matching_markers.append(marker)
        return matching_markers
    
    def get_suggestions(self, markers: list[Any], min_count: int = 5) -> list[tuple[str, int]]:
        """Get mega category suggestions (only if count >= min_count).
        
        Returns:
            List of (category_name, marker_count) tuples, sorted by count descending.
        """
        suggestions = []
        for category_name in self.categories.keys():
            count = self.count_markers_in_category(markers, category_name)
            if count >= min_count:
                suggestions.append((category_name, count))
        
        # Sort by count descending
        suggestions.sort(key=lambda x: x[1], reverse=True)
        return suggestions
    
    def get_suggestions_with_details(self, markers: list[Any], min_count: int = 5) -> list[tuple[str, int, dict[str, int]]]:
        """Get mega category suggestions with detailed marker breakdown.
        
        Returns:
            List of (category_name, total_count, marker_name_counts) tuples.
            marker_name_counts is a dict mapping normalized marker name to count.
        """
        suggestions = []
        for category_name in self.categories.keys():
            category_markers = self.get_markers_in_category(markers, category_name)
            if len(category_markers) < min_count:
                continue
            
            # Count occurrences of each unique marker name (normalized)
            marker_counts: dict[str, int] = {}
            for marker in category_markers:
                name = getattr(marker, "name", "") or ""
                # Normalize: remove U, UD, D, KILKA, WIELE, OFF, NA OFF
                normalized = self._normalize_marker_name(name)
                marker_counts[normalized] = marker_counts.get(normalized, 0) + 1
            
            suggestions.append((category_name, len(category_markers), marker_counts))
        
        # Sort by count descending
        suggestions.sort(key=lambda x: x[1], reverse=True)
        return suggestions
    
    def _normalize_marker_name(self, name: str) -> str:
        """Normalize marker name by removing ignored words for comparison."""
        ignored_words = {"U", "UD", "D", "KILKA", "WIELE", "OFF", "NA OFF"}
        words = name.strip().upper().split()
        filtered = [w for w in words if w not in ignored_words]
        return " ".join(filtered) if filtered else name.strip().upper()
    
    def get_keywords_for_category(self, category_name: str) -> list[str]:
        """Get all keywords (regular + exact) for a mega category."""
        if category_name not in self.categories:
            return []
        
        category = self.categories[category_name]
        all_keywords = []
        all_keywords.extend(category.get("keywords", []))
        all_keywords.extend(category.get("exact_keywords", []))
        return all_keywords
