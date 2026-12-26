"""Save system, manages player progress and settings.

Where the save lives is `storage.default_store()`'s decision: a file in the
user's data folder on desktop, window.localStorage in the browser.
"""

from __future__ import annotations

import copy
import json
import math
import sys
from pathlib import Path
from typing import Any

from .storage import LEGACY_SAVE_PATH, Store, default_store, is_browser

SAVE_NAME = "save.json"

_DEFAULT_DATA: dict[str, Any] = {
    "version": 1,
    "high_scores": {"1": 0, "2": 0, "3": 0, "4": 0},  # Per level high scores
    "best_times": {"1": 0, "2": 0, "3": 0, "4": 0},  # Seconds per level, 0 = no record
    "unlocked_levels": [True, True, True, True],  # Level unlock status
    "total_coins": 0,
    "audio_settings": {
        "master_volume": 1.0,
        "bgm_volume": 0.7,
        "sfx_volume": 0.8,
        "muted": False,
    },
    "key_bindings": {
        "left": "K_LEFT",
        "right": "K_RIGHT",
        "jump": "K_UP",
        "shoot": "K_s",
        "pause": "K_ESCAPE",
    },
    "achievements": {},
}


def default_data() -> dict[str, Any]:
    return copy.deepcopy(_DEFAULT_DATA)


def _valid_entry(section: str, key: str, value: Any) -> bool:
    if section == "achievements":
        return isinstance(value, bool)
    if key not in _DEFAULT_DATA[section]:
        return True  # Keep extensions from other versions of the game.
    if section == "high_scores":
        return type(value) is int and value >= 0
    if section == "best_times":
        return type(value) in (int, float) and 0 <= value < math.inf
    if section == "audio_settings" and key != "muted":
        return type(value) in (int, float) and 0 <= value <= 1
    return isinstance(value, type(_DEFAULT_DATA[section][key]))


