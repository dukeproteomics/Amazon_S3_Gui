"""
Settings - AWS credentials and app preferences
"""

import json
from pathlib import Path


class Settings:
    DEFAULTS = {
        "aws_access_key":  "",
        "aws_secret_key":  "",
        "aws_region":      "us-east-1",
        "default_bucket":  "",
        "base_directory":  "",
        "max_key_length":  255,
        "theme":           "dark",
        "log_level":       "info",
    }

    def __init__(self):
        config_dir = Path.home() / ".config" / "s3_backup_manager"
        config_dir.mkdir(parents=True, exist_ok=True)
        self._path = config_dir / "settings.json"
        self._data = dict(self.DEFAULTS)
        self.load()

    def load(self):
        if self._path.exists():
            try:
                with open(self._path) as f:
                    saved = json.load(f)
                self._data.update(saved)
            except Exception:
                pass

    def save(self):
        with open(self._path, "w") as f:
            json.dump(self._data, f, indent=2)

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value):
        self._data[key] = value
        self.save()

    def update(self, data: dict):
        self._data.update(data)
        self.save()