"""
Cleanup Tab - Identify and delete local files/folders safely backed up to S3
Two tools:
  1. File Extension Cleanup  - targets specific file types older than N years
  2. .raw Folder Cleanup     - targets .raw folders older than N years
"""

import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QSplitter,
    QPlainTextEdit, QFrame, QLineEdit, QSpinBox, QTabWidget,
    QListWidget, QAbstractItemView, QGroupBox, QGridLayout,
    QCheckBox, QMessageBox, QFileDialog, QProgressBar
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QColor

from core.s3_manager import S3Manager
from core.settings import Settings


def format_size(size_bytes: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


def is_old_enough(path: str, months: int) -> bool:
    try:
        mtime = os.path.getmtime(path)
        return datetime.fromtimestamp(mtime) < datetime.now() - timedelta(days=30 * months)
    except OSError:
        return False


# ── Background workers ────────────────────────────────────────────────────────

class ExtensionScanThread(QThread):
    """Scan local project folders for files matching extensions, verify on S3."""
    progress = pyqtSignal(str, str)     # message, level
    result   = pyqtSignal(list)         # list of file dicts

    def __init__(self, s3: S3Manager, base_dir: str, bucket: str,
                 start: int, end: int, extensions: list,
                 age_months: int, auto_backup: bool = False):
        super().__init__()
        self.s3          = s3
        self.base_dir    = base_dir
        self.bucket      = bucket
        self.proj_start  = start
        self.proj_end    = end
        self.extensions  = [e.lower().strip() for e in extensions]
        self.age_months  = age_months
        self.auto_backup = auto_backup
        self._cancel     = False

    def cancel(self):
        self._cancel = True

    def run(self):
        base = Path(self.base_dir)
        eligible = []

        # Get project folders in range
        try:
            project_dirs = sorted(
                [d for d in base.iterdir()
                 if d.is_dir() and d.name.isdigit()
                 and self.proj_start <= int(d.name) <=self.proj_end],
                key=lambda d: int(d.name)
            )
        except Exception as e:
            self.progress.emit(f"ERROR scanning base directory: {e}", "error")
            self.result.emit([])
            return

        self.progress.emit(f"Found {len(project_dirs)} project folders in range.", "info")

        # Build S3 key set for the range — one bulk listing per project folder
        for proj in project_dirs:
            if self._cancel:
                break
            self.progress.emit(f"── Scanning {proj.name}", "info")

            # Fetch all S3 keys under this project prefix
            s3_keys = self._get_s3_keys(proj.name)
            if s3_keys is None:
                self.progress.emit(f"  S3 listing failed for {proj.name}", "error")
                continue

            self.progress.emit(f"  S3 objects: {len(s3_keys):,}", "info")

            # Walk local files
            for file_path in proj.rglob("*"):
                if self._cancel:
                    break
                if not file_path.is_file():
                    continue
                # Skip files inside .raw folders — handled by the .raw Folder Cleanup tool
                if any(p.suffix.lower() == ".raw" for p in file_path.parents):
                    continue
                if file_path.suffix.lower() not in self.extensions:
                    continue
                if not is_old_enough(str(file_path), self.age_months):
                    continue

                # Build expected S3 key
                relative  = file_path.relative_to(base)
                s3_key    = str(relative).replace("\\", "/")

                try:
                    stat        = file_path.stat()
                    local_size  = stat.st_size
                    local_mtime = datetime.fromtimestamp(stat.st_mtime)
                except OSError:
                    continue

                # Check if file exists on S3 and passes size/date verification
                s3_info    = s3_keys.get(s3_key)
                verified   = False

                if s3_info is not None:
                    s3_size  = s3_info["size"]
                    s3_mtime = s3_info["last_modified"].replace(tzinfo=None)
                    verified = (local_size == s3_size) and (s3_mtime >= local_mtime)

                if verified:
                    # All good — eligible for deletion
                    eligible.append({
                        "path":     str(file_path),
                        "s3_key":   s3_key,
                        "size":     local_size,
                        "modified": local_mtime,
                        "ext":      file_path.suffix.lower(),
                    })

                elif self.auto_backup:
                    # Missing or unverified — back it up first
                    reason = "not on S3" if s3_info is None else "size/date mismatch"
                    self.progress.emit(
                        f"  BACKUP  {file_path.name}  ({reason})", "warning"
                    )
                    backed_up = self._backup_file(file_path, s3_key)
                    if backed_up:
                        self.progress.emit(
                            f"  BACKED UP  {file_path.name} — now eligible", "success"
                        )
                        eligible.append({
                            "path":     str(file_path),
                            "s3_key":   s3_key,
                            "size":     local_size,
                            "modified": local_mtime,
                            "ext":      file_path.suffix.lower(),
                        })
                    else:
                        self.progress.emit(
                            f"  BACKUP FAILED  {file_path.name} — skipped", "error"
                        )

        self.progress.emit(f"Scan complete. {len(eligible):,} files eligible.", "success")
        self.result.emit(eligible)

    def _get_s3_keys(self, prefix: str) -> dict | None:
        """Returns {s3_key: {size, last_modified}} for all objects under prefix."""
        try:
            paginator = self.s3._client.get_paginator("list_objects_v2")
            keys = {}
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix + "/"):
                for obj in page.get("Contents", []):
                    keys[obj["Key"]] = {
                        "size":          obj["Size"],
                        "last_modified": obj["LastModified"],
                    }
            return keys
        except Exception:
            return None


    def _backup_file(self, file_path: Path, s3_key: str) -> bool:
        """Upload a single file to S3. Returns True on success."""
        try:
            self.s3._client.upload_file(str(file_path), self.bucket, s3_key)
            return True
        except Exception as e:
            return False