class SaveManager:
    """Manages game save data.

    Save contents:
    - High scores (per level + global)
    - Level completion status (unlocked/locked)
    - Total coins
    - Audio settings
    - Key bindings
    """

    def __init__(self, store: Store, legacy_path: Path | None = None) -> None:
        self.store = store
        self.data: dict[str, Any] = default_data()
        self._can_save = True
        self._load(legacy_path)

    def _load(self, legacy_path: Path | None) -> None:
        """Load the save; adopt a pre-October-2026 save.json from beside the code once."""
        try:
            text = self.store.read(SAVE_NAME)
        except UnicodeDecodeError:
            self._quarantine()
            return
        except OSError:
            # A locked or temporarily unavailable save is not an empty slot.
            self._can_save = False
            print("[save] could not read save.json, using memory only", file=sys.stderr)
            return
        migrating = False
        if text is None and legacy_path is not None:
            try:
                text = legacy_path.read_text(encoding="utf-8")
                migrating = True
            except (OSError, UnicodeDecodeError):
                text = None
        if text is None:
            return
        try:
            loaded = json.loads(text)
            if not isinstance(loaded, dict):
                raise ValueError("save is not a JSON object")
        except (ValueError, RecursionError):
            if not migrating:
                self._quarantine()
            return
        repaired = self._merge_data(loaded)
        if repaired and not migrating:
            # Leave recoverable progress at the primary location until the
            # repaired save can replace it, even if only the backup fits.
            self._quarantine(keep_original=True)
        if migrating or repaired:
            self.save()

    def _quarantine(self, *, keep_original: bool = False) -> None:
        try:
            self.store.quarantine(SAVE_NAME, keep_original=keep_original)
        except OSError:
            self._can_save = False
            print("[save] could not back up save.json, using memory only", file=sys.stderr)

    def _merge_data(self, loaded: dict) -> bool:
        """Retain valid progress, supplying missing defaults from older saves.

        Return whether any invalid field had to be discarded.
        """
        repaired = False
        for key, value in loaded.items():
            default = self.data.get(key)
            if isinstance(default, dict):
                if not isinstance(value, dict):
                    repaired = True
                    continue
                for name, entry in value.items():
                    if _valid_entry(key, name, entry):
                        default[name] = entry
                    else:
                        repaired = True
            elif key == "unlocked_levels":
                if not isinstance(value, list):
                    repaired = True
                    continue
                for index, unlocked in enumerate(value):
                    if index >= len(default):
                        default.append(False)
                    if isinstance(unlocked, bool):
                        default[index] = unlocked
                    else:
                        repaired = True
            elif key == "total_coins" and (type(value) is not int or value < 0):
                repaired = True
            else:
                self.data[key] = value
        return repaired

    def save(self) -> None:
        """Write the save. A failure is reported and the previous save stays intact."""
        if not self._can_save:
            return
        # ASCII-only JSON: pygbag's bridge stores a string's UTF-8 bytes as
        # Latin-1 characters in localStorage, so non-ASCII text would not come
        # back as written. \u escapes survive.
        text = json.dumps(self.data, indent=2, ensure_ascii=True)
        try:
            self.store.write(SAVE_NAME, text)
        except OSError as exc:
            print(f"[save] could not write {SAVE_NAME}: {exc}", file=sys.stderr)

    # ---- High scores ----

    def get_high_score(self, level: int) -> int:
        """Get high score for the specified level."""
        return self.data["high_scores"].get(str(level), 0)

    def set_high_score(self, level: int, score: int) -> bool:
        """Set high score (only when new score is higher), returns whether updated."""
        key = str(level)
        current = self.data["high_scores"].get(key, 0)
        if score > current:
            self.data["high_scores"][key] = score
            self.save()
            return True
        return False

    # ---- Best times ----

    def get_best_time(self, level: int) -> float:
        """Get best time (seconds) for the specified level, 0 if no record."""
        return self.data["best_times"].get(str(level), 0)

    def set_best_time(self, level: int, elapsed: float) -> bool:
        """Set best time (only when new time is lower and > 0), returns whether updated."""
        key = str(level)
        current = self.data["best_times"].get(key, 0)
        if elapsed > 0 and (current == 0 or elapsed < current):
            self.data["best_times"][key] = elapsed
            self.save()
            return True
        return False

    # ---- Level unlocks ----

    def is_level_unlocked(self, level: int) -> bool:
        """Check if level is unlocked."""
        levels = self.data["unlocked_levels"]
        if 0 <= level - 1 < len(levels):
            return levels[level - 1]
        return False

    def unlock_level(self, level: int) -> None:
        """Unlock the specified level."""
        levels = self.data["unlocked_levels"]
        while len(levels) < level:
            levels.append(False)
        if level > 0:
            levels[level - 1] = True
        self.save()

    def get_unlocked_levels(self) -> list[bool]:
        """Get all level unlock statuses."""
        return list(self.data["unlocked_levels"])

    # ---- Coins ----

    def add_coins(self, amount: int) -> None:
        """Add to total coin count."""
        self.data["total_coins"] += amount
        self.save()

    def get_total_coins(self) -> int:
        """Get total coin count."""
        return self.data["total_coins"]

    # ---- Audio settings ----

    def get_audio_settings(self) -> dict:
        """Get audio settings."""
        return dict(self.data["audio_settings"])

    def set_audio_settings(self, settings: dict) -> None:
        """Set audio settings."""
        self.data["audio_settings"].update(settings)
        self.save()

    # ---- Key bindings ----

    def get_key_bindings(self) -> dict:
        """Get key bindings."""
        return dict(self.data["key_bindings"])

    def set_key_binding(self, action: str, key: str) -> None:
        """Set key binding."""
        self.data["key_bindings"][action] = key
        self.save()

    # ---- Achievements (reserved) ----

    def unlock_achievement(self, achievement_id: str) -> bool:
        """Unlock achievement, returns whether it was the first time."""
        if not self.has_achievement(achievement_id):
            self.data["achievements"][achievement_id] = True
            self.save()
            return True
        return False

    def has_achievement(self, achievement_id: str) -> bool:
        """Check if achievement is unlocked."""
        return self.data["achievements"].get(achievement_id, False)

    def reset(self) -> None:
        """Reset all save data."""
        self.data = default_data()
        self.save()


_instance: SaveManager | None = None


def get_save_manager() -> SaveManager:
    """The process-wide SaveManager, created on first use."""
    global _instance
    if _instance is None:
        legacy = None if is_browser() else LEGACY_SAVE_PATH
        _instance = SaveManager(default_store(), legacy_path=legacy)
    return _instance
