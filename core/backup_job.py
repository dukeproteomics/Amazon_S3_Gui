"""
Backup Job - Configuration and scheduling model
"""

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime
from typing import Optional
from pathlib import Path

# Sync mode constants
SYNC_TIMESTAMP = "timestamp"   # Skip if S3 LastModified >= local mtime (fast, ideal for raw data)
SYNC_MD5       = "md5"         # Skip if MD5 hash matches (thorough, for editable files)
SYNC_ALWAYS    = "always"      # Always upload regardless


@dataclass
class BackupJob:
    name: str
    local_paths: list          # list of local folder paths to sync
    bucket: str
    prefix: str = ""           # optional extra prefix before folder name
    sync_mode: str = SYNC_TIMESTAMP
    enabled: bool = True
    schedule: str = "manual"
    schedule_time: str = "02:00"
    schedule_day: str = "monday"
    exclusions: list = field(default_factory=lambda: ["*.png"])
    raw_folder_fast_check: bool = False   # compare file counts for .raw folders
    last_run: Optional[str] = None
    last_status: str = "never"
    last_stats: dict = field(default_factory=dict)
    created: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "BackupJob":
        # Migrate old single local_path to local_paths list
        if "local_path" in data and "local_paths" not in data:
            data["local_paths"] = [data.pop("local_path")]
        data.pop("local_path", None)
        # Migrate old incremental bool to sync_mode
        if "incremental" in data and "sync_mode" not in data:
            data["sync_mode"] = SYNC_MD5 if data["incremental"] else SYNC_ALWAYS
        data.pop("incremental", None)
        # Default exclusions for old jobs
        if "exclusions" not in data:
            data["exclusions"] = ["*.png"]
        # Default fast check for old jobs
        if "raw_folder_fast_check" not in data:
            data["raw_folder_fast_check"] = False
        return cls(**{k: v for k, v in data.items() if k in cls.__dataclass_fields__})

    @property
    def folder_count(self) -> int:
        return len(self.local_paths)

    @property
    def paths_summary(self) -> str:
        """Short display string for the table."""
        if not self.local_paths:
            return "(none)"
        if len(self.local_paths) == 1:
            return self.local_paths[0]
        names = [Path(p).name for p in self.local_paths]
        return f"{len(names)} folders: {', '.join(names[:3])}{'...' if len(names) > 3 else ''}"


class JobStore:
    """Persist backup jobs to a JSON config file."""

    def __init__(self, config_path: str = None):
        if config_path is None:
            config_dir = Path.home() / ".config" / "s3_backup_manager"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "jobs.json"
        self.config_path = Path(config_path)
        self._jobs: list[BackupJob] = []
        self.load()

    def load(self):
        if self.config_path.exists():
            try:
                with open(self.config_path) as f:
                    data = json.load(f)
                self._jobs = [BackupJob.from_dict(j) for j in data.get("jobs", [])]
            except Exception:
                self._jobs = []

    def save(self):
        with open(self.config_path, "w") as f:
            json.dump({"jobs": [j.to_dict() for j in self._jobs]}, f, indent=2)

    def all(self) -> list[BackupJob]:
        return list(self._jobs)

    def get(self, name: str) -> Optional[BackupJob]:
        return next((j for j in self._jobs if j.name == name), None)

    def add(self, job: BackupJob):
        self._jobs.append(job)
        self.save()

    def update(self, job: BackupJob):
        for i, j in enumerate(self._jobs):
            if j.name == job.name:
                self._jobs[i] = job
                self.save()
                return

    def remove(self, name: str):
        self._jobs = [j for j in self._jobs if j.name != name]
        self.save()