class RawFolderScanThread(QThread):
    """Scan local project folders for .raw folders, verify file counts on S3."""
    progress = pyqtSignal(str, str)
    result   = pyqtSignal(list)

    def __init__(self, s3: S3Manager, base_dir: str, bucket: str,
                 start: int, end: int, age_months: int, auto_backup: bool = False):
        super().__init__()
        self.s3          = s3
        self.base_dir    = base_dir
        self.bucket      = bucket
        self.proj_start  = start
        self.proj_end    = end
        self.age_months  = age_months
        self.auto_backup = auto_backup
        self._cancel     = False

    def cancel(self):
        self._cancel = True

    def run(self):
        base = Path(self.base_dir)
        eligible = []

        try:
            project_dirs = sorted(
                [d for d in base.iterdir()
                 if d.is_dir() and d.name.isdigit()
                 and self.proj_start <= int(d.name) <=self.proj_end],
                key=lambda d: int(d.name)
            )
        except Exception as e:
            self.progress.emit(f"ERROR: {e}", "error")
            self.result.emit([])
            return

        self.progress.emit(f"Found {len(project_dirs)} project folders in range.", "info")

        for proj in project_dirs:
            if self._cancel:
                break
            self.progress.emit(f"── Scanning {proj.name}", "info")

            # Find all .raw folders at any depth
            raw_folders = [
                d for d in proj.rglob("*")
                if d.is_dir() and d.suffix.lower() == ".raw"
                # Skip .raw folders nested inside another .raw folder
                and not any(p.suffix.lower() == ".raw" for p in d.parents)
            ]
            self.progress.emit(f"  Found {len(raw_folders)} .raw folders", "info")

            for raw_dir in raw_folders:
                if self._cancel:
                    break
                if not is_old_enough(str(raw_dir), self.age_months):
                    continue

                # Count local files
                local_files = [f for f in raw_dir.rglob("*") if f.is_file()]
                local_count = len(local_files)

                # Build S3 prefix for this .raw folder
                relative   = raw_dir.relative_to(base)
                s3_prefix  = str(relative).replace("\\", "/") + "/"

                # Compute local size
                try:
                    local_size = sum(f.stat().st_size for f in local_files)
                except OSError:
                    self.progress.emit(f"  Could not read local size: {raw_dir.name}", "error")
                    continue

                # Verify S3 count and size
                s3_count, s3_size = self._verify_s3(s3_prefix)

                verified = (
                    s3_count == local_count and
                    s3_size  == local_size  and
                    s3_count >= 0
                )

                if not verified:
                    if s3_count < 0:
                        reason = "S3 verification failed"
                    elif s3_count != local_count:
                        reason = f"count mismatch  local={local_count}  s3={s3_count}"
                    else:
                        reason = f"size mismatch  local={format_size(local_size)}  s3={format_size(s3_size)}"

                    if self.auto_backup:
                        self.progress.emit(
                            f"  BACKUP  {raw_dir.name}  ({reason})", "warning"
                        )
                        backed_up = self._backup_folder(raw_dir, s3_prefix, local_files)
                        if backed_up:
                            # Re-verify after backup
                            s3_count2, s3_size2 = self._verify_s3(s3_prefix)
                            if s3_count2 == local_count and s3_size2 == local_size:
                                self.progress.emit(
                                    f"  BACKED UP  {raw_dir.name} — now eligible", "success"
                                )
                                verified = True
                            else:
                                self.progress.emit(
                                    f"  BACKUP INCOMPLETE  {raw_dir.name} — skipped", "error"
                                )
                        else:
                            self.progress.emit(
                                f"  BACKUP FAILED  {raw_dir.name} — skipped", "error"
                            )
                    else:
                        self.progress.emit(
                            f"  MISMATCH  {raw_dir.name}  {reason}", "warning"
                        )

                if verified:
                    try:
                        mtime = datetime.fromtimestamp(os.path.getmtime(str(raw_dir)))
                        eligible.append({
                            "path":       str(raw_dir),
                            "s3_prefix":  s3_prefix,
                            "size":       local_size,
                            "modified":   mtime,
                            "file_count": local_count,
                        })
                        self.progress.emit(
                            f"  ELIGIBLE  {raw_dir.name}  ({local_count} files  {format_size(local_size)})",
                            "success"
                        )
                    except OSError:
                        pass

        self.progress.emit(f"Scan complete. {len(eligible):,} .raw folders eligible.", "success")
        self.result.emit(eligible)

    def _backup_folder(self, folder: Path, s3_prefix: str, local_files: list) -> bool:
        """Upload all files in a .raw folder to S3. Returns True if all succeeded."""
        base = Path(self.base_dir)
        any_failed = False
        for file_path in local_files:
            relative = file_path.relative_to(base)
            s3_key   = str(relative).replace("\\", "/")
            try:
                self.s3._client.upload_file(str(file_path), self.bucket, s3_key)
            except Exception:
                any_failed = True
        return not any_failed

    def _verify_s3(self, prefix: str) -> tuple[int, int]:
        """Returns (file_count, total_size) for real objects under prefix.
        Returns (-1, -1) on error. Excludes zero-byte folder placeholders."""
        try:
            paginator = self.s3._client.get_paginator("list_objects_v2")
            count = 0
            total_size = 0
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    if not (obj["Key"].endswith("/") and obj["Size"] == 0):
                        count += 1
                        total_size += obj["Size"]
            return count, total_size
        except Exception:
            return -1, -1


