"""
Profile management for saving and loading application configurations.

Profiles store hotkey settings, mega categories, and cue messages.
"""
from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_LOGGER = logging.getLogger(__name__)


@dataclass
class Profile:
    """Represents a single configuration profile."""
    name: str
    is_default: bool = False
    
    def get_profile_dir(self) -> Path:
        """Get the directory for this profile's config files."""
        base_dir = Path.home() / '.marker_analysis_tool' / 'profiles' / self.name
        base_dir.mkdir(parents=True, exist_ok=True)
        return base_dir
    
    def get_hotkeys_path(self) -> Path:
        return self.get_profile_dir() / 'hotkey_settings.json'
    
    def get_mega_categories_path(self) -> Path:
        return self.get_profile_dir() / 'mega_categories.json'
    
    def get_cue_messages_path(self) -> Path:
        return self.get_profile_dir() / 'cue_messages.json'
    
    def exists(self) -> bool:
        """Check if profile directory exists."""
        return self.get_profile_dir().exists()
    
    def delete(self) -> bool:
        """Delete the profile directory."""
        try:
            profile_dir = self.get_profile_dir()
            if profile_dir.exists():
                shutil.rmtree(profile_dir)
            return True
        except Exception as e:
            _LOGGER.error(f"Failed to delete profile '{self.name}': {e}")
            return False