# ── Deletion worker threads ──────────────────────────────────────────────────

class FileDeleteThread(QThread):
    """Delete files in background, emitting progress."""
    progress = pyqtSignal(int, int, int, str)   # deleted, total, failed, eta
    log      = pyqtSignal(str, str)
    finished = pyqtSignal(int, int, int)         # deleted, failed, reclaimed

    def __init__(self, items: list):
        super().__init__()
        self._items   = items
        self._cancel  = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import time
        total     = len(self._items)
        deleted   = 0
        failed    = 0
        reclaimed = 0
        t_start   = time.monotonic()

        for i, item in enumerate(self._items):
            if self._cancel:
                self.log.emit("Deletion cancelled by user.", "warning")
                break
            try:
                os.remove(item["path"])
                deleted   += 1
                reclaimed += item["size"]
            except OSError as e:
                failed += 1
                self.log.emit(f"FAIL  {item['path']} — {e}", "error")

            # Emit progress every 50 items or on last item
            if (i + 1) % 50 == 0 or (i + 1) == total:
                elapsed = time.monotonic() - t_start
                rate    = (i + 1) / elapsed if elapsed > 0 else 0
                remaining = int((total - i - 1) / rate) if rate > 0 else 0
                eta = f"{remaining // 60}m {remaining % 60}s remaining" if remaining > 0 else "almost done"
                self.progress.emit(deleted, total, failed, eta)

        self.finished.emit(deleted, failed, reclaimed)


class FolderDeleteThread(QThread):
    """Delete folders in background, emitting progress."""
    progress = pyqtSignal(int, int, int, str)   # deleted, total, failed, eta
    log      = pyqtSignal(str, str)
    finished = pyqtSignal(int, int, int)         # deleted, failed, reclaimed

    def __init__(self, items: list):
        super().__init__()
        self._items  = items
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import time
        total     = len(self._items)
        deleted   = 0
        failed    = 0
        reclaimed = 0
        t_start   = time.monotonic()

        for i, item in enumerate(self._items):
            if self._cancel:
                self.log.emit("Deletion cancelled by user.", "warning")
                break
            try:
                shutil.rmtree(item["path"])
                deleted   += 1
                reclaimed += item["size"]
            except OSError as e:
                failed += 1
                self.log.emit(f"FAIL  {item['path']} — {e}", "error")

            if (i + 1) % 10 == 0 or (i + 1) == total:
                elapsed = time.monotonic() - t_start
                rate    = (i + 1) / elapsed if elapsed > 0 else 0
                remaining = int((total - i - 1) / rate) if rate > 0 else 0
                eta = f"{remaining // 60}m {remaining % 60}s remaining" if remaining > 0 else "almost done"
                self.progress.emit(deleted, total, failed, eta)

        self.finished.emit(deleted, failed, reclaimed)


# ── Shared confirm dialog logic ───────────────────────────────────────────────

def triple_confirm(parent, item_count: int, confirm_phrase: str, description: str) -> bool:
    """Three-step confirmation dialog. Returns True only if all three pass."""
    r1 = QMessageBox.warning(
        parent, "Confirm Deletion",
        f"You are about to permanently delete {item_count:,} {description}.\n\n"
        "This CANNOT be undone. Are you sure?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
    )
    if r1 != QMessageBox.StandardButton.Yes:
        return False

    from PyQt6.QtWidgets import QInputDialog
    text, ok = QInputDialog.getText(
        parent, "Type Confirmation Phrase",
        f"Type  '{confirm_phrase}'  to continue:"
    )
    if not ok or text.strip() != confirm_phrase:
        QMessageBox.information(parent, "Cancelled", "Deletion cancelled.")
        return False

    count_text, ok2 = QInputDialog.getText(
        parent, "Final Confirmation",
        f"Type the number of items to delete ({item_count}) to confirm:"
    )
    if not ok2 or count_text.strip() != str(item_count):
        QMessageBox.information(parent, "Cancelled", "Deletion cancelled.")
        return False

    return True


# ── Extension Cleanup panel ───────────────────────────────────────────────────

class ExtensionCleanupPanel(QWidget):
    def __init__(self, s3: S3Manager, settings: Settings):
        super().__init__()
        self.s3       = s3
        self.settings = settings
        self._workers  = []   # holds thread refs to prevent Qt property interception
        self._results = []
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # ── Config ───────────────────────────────────────────────
        cfg = QGroupBox("SCAN CONFIGURATION")
        cfg_grid = QGridLayout(cfg)
        cfg_grid.setSpacing(8)
        cfg_grid.setColumnMinimumWidth(0, 130)

        def lbl(t):
            l = QLabel(t); l.setObjectName("dimLabel"); return l

        # Base dir
        base_row = QHBoxLayout()
        self._base_edit = QLineEdit(self.settings.get("base_directory", ""))
        self._base_edit.setPlaceholderText("/path/to/RawData")
        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.setMinimumWidth(90)
        browse_btn.clicked.connect(self._browse)
        base_row.addWidget(self._base_edit)
        base_row.addWidget(browse_btn)
        base_w = QWidget(); base_w.setLayout(base_row)
        cfg_grid.addWidget(lbl("Base Directory"), 0, 0)
        cfg_grid.addWidget(base_w, 0, 1)

        # Bucket
        self._bucket_edit = QLineEdit(self.settings.get("default_bucket", ""))
        self._bucket_edit.setPlaceholderText("my-bucket-name")
        cfg_grid.addWidget(lbl("S3 Bucket"), 1, 0)
        cfg_grid.addWidget(self._bucket_edit, 1, 1)

        # Range
        range_row = QHBoxLayout()
        self._proj_start_spin = QSpinBox()
        self._proj_start_spin.setRange(0, 999999)
        self._proj_start_spin.setValue(10000)
        self._proj_end_spin = QSpinBox()
        self._proj_end_spin.setRange(0, 999999)
        self._proj_end_spin.setValue(10999)
        range_row.addWidget(QLabel("From:"))
        range_row.addWidget(self._proj_start_spin)
        range_row.addWidget(QLabel("  To:"))
        range_row.addWidget(self._proj_end_spin)
        range_row.addStretch()
        range_w = QWidget(); range_w.setLayout(range_row)
        cfg_grid.addWidget(lbl("Project Range"), 2, 0)
        cfg_grid.addWidget(range_w, 2, 1)

        # Age
        age_row = QHBoxLayout()
        self._age_months_spin = QSpinBox()
        self._age_months_spin.setRange(1, 240)
        self._age_months_spin.setValue(48)
        self._age_months_spin.setFixedWidth(80)
        age_row.addWidget(self._age_months_spin)
        age_row.addWidget(QLabel("months"))
        age_row.addStretch()
        age_w = QWidget(); age_w.setLayout(age_row)
        cfg_grid.addWidget(lbl("Minimum Age"), 3, 0)
        cfg_grid.addWidget(age_w, 3, 1)

        # Extensions
        cfg_grid.addWidget(lbl("Extensions"), 4, 0)
        ext_col = QVBoxLayout()
        self._ext_list = QListWidget()
        self._ext_list.setFixedHeight(80)
        for ext in [".wiff", ".htrms", ".raw"]:
            self._ext_list.addItem(ext)
        ext_add_row = QHBoxLayout()
        self._ext_input = QLineEdit()
        self._ext_input.setPlaceholderText(".ext")
        self._ext_input.setFixedWidth(100)
        self._ext_input.returnPressed.connect(self._add_ext)
        add_btn = QPushButton("Add")
        add_btn.setObjectName("secondaryBtn")
        add_btn.setMinimumWidth(80)
        add_btn.clicked.connect(self._add_ext)
        rem_btn = QPushButton("Remove")
        rem_btn.setObjectName("dangerBtn")
        rem_btn.setMinimumWidth(90)
        rem_btn.clicked.connect(self._remove_ext)
        ext_add_row.addWidget(self._ext_input)
        ext_add_row.addWidget(add_btn)
        ext_add_row.addWidget(rem_btn)
        ext_add_row.addStretch()
        ext_col.addWidget(self._ext_list)
        ext_col.addLayout(ext_add_row)
        ext_w = QWidget(); ext_w.setLayout(ext_col)
        cfg_grid.addWidget(ext_w, 4, 1)

        # Auto-backup checkbox
        self._auto_backup_chk = QCheckBox(
            "Auto-backup unverified files before marking eligible"
        )
        self._auto_backup_chk.setChecked(False)
        self._auto_backup_chk.setToolTip(
            "If a file is missing from S3 or fails size/date verification,\n"
            "it will be uploaded before being marked eligible for deletion."
        )
        cfg_grid.addWidget(lbl(""), 5, 0)
        cfg_grid.addWidget(self._auto_backup_chk, 5, 1)

        layout.addWidget(cfg)

        # ── Action buttons ────────────────────────────────────────
        btn_row = QHBoxLayout()
        self._scan_btn = QPushButton("▶  SCAN")
        self._scan_btn.setObjectName("primaryBtn")
        self._scan_btn.setFixedHeight(36)
        self._scan_btn.clicked.connect(self._start_scan)
        self._cancel_btn = QPushButton("■  CANCEL")
        self._cancel_btn.setObjectName("dangerBtn")
        self._cancel_btn.setFixedHeight(36)
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self._cancel_scan)
        self._export_btn = QPushButton("Export List")
        self._export_btn.setObjectName("secondaryBtn")
        self._export_btn.setFixedHeight(36)
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export)
        self._delete_btn = QPushButton("🗑  DELETE ELIGIBLE FILES")
        self._delete_btn.setObjectName("dangerBtn")
        self._delete_btn.setFixedHeight(36)
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._delete_files)
        btn_row.addWidget(self._scan_btn)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._export_btn)
        btn_row.addWidget(self._delete_btn)
        layout.addLayout(btn_row)

        # ── Splitter: results table + log ─────────────────────────
        splitter = QSplitter(Qt.Orientation.Vertical)

        self._table = QTableWidget()
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels(["FILE PATH", "EXT", "SIZE", "MODIFIED"])
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(1, 70)
        self._table.setColumnWidth(2, 90)
        self._table.setColumnWidth(3, 140)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        splitter.addWidget(self._table)

        log_frame = QFrame()
        log_frame.setObjectName("card")
        log_layout = QVBoxLayout(log_frame)
        log_layout.setContentsMargins(6, 6, 6, 6)
        self._progress = QProgressBar()
        self._progress.setVisible(False)
        self._progress.setTextVisible(False)
        self._progress.setRange(0, 0)   # indeterminate
        log_layout.addWidget(self._progress)
        self._log = QPlainTextEdit()
        self._log.setObjectName("logOutput")
        self._log.setReadOnly(True)
        log_layout.addWidget(self._log)
        splitter.addWidget(log_frame)
        splitter.setSizes([300, 200])
        layout.addWidget(splitter)

        self._summary_lbl = QLabel("")
        self._summary_lbl.setObjectName("dimLabel")
        layout.addWidget(self._summary_lbl)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Select Base Directory")
        if path:
            self._base_edit.setText(path)

    def _add_ext(self):
        ext = self._ext_input.text().strip().lower()
        if ext and not ext.startswith("."):
            ext = "." + ext
        if ext:
            existing = [self._ext_list.item(i).text() for i in range(self._ext_list.count())]
            if ext not in existing:
                self._ext_list.addItem(ext)
            self._ext_input.clear()

    def _remove_ext(self):
        for item in self._ext_list.selectedItems():
            self._ext_list.takeItem(self._ext_list.row(item))

    def _start_scan(self):
        base   = self._base_edit.text().strip()
        bucket = self._bucket_edit.text().strip()
        if not base or not bucket:
            QMessageBox.warning(self, "Missing Info", "Please set Base Directory and S3 Bucket.")
            return
        exts = [self._ext_list.item(i).text() for i in range(self._ext_list.count())]
        if not exts:
            QMessageBox.warning(self, "No Extensions", "Add at least one file extension.")
            return

        self._results = []
        self._table.setRowCount(0)
        self._log.clear()
        self._delete_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._scan_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress.setVisible(True)

        t = ExtensionScanThread(
            self.s3, base, bucket,
            self._proj_start_spin.value(), self._proj_end_spin.value(),
            exts, self._age_months_spin.value(),
            auto_backup=self._auto_backup_chk.isChecked()
        )
        self._workers = [t]
        t.progress.connect(self._log_msg)
        t.result.connect(self._on_result)
        t.start()

    def _cancel_scan(self):
        if self._workers:
            self._workers[0].cancel()
        self._cancel_btn.setEnabled(False)

    def _on_result(self, results: list):
        self._results = results
        self._scan_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)
        self._progress.setVisible(False)
        self._populate_table(results)
        total_size = sum(r["size"] for r in results)
        self._summary_lbl.setText(
            f"{len(results):,} files eligible  ·  {format_size(total_size)} reclaimable"
        )
        self._delete_btn.setEnabled(bool(results))
        self._export_btn.setEnabled(bool(results))

    def _populate_table(self, results: list):
        self._table.setRowCount(len(results))
        for r, item in enumerate(results):
            self._table.setItem(r, 0, QTableWidgetItem(item["path"]))
            self._table.setItem(r, 1, QTableWidgetItem(item["ext"]))
            self._table.setItem(r, 2, QTableWidgetItem(format_size(item["size"])))
            self._table.setItem(r, 3, QTableWidgetItem(item["modified"].strftime("%Y-%m-%d")))

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save File List", f"files_to_delete_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            "Text Files (*.txt)"
        )
        if not path:
            return
        total_size = sum(r["size"] for r in self._results)
        with open(path, "w") as f:
            f.write(f"Files eligible for deletion — {datetime.now()}\n")
            f.write(f"Total: {len(self._results):,} files  {format_size(total_size)}\n")
            f.write("-" * 80 + "\n")
            for item in sorted(self._results, key=lambda x: x["path"]):
                f.write(f"{item['path']}  ({format_size(item['size'])})\n")
        self._log_msg(f"List saved to {path}", "success")

    def _delete_files(self):
        if not self._results:
            return
        if not triple_confirm(self, len(self._results), "DELETE_FILES", "files"):
            return

        self._scan_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress.setRange(0, len(self._results))
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.setVisible(True)
        self._log_msg(f"Deleting {len(self._results):,} files...", "info")

        t = FileDeleteThread(self._results)
        self._workers = [t]
        t.progress.connect(self._on_delete_progress)
        t.log.connect(self._log_msg)
        t.finished.connect(self._on_delete_done)
        t.start()

    def _on_delete_progress(self, deleted: int, total: int, failed: int, eta: str):
        self._progress.setValue(deleted + failed)
        self._summary_lbl.setText(
            f"Deleting...  {deleted + failed:,} / {total:,}  ·  {failed} failed  ·  {eta}"
        )

    def _on_delete_done(self, deleted: int, failed: int, reclaimed: int):
        self._progress.setVisible(False)
        self._progress.setTextVisible(False)
        self._cancel_btn.setEnabled(False)
        self._scan_btn.setEnabled(True)
        self._log_msg(
            f"Deleted {deleted:,} files  ·  {format_size(reclaimed)} reclaimed", "success"
        )
        if failed:
            self._log_msg(f"{failed} deletions failed — see log above", "error")
        self._results = []
        self._table.setRowCount(0)
        self._summary_lbl.setText(
            f"Done. Deleted {deleted:,} files  ·  {format_size(reclaimed)} reclaimed"
            + (f"  ·  {failed} failed" if failed else "")
        )

    def _log_msg(self, msg: str, level: str = "info"):
        colors = {"success": "#4af0c4", "error": "#ff6666",
                  "warning": "#ffbb44", "info": "#c8d0e0"}
        color = colors.get(level, "#c8d0e0")
        self._log.appendHtml(
            f'<span style="color:{color}; font-family: Courier New;">{msg}</span>'
        )