class ProfileManager:
    """Manages application configuration profiles."""
    
    DEFAULT_PROFILE_NAME = "Domyślny"
    
    def __init__(self):
        self._profiles: list[Profile] = []
        self._active_profile_name: str = self.DEFAULT_PROFILE_NAME
        self._config_path = Path.home() / '.marker_analysis_tool' / 'profiles.json'
        self._load_profiles_list()
    
    @property
    def profiles(self) -> list[Profile]:
        return self._profiles
    
    @property
    def active_profile(self) -> Profile:
        """Get the currently active profile."""
        for p in self._profiles:
            if p.name == self._active_profile_name:
                return p
        # Fallback to default
        return self._get_or_create_default()
    
    @property
    def active_profile_name(self) -> str:
        return self._active_profile_name
    
    def _get_or_create_default(self) -> Profile:
        """Get or create the default profile."""
        for p in self._profiles:
            if p.name == self.DEFAULT_PROFILE_NAME:
                return p
        # Create default profile
        default = Profile(name=self.DEFAULT_PROFILE_NAME, is_default=True)
        self._profiles.insert(0, default)
        return default
    
    def _load_profiles_list(self) -> None:
        """Load the list of profiles from config."""
        self._profiles = []
        
        if self._config_path.exists():
            try:
                with open(self._config_path) as f:
                    data = json.load(f)
                
                self._active_profile_name = data.get('active', self.DEFAULT_PROFILE_NAME)
                
                for p_data in data.get('profiles', []):
                    profile = Profile(
                        name=p_data.get('name', 'Unknown'),
                        is_default=p_data.get('is_default', False)
                    )
                    self._profiles.append(profile)
                    
            except Exception as e:
                _LOGGER.error(f"Failed to load profiles list: {e}")
        
        # Ensure default profile exists
        self._get_or_create_default()
        self._save_profiles_list()
    
    def _save_profiles_list(self) -> None:
        """Save the list of profiles to config."""
        try:
            self._config_path.parent.mkdir(parents=True, exist_ok=True)
            
            data = {
                'active': self._active_profile_name,
                'profiles': [
                    {'name': p.name, 'is_default': p.is_default}
                    for p in self._profiles
                ]
            }
            
            with open(self._config_path, 'w') as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
                
        except Exception as e:
            _LOGGER.error(f"Failed to save profiles list: {e}")
    
    def get_profile_names(self) -> list[str]:
        """Get list of all profile names."""
        return [p.name for p in self._profiles]
    
    def set_active_profile(self, name: str) -> bool:
        """Set the active profile by name."""
        for p in self._profiles:
            if p.name == name:
                self._active_profile_name = name
                self._save_profiles_list()
                _LOGGER.info(f"Switched to profile: {name}")
                return True
        return False
    
    def create_profile(self, name: str) -> Profile | None:
        """Create a new profile with the given name."""
        # Check if name already exists
        if any(p.name == name for p in self._profiles):
            _LOGGER.warning(f"Profile '{name}' already exists")
            return None
        
        # Sanitize name for filesystem
        safe_name = "".join(c for c in name if c.isalnum() or c in (' ', '-', '_')).strip()
        if not safe_name:
            _LOGGER.warning("Invalid profile name")
            return None
        
        profile = Profile(name=name, is_default=False)
        self._profiles.append(profile)
        self._save_profiles_list()
        
        _LOGGER.info(f"Created new profile: {name}")
        return profile
    
    def delete_profile(self, name: str) -> bool:
        """Delete a profile by name."""
        if name == self.DEFAULT_PROFILE_NAME:
            _LOGGER.warning("Cannot delete default profile")
            return False
        
        for i, p in enumerate(self._profiles):
            if p.name == name:
                # Delete profile files
                p.delete()
                
                # Remove from list
                self._profiles.pop(i)
                
                # If this was active, switch to default
                if self._active_profile_name == name:
                    self._active_profile_name = self.DEFAULT_PROFILE_NAME
                
                self._save_profiles_list()
                _LOGGER.info(f"Deleted profile: {name}")
                return True
        
        return False
    
    def rename_profile(self, old_name: str, new_name: str) -> bool:
        """Rename a profile."""
        if old_name == self.DEFAULT_PROFILE_NAME:
            _LOGGER.warning("Cannot rename default profile")
            return False
        
        if any(p.name == new_name for p in self._profiles):
            _LOGGER.warning(f"Profile '{new_name}' already exists")
            return False
        
        for p in self._profiles:
            if p.name == old_name:
                old_dir = p.get_profile_dir()
                p.name = new_name
                new_dir = p.get_profile_dir()
                
                # Move directory if it exists
                if old_dir.exists():
                    try:
                        old_dir.rename(new_dir)
                    except Exception as e:
                        _LOGGER.error(f"Failed to rename profile directory: {e}")
                
                # Update active if needed
                if self._active_profile_name == old_name:
                    self._active_profile_name = new_name
                
                self._save_profiles_list()
                _LOGGER.info(f"Renamed profile '{old_name}' to '{new_name}'")
                return True
        
        return False
    
    def save_current_config_to_profile(
        self,
        profile: Profile,
        hotkey_settings: Any,
        mega_categories: Any,
        cue_messages: Any
    ) -> bool:
        """Save current configuration to a profile."""
        try:
            profile_dir = profile.get_profile_dir()
            
            # Save hotkey settings
            with open(profile.get_hotkeys_path(), 'w') as f:
                json.dump(hotkey_settings.to_dict(), f, indent=2)
            
            # Save mega categories
            with open(profile.get_mega_categories_path(), 'w') as f:
                json.dump({'categories': mega_categories.categories}, f, indent=2, ensure_ascii=False)
            
            # Save cue messages
            with open(profile.get_cue_messages_path(), 'w') as f:
                json.dump(cue_messages.to_dict(), f, indent=2, ensure_ascii=False)
            
            _LOGGER.info(f"Saved configuration to profile: {profile.name}")
            return True
            
        except Exception as e:
            _LOGGER.error(f"Failed to save config to profile '{profile.name}': {e}")
            return False
    
    def load_config_from_profile(self, profile: Profile) -> tuple[dict, dict, dict] | None:
        """
        Load configuration from a profile.
        
        Returns:
            Tuple of (hotkey_settings_dict, mega_categories_dict, cue_messages_dict)
            or None if loading failed
        """
        try:
            hotkeys = {}
            categories = {}
            cue_messages = {}
            
            # Load hotkey settings
            hotkeys_path = profile.get_hotkeys_path()
            if hotkeys_path.exists():
                with open(hotkeys_path) as f:
                    hotkeys = json.load(f)
            
            # Load mega categories
            categories_path = profile.get_mega_categories_path()
            if categories_path.exists():
                with open(categories_path) as f:
                    data = json.load(f)
                    categories = data.get('categories', {})
            
            # Load cue messages
            cue_path = profile.get_cue_messages_path()
            if cue_path.exists():
                with open(cue_path) as f:
                    cue_messages = json.load(f)
            
            _LOGGER.info(f"Loaded configuration from profile: {profile.name}")
            return hotkeys, categories, cue_messages
            
        except Exception as e:
            _LOGGER.error(f"Failed to load config from profile '{profile.name}': {e}")
            return None
    
    def copy_main_config_to_profile(self, profile: Profile) -> bool:
        """Copy the main (non-profile) config files to a profile."""
        try:
            main_config_dir = Path.home() / '.marker_analysis_tool'
            profile_dir = profile.get_profile_dir()
            
            # Copy each config file if it exists
            for filename in ['hotkey_settings.json', 'mega_categories.json', 'cue_messages.json']:
                src = main_config_dir / filename
                dst = profile_dir / filename
                if src.exists():
                    shutil.copy2(src, dst)
            
            _LOGGER.info(f"Copied main config to profile: {profile.name}")
            return True
            
        except Exception as e:
            _LOGGER.error(f"Failed to copy config to profile '{profile.name}': {e}")
            return False
    
    def copy_profile_to_main_config(self, profile: Profile) -> bool:
        """Copy a profile's config files to the main config location."""
        try:
            main_config_dir = Path.home() / '.marker_analysis_tool'
            profile_dir = profile.get_profile_dir()
            
            # Copy each config file if it exists
            for filename in ['hotkey_settings.json', 'mega_categories.json', 'cue_messages.json']:
                src = profile_dir / filename
                dst = main_config_dir / filename
                if src.exists():
                    shutil.copy2(src, dst)
            
            _LOGGER.info(f"Copied profile '{profile.name}' to main config")
            return True
            
        except Exception as e:
            _LOGGER.error(f"Failed to copy profile '{profile.name}' to main config: {e}")
            return False