# ── .raw Folder Cleanup panel ─────────────────────────────────────────────────

class RawFolderCleanupPanel(QWidget):
    def __init__(self, s3: S3Manager, settings: Settings):
        super().__init__()
        self.s3       = s3
        self.settings = settings
        self._workers  = []   # holds thread refs to prevent Qt property interception
        self._results = []
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        cfg = QGroupBox("SCAN CONFIGURATION")
        cfg_grid = QGridLayout(cfg)
        cfg_grid.setSpacing(8)
        cfg_grid.setColumnMinimumWidth(0, 130)

        def lbl(t):
            l = QLabel(t); l.setObjectName("dimLabel"); return l

        base_row = QHBoxLayout()
        self._base_edit = QLineEdit(self.settings.get("base_directory", ""))
        self._base_edit.setPlaceholderText("/path/to/RawData")
        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.setMinimumWidth(90)
        browse_btn.clicked.connect(self._browse)
        base_row.addWidget(self._base_edit)
        base_row.addWidget(browse_btn)
        base_w = QWidget(); base_w.setLayout(base_row)
        cfg_grid.addWidget(lbl("Base Directory"), 0, 0)
        cfg_grid.addWidget(base_w, 0, 1)

        self._bucket_edit = QLineEdit(self.settings.get("default_bucket", ""))
        self._bucket_edit.setPlaceholderText("my-bucket-name")
        cfg_grid.addWidget(lbl("S3 Bucket"), 1, 0)
        cfg_grid.addWidget(self._bucket_edit, 1, 1)

        range_row = QHBoxLayout()
        self._proj_start_spin = QSpinBox()
        self._proj_start_spin.setRange(0, 999999)
        self._proj_start_spin.setValue(10000)
        self._proj_end_spin = QSpinBox()
        self._proj_end_spin.setRange(0, 999999)
        self._proj_end_spin.setValue(10999)
        range_row.addWidget(QLabel("From:"))
        range_row.addWidget(self._proj_start_spin)
        range_row.addWidget(QLabel("  To:"))
        range_row.addWidget(self._proj_end_spin)
        range_row.addStretch()
        range_w = QWidget(); range_w.setLayout(range_row)
        cfg_grid.addWidget(lbl("Project Range"), 2, 0)
        cfg_grid.addWidget(range_w, 2, 1)

        age_row = QHBoxLayout()
        self._age_months_spin = QSpinBox()
        self._age_months_spin.setRange(1, 240)
        self._age_months_spin.setValue(48)
        self._age_months_spin.setFixedWidth(80)
        age_row.addWidget(self._age_months_spin)
        age_row.addWidget(QLabel("months"))
        age_row.addStretch()
        age_w = QWidget(); age_w.setLayout(age_row)
        cfg_grid.addWidget(lbl("Minimum Age"), 3, 0)
        cfg_grid.addWidget(age_w, 3, 1)

        # Auto-backup checkbox
        self._auto_backup_chk = QCheckBox(
            "Auto-backup unverified folders before marking eligible"
        )
        self._auto_backup_chk.setChecked(False)
        self._auto_backup_chk.setToolTip(
            "If a .raw folder is missing from S3 or fails count/size verification,\n"
            "all its files will be uploaded before it is marked eligible for deletion."
        )
        cfg_grid.addWidget(lbl(""), 4, 0)
        cfg_grid.addWidget(self._auto_backup_chk, 4, 1)

        layout.addWidget(cfg)

        btn_row = QHBoxLayout()
        self._scan_btn = QPushButton("▶  SCAN")
        self._scan_btn.setObjectName("primaryBtn")
        self._scan_btn.setFixedHeight(36)
        self._scan_btn.clicked.connect(self._start_scan)
        self._cancel_btn = QPushButton("■  CANCEL")
        self._cancel_btn.setObjectName("dangerBtn")
        self._cancel_btn.setFixedHeight(36)
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self._cancel_scan)
        self._export_btn = QPushButton("Export List")
        self._export_btn.setObjectName("secondaryBtn")
        self._export_btn.setFixedHeight(36)
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export)
        self._delete_btn = QPushButton("🗑  DELETE ELIGIBLE FOLDERS")
        self._delete_btn.setObjectName("dangerBtn")
        self._delete_btn.setFixedHeight(36)
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._delete_folders)
        btn_row.addWidget(self._scan_btn)
        btn_row.addWidget(self._cancel_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._export_btn)
        btn_row.addWidget(self._delete_btn)
        layout.addLayout(btn_row)

        splitter = QSplitter(Qt.Orientation.Vertical)

        self._table = QTableWidget()
        self._table.setColumnCount(4)
        self._table.setHorizontalHeaderLabels(["FOLDER PATH", "FILES", "SIZE", "MODIFIED"])
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(1, 70)
        self._table.setColumnWidth(2, 90)
        self._table.setColumnWidth(3, 140)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        splitter.addWidget(self._table)

        log_frame = QFrame()
        log_frame.setObjectName("card")
        log_layout = QVBoxLayout(log_frame)
        log_layout.setContentsMargins(6, 6, 6, 6)
        self._progress = QProgressBar()
        self._progress.setVisible(False)
        self._progress.setTextVisible(False)
        self._progress.setRange(0, 0)
        log_layout.addWidget(self._progress)
        self._log = QPlainTextEdit()
        self._log.setObjectName("logOutput")
        self._log.setReadOnly(True)
        log_layout.addWidget(self._log)
        splitter.addWidget(log_frame)
        splitter.setSizes([300, 200])
        layout.addWidget(splitter)

        self._summary_lbl = QLabel("")
        self._summary_lbl.setObjectName("dimLabel")
        layout.addWidget(self._summary_lbl)

    def _browse(self):
        path = QFileDialog.getExistingDirectory(self, "Select Base Directory")
        if path:
            self._base_edit.setText(path)

    def _start_scan(self):
        base   = self._base_edit.text().strip()
        bucket = self._bucket_edit.text().strip()
        if not base or not bucket:
            QMessageBox.warning(self, "Missing Info", "Please set Base Directory and S3 Bucket.")
            return

        self._results = []
        self._table.setRowCount(0)
        self._log.clear()
        self._delete_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._scan_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress.setVisible(True)

        t = RawFolderScanThread(
            self.s3, base, bucket,
            self._proj_start_spin.value(), self._proj_end_spin.value(),
            self._age_months_spin.value(),
            auto_backup=self._auto_backup_chk.isChecked()
        )
        self._workers = [t]
        t.progress.connect(self._log_msg)
        t.result.connect(self._on_result)
        t.start()

    def _cancel_scan(self):
        if self._workers:
            self._workers[0].cancel()
        self._cancel_btn.setEnabled(False)

    def _on_result(self, results: list):
        self._results = results
        self._scan_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)
        self._progress.setVisible(False)
        self._table.setRowCount(len(results))
        total_size = 0
        for r, item in enumerate(results):
            total_size += item["size"]
            self._table.setItem(r, 0, QTableWidgetItem(item["path"]))
            self._table.setItem(r, 1, QTableWidgetItem(str(item["file_count"])))
            self._table.setItem(r, 2, QTableWidgetItem(format_size(item["size"])))
            self._table.setItem(r, 3, QTableWidgetItem(item["modified"].strftime("%Y-%m-%d")))
        self._summary_lbl.setText(
            f"{len(results):,} .raw folders eligible  ·  {format_size(total_size)} reclaimable"
        )
        self._delete_btn.setEnabled(bool(results))
        self._export_btn.setEnabled(bool(results))

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Folder List",
            f"raw_folders_to_delete_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            "Text Files (*.txt)"
        )
        if not path:
            return
        total_size = sum(r["size"] for r in self._results)
        with open(path, "w") as f:
            f.write(f".raw folders eligible for deletion — {datetime.now()}\n")
            f.write(f"Total: {len(self._results):,} folders  {format_size(total_size)}\n")
            f.write("-" * 80 + "\n")
            for item in sorted(self._results, key=lambda x: x["path"]):
                f.write(f"{item['path']}  ({format_size(item['size'])}, {item['file_count']} files)\n")
        self._log_msg(f"List saved to {path}", "success")

    def _delete_folders(self):
        if not self._results:
            return
        if not triple_confirm(self, len(self._results), "DELETE_RAW_FOLDERS", ".raw folders"):
            return

        self._scan_btn.setEnabled(False)
        self._delete_btn.setEnabled(False)
        self._export_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress.setRange(0, len(self._results))
        self._progress.setValue(0)
        self._progress.setTextVisible(True)
        self._progress.setVisible(True)
        self._log_msg(f"Deleting {len(self._results):,} .raw folders...", "info")

        t = FolderDeleteThread(self._results)
        self._workers = [t]
        t.progress.connect(self._on_delete_progress)
        t.log.connect(self._log_msg)
        t.finished.connect(self._on_delete_done)
        t.start()

    def _on_delete_progress(self, deleted: int, total: int, failed: int, eta: str):
        self._progress.setValue(deleted + failed)
        self._summary_lbl.setText(
            f"Deleting...  {deleted + failed:,} / {total:,}  ·  {failed} failed  ·  {eta}"
        )

    def _on_delete_done(self, deleted: int, failed: int, reclaimed: int):
        self._progress.setVisible(False)
        self._progress.setTextVisible(False)
        self._cancel_btn.setEnabled(False)
        self._scan_btn.setEnabled(True)
        self._log_msg(
            f"Deleted {deleted:,} .raw folders  ·  {format_size(reclaimed)} reclaimed", "success"
        )
        if failed:
            self._log_msg(f"{failed} deletions failed — see log above", "error")
        self._results = []
        self._table.setRowCount(0)
        self._summary_lbl.setText(
            f"Done. Deleted {deleted:,} folders  ·  {format_size(reclaimed)} reclaimed"
            + (f"  ·  {failed} failed" if failed else "")
        )

    def _log_msg(self, msg: str, level: str = "info"):
        colors = {"success": "#4af0c4", "error": "#ff6666",
                  "warning": "#ffbb44", "info": "#c8d0e0"}
        color = colors.get(level, "#c8d0e0")
        self._log.appendHtml(
            f'<span style="color:{color}; font-family: Courier New;">{msg}</span>'
        )


# ── Main Cleanup Tab ──────────────────────────────────────────────────────────

class CleanupTab(QWidget):
    def __init__(self, s3: S3Manager, settings: Settings):
        super().__init__()
        self.s3       = s3
        self.settings = settings
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 24)
        layout.setSpacing(0)

        title = QLabel("CLEANUP")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        sub = QLabel("SAFELY REMOVE LOCAL FILES CONFIRMED ON S3")
        sub.setObjectName("pageSubtitle")
        layout.addWidget(sub)
        layout.addSpacing(8)

        tabs = QTabWidget()
        tabs.addTab(
            ExtensionCleanupPanel(self.s3, self.settings),
            "File Extension Cleanup"
        )
        tabs.addTab(
            RawFolderCleanupPanel(self.s3, self.settings),
            ".raw Folder Cleanup"
        )
        layout.addWidget(tabs)