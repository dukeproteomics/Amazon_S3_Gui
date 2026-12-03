"""
S3 Browser Tab - Folder-by-folder navigation using S3 common prefixes
Includes Glacier restore: select files/folders, request restore, auto-download when ready.
"""

import json
import os
import time
from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QComboBox, QFrame,
    QSplitter, QFileDialog, QMessageBox, QAbstractItemView, QProgressBar,
    QPlainTextEdit, QGroupBox, QGridLayout, QLineEdit
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer
from PyQt6.QtGui import QFont, QColor

from core.s3_manager import S3Manager
from core.settings import Settings

QUEUE_FILE = os.path.expanduser("~/.config/s3_backup_manager/restore_queue.json")
POLL_INTERVAL_MS = 30 * 60 * 1000   # 30 minutes


def format_size(size: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


# ── Background threads ────────────────────────────────────────────────────────

class ListLevelThread(QThread):
    """Lists one level of S3 — folders (common prefixes) + files at current prefix."""
    result = pyqtSignal(list, list)   # folders, files

    def __init__(self, s3: S3Manager, bucket: str, prefix: str = ""):
        super().__init__()
        self.s3     = s3
        self.bucket = bucket
        self.prefix = prefix

    def run(self):
        folders, files = [], []
        try:
            paginator = self.s3._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(
                Bucket=self.bucket, Prefix=self.prefix, Delimiter="/"
            ):
                for cp in page.get("CommonPrefixes") or []:
                    folders.append(cp["Prefix"])
                for obj in page.get("Contents") or []:
                    if obj["Key"] != self.prefix:
                        files.append({
                            "key":           obj["Key"],
                            "size":          obj["Size"],
                            "last_modified": obj["LastModified"],
                            "etag":          obj["ETag"].strip('"'),
                            "storage_class": obj.get("StorageClass", "STANDARD"),
                        })
        except Exception:
            pass
        self.result.emit(folders, files)


class RestoreRequestThread(QThread):
    """Sends Glacier restore requests for a list of S3 keys/prefixes."""
    progress = pyqtSignal(str, str)   # message, level
    done     = pyqtSignal(list)       # list of queued restore dicts

    def __init__(self, s3: S3Manager, bucket: str, items: list,
                 tier: str, dest_dir: str):
        super().__init__()
        self.s3       = s3
        self.bucket   = bucket
        self.items    = items    # list of {"type": "file"|"folder", "key": str}
        self.tier     = tier
        self.dest_dir = dest_dir

    def run(self):
        queued = []
        for item in self.items:
            if item["type"] == "file":
                ok = self._request_key(item["key"])
                if ok:
                    queued.append({
                        "key":        item["key"],
                        "type":       "file",
                        "bucket":     self.bucket,
                        "dest_dir":   self.dest_dir,
                        "tier":       self.tier,
                        "status":     "Pending",
                        "requested":  datetime.now().isoformat(),
                        "size":       item.get("size", 0),
                    })
                    self.progress.emit(f"  Requested: {item['key']}", "success")
                else:
                    self.progress.emit(f"  FAILED:    {item['key']}", "error")
            else:
                # Folder — list all keys under prefix then request each
                keys = self._list_prefix(item["key"])
                self.progress.emit(
                    f"  Folder {item['key']} — {len(keys)} objects", "info"
                )
                for key_info in keys:
                    ok = self._request_key(key_info["key"])
                    if ok:
                        queued.append({
                            "key":        key_info["key"],
                            "type":       "file",
                            "bucket":     self.bucket,
                            "dest_dir":   self.dest_dir,
                            "tier":       self.tier,
                            "status":     "Pending",
                            "requested":  datetime.now().isoformat(),
                            "size":       key_info.get("size", 0),
                        })
                    else:
                        self.progress.emit(
                            f"  FAILED: {key_info['key']}", "error"
                        )
        self.progress.emit(
            f"Restore requested for {len(queued)} objects.", "success"
        )
        self.done.emit(queued)

    def _request_key(self, key: str) -> bool:
        try:
            self.s3._client.restore_object(
                Bucket=self.bucket,
                Key=key,
                RestoreRequest={
                    "Days": 7,
                    "GlacierJobParameters": {"Tier": self.tier},
                },
            )
            return True
        except self.s3._client.exceptions.ClientError as e:
            code = e.response["Error"]["Code"]
            if code == "RestoreAlreadyInProgress":
                return True   # already requested — that's fine
            return False
        except Exception:
            return False

    def _list_prefix(self, prefix: str) -> list:
        keys = []
        try:
            paginator = self.s3._client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                for obj in page.get("Contents", []):
                    if not (obj["Key"].endswith("/") and obj["Size"] == 0):
                        keys.append({"key": obj["Key"], "size": obj["Size"]})
        except Exception:
            pass
        return keys


class PollRestoreThread(QThread):
    """Checks restore status for pending items and downloads ready ones."""
    update   = pyqtSignal(str, str, str)  # key, new_status, message
    log      = pyqtSignal(str, str)
    finished = pyqtSignal()

    def __init__(self, s3: S3Manager, pending: list):
        super().__init__()
        self.s3      = s3
        self.pending = pending   # list of restore dicts with status == "Pending"

    def run(self):
        for item in self.pending:
            key    = item["key"]
            bucket = item["bucket"]
            try:
                head = self.s3._client.head_object(Bucket=bucket, Key=key)
                restore_hdr = head.get("Restore", "")

                if 'ongoing-request="false"' in restore_hdr:
                    # Ready — download it
                    self.update.emit(key, "Downloading", "")
                    dest = self._build_dest_path(item)
                    ok   = self._download(bucket, key, dest)
                    if ok:
                        self.update.emit(key, "Done",
                            f"Downloaded to {dest}")
                        self.log.emit(f"  DONE  {key}", "success")
                    else:
                        self.update.emit(key, "Error", "Download failed")
                        self.log.emit(f"  FAIL  {key}", "error")

                elif 'ongoing-request="true"' in restore_hdr:
                    self.log.emit(f"  Still restoring: {key}", "info")

                else:
                    # No restore header — may not be Glacier or request expired
                    self.log.emit(f"  No restore status: {key}", "warning")

            except Exception as e:
                self.log.emit(f"  Poll error {key}: {e}", "error")

        self.finished.emit()

    def _build_dest_path(self, item: dict) -> str:
        """Mirror the S3 key structure under dest_dir."""
        dest_dir = item["dest_dir"]
        key      = item["key"]
        dest     = os.path.join(dest_dir, key.replace("/", os.sep))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        return dest

    def _download(self, bucket: str, key: str, dest: str) -> bool:
        try:
            self.s3._client.download_file(bucket, key, dest)
            return True
        except Exception:
            return False


# ── Restore queue panel ───────────────────────────────────────────────────────

class RestoreQueuePanel(QWidget):
    """Shows pending/active/done restore items with status."""

    def __init__(self):
        super().__init__()
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        hdr = QHBoxLayout()
        title = QLabel("RESTORE QUEUE")
        title.setObjectName("dimLabel")
        hdr.addWidget(title)
        hdr.addStretch()
        self._clear_done_btn = QPushButton("Clear Done")
        self._clear_done_btn.setObjectName("secondaryBtn")
        self._clear_done_btn.setFixedHeight(26)
        self._clear_done_btn.clicked.connect(self._clear_done)
        hdr.addWidget(self._clear_done_btn)
        layout.addLayout(hdr)

        self._table = QTableWidget()
        self._table.setColumnCount(5)
        self._table.setHorizontalHeaderLabels(
            ["S3 KEY", "STATUS", "TIER", "REQUESTED", "DESTINATION"]
        )
        self._table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._table.setColumnWidth(1, 100)
        self._table.setColumnWidth(2, 80)
        self._table.setColumnWidth(3, 130)
        self._table.setColumnWidth(4, 200)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        layout.addWidget(self._table)

    def load(self, items: list):
        """Populate from a list of restore dicts."""
        self._table.setRowCount(len(items))
        for r, item in enumerate(items):
            self._set_row(r, item)

    def add_items(self, items: list):
        """Append new items to the table."""
        start = self._table.rowCount()
        self._table.setRowCount(start + len(items))
        for i, item in enumerate(items):
            self._set_row(start + i, item)

    def update_status(self, key: str, status: str, message: str):
        """Find row by key and update its status."""
        for r in range(self._table.rowCount()):
            item = self._table.item(r, 0)
            if item and item.text() == key:
                status_item = QTableWidgetItem(status)
                color = {
                    "Pending":     "#ffbb44",
                    "Downloading": "#4af0c4",
                    "Done":        "#39ff14",
                    "Error":       "#ff6666",
                }.get(status, "#c8d0e0")
                status_item.setForeground(QColor(color))
                self._table.setItem(r, 1, status_item)
                if message:
                    self._table.setItem(r, 4, QTableWidgetItem(message))
                break

    def _set_row(self, r: int, item: dict):
        key_item = QTableWidgetItem(item["key"])
        key_item.setData(Qt.ItemDataRole.UserRole, item["key"])
        status_item = QTableWidgetItem(item.get("status", "Pending"))
        color = {
            "Pending":     "#ffbb44",
            "Downloading": "#4af0c4",
            "Done":        "#39ff14",
            "Error":       "#ff6666",
        }.get(item.get("status", "Pending"), "#c8d0e0")
        status_item.setForeground(QColor(color))
        requested = item.get("requested", "")[:16].replace("T", " ")
        self._table.setItem(r, 0, key_item)
        self._table.setItem(r, 1, status_item)
        self._table.setItem(r, 2, QTableWidgetItem(item.get("tier", "")))
        self._table.setItem(r, 3, QTableWidgetItem(requested))
        self._table.setItem(r, 4, QTableWidgetItem(item.get("dest_dir", "")))

    def _clear_done(self):
        rows_to_keep = []
        for r in range(self._table.rowCount()):
            status = self._table.item(r, 1)
            if status and status.text() not in ("Done", "Error"):
                row_data = [
                    self._table.item(r, c).text() if self._table.item(r, c) else ""
                    for c in range(self._table.columnCount())
                ]
                rows_to_keep.append(row_data)
        self._table.setRowCount(len(rows_to_keep))
        for r, row_data in enumerate(rows_to_keep):
            for c, text in enumerate(row_data):
                self._table.setItem(r, c, QTableWidgetItem(text))

    def all_items(self) -> list:
        """Return all queue items as dicts for persistence."""
        items = []
        for r in range(self._table.rowCount()):
            items.append({
                "key":       self._table.item(r, 0).text() if self._table.item(r, 0) else "",
                "status":    self._table.item(r, 1).text() if self._table.item(r, 1) else "",
                "tier":      self._table.item(r, 2).text() if self._table.item(r, 2) else "",
                "requested": self._table.item(r, 3).text() if self._table.item(r, 3) else "",
                "dest_dir":  self._table.item(r, 4).text() if self._table.item(r, 4) else "",
            })
        return items

    def pending_items_full(self, all_queue: list) -> list:
        """Return full dicts for items with status Pending from the full queue list."""
        return [i for i in all_queue if i.get("status") == "Pending"]


# ── Main Browser Tab ──────────────────────────────────────────────────────────

class BrowserTab(QWidget):
    def __init__(self, s3: S3Manager, settings: Settings):
        super().__init__()
        self.s3              = s3
        self.settings        = settings
        self._list_workers   = []
        self._restore_workers = []
        self._current_prefix = ""
        self._restore_queue  = []   # full list of restore dicts
        self._build_ui()
        self._load_queue()
        self._start_poll_timer()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 24)
        layout.setSpacing(0)

        title = QLabel("S3 BROWSER")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        sub = QLabel("BROWSE BUCKETS AND OBJECTS  ·  SELECT FILES TO RESTORE FROM GLACIER")
        sub.setObjectName("pageSubtitle")
        layout.addWidget(sub)

        # ── Toolbar ──────────────────────────────────────────────
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        lbl = QLabel("Bucket:")
        lbl.setObjectName("dimLabel")
        toolbar.addWidget(lbl)

        self._bucket_combo = QComboBox()
        self._bucket_combo.setMinimumWidth(220)
        self._bucket_combo.setEditable(True)
        toolbar.addWidget(self._bucket_combo)

        self._refresh_btn = QPushButton("REFRESH")
        self._refresh_btn.setObjectName("primaryBtn")
        self._refresh_btn.setFixedHeight(34)
        self._refresh_btn.clicked.connect(self._load_current)
        toolbar.addWidget(self._refresh_btn)

        self._home_btn = QPushButton("⌂  ROOT")
        self._home_btn.setObjectName("secondaryBtn")
        self._home_btn.setFixedHeight(34)
        self._home_btn.clicked.connect(self._go_root)
        toolbar.addWidget(self._home_btn)

        self._up_btn = QPushButton("↑  UP")
        self._up_btn.setObjectName("secondaryBtn")
        self._up_btn.setFixedHeight(34)
        self._up_btn.setEnabled(False)
        self._up_btn.clicked.connect(self._go_up)
        toolbar.addWidget(self._up_btn)

        toolbar.addStretch()
        layout.addLayout(toolbar)
        layout.addSpacing(8)

        # ── Breadcrumb bar ────────────────────────────────────────
        breadcrumb_frame = QFrame()
        breadcrumb_frame.setObjectName("card")
        breadcrumb_layout = QHBoxLayout(breadcrumb_frame)
        breadcrumb_layout.setContentsMargins(10, 6, 10, 6)
        path_lbl = QLabel("PATH:")
        path_lbl.setObjectName("dimLabel")
        path_lbl.setFixedWidth(40)
        breadcrumb_layout.addWidget(path_lbl)
        self._breadcrumb_lbl = QLabel("s3://")
        self._breadcrumb_lbl.setFont(QFont("Courier New", 10))
        self._breadcrumb_lbl.setStyleSheet("color: #4af0c4;")
        breadcrumb_layout.addWidget(self._breadcrumb_lbl)
        breadcrumb_layout.addStretch()
        layout.addWidget(breadcrumb_frame)
        layout.addSpacing(8)

        # ── Main splitter: browser top, restore bottom ────────────
        splitter = QSplitter(Qt.Orientation.Vertical)

        # ── File/folder table ─────────────────────────────────────
        browser_frame = QWidget()
        browser_layout = QVBoxLayout(browser_frame)
        browser_layout.setContentsMargins(0, 0, 0, 0)
        browser_layout.setSpacing(4)

        self._table = QTableWidget()
        self._table.setColumnCount(5)
        self._table.setHorizontalHeaderLabels(
            ["NAME", "TYPE", "STORAGE CLASS", "SIZE", "LAST MODIFIED"]
        )
        self._table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self._table.setColumnWidth(1, 70)
        self._table.setColumnWidth(2, 120)
        self._table.setColumnWidth(3, 90)
        self._table.setColumnWidth(4, 150)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.doubleClicked.connect(self._on_double_click)
        browser_layout.addWidget(self._table)

        self._status_lbl = QLabel("Select a bucket and click Refresh to browse.")
        self._status_lbl.setObjectName("dimLabel")
        browser_layout.addWidget(self._status_lbl)
        splitter.addWidget(browser_frame)

        # ── Restore panel ─────────────────────────────────────────
        restore_frame = QFrame()
        restore_frame.setObjectName("card")
        restore_layout = QVBoxLayout(restore_frame)
        restore_layout.setContentsMargins(10, 8, 10, 8)
        restore_layout.setSpacing(6)

        # Config row
        cfg_row = QHBoxLayout()
        cfg_row.setSpacing(10)

        cfg_row.addWidget(QLabel("Destination:"))
        self._dest_edit = QLineEdit()
        self._dest_edit.setPlaceholderText("/local/path/to/restore/to")
        cfg_row.addWidget(self._dest_edit, 1)
        browse_btn = QPushButton("Browse")
        browse_btn.setObjectName("secondaryBtn")
        browse_btn.setMinimumWidth(90)
        browse_btn.clicked.connect(self._browse_dest)
        cfg_row.addWidget(browse_btn)

        cfg_row.addSpacing(16)
        cfg_row.addWidget(QLabel("Tier:"))
        self._tier_combo = QComboBox()
        self._tier_combo.addItems(["Standard", "Expedited", "Bulk"])
        self._tier_combo.setFixedWidth(110)
        cfg_row.addWidget(self._tier_combo)

        cfg_row.addSpacing(16)
        self._restore_btn = QPushButton("⬇  RESTORE SELECTED")
        self._restore_btn.setObjectName("primaryBtn")
        self._restore_btn.setFixedHeight(34)
        self._restore_btn.clicked.connect(self._request_restore)
        cfg_row.addWidget(self._restore_btn)

        restore_layout.addLayout(cfg_row)

        # Poll status row
        poll_row = QHBoxLayout()
        self._poll_lbl = QLabel("Next poll: —")
        self._poll_lbl.setObjectName("dimLabel")
        poll_row.addWidget(self._poll_lbl)
        poll_row.addStretch()
        self._poll_now_btn = QPushButton("Poll Now")
        self._poll_now_btn.setObjectName("secondaryBtn")
        self._poll_now_btn.setFixedHeight(26)
        self._poll_now_btn.clicked.connect(self._poll_now)
        poll_row.addWidget(self._poll_now_btn)
        restore_layout.addLayout(poll_row)

        # Restore log
        self._restore_log = QPlainTextEdit()
        self._restore_log.setObjectName("logOutput")
        self._restore_log.setReadOnly(True)
        self._restore_log.setFixedHeight(70)
        restore_layout.addWidget(self._restore_log)

        # Queue panel
        self._queue_panel = RestoreQueuePanel()
        restore_layout.addWidget(self._queue_panel)

        splitter.addWidget(restore_frame)
        splitter.setSizes([400, 280])
        layout.addWidget(splitter)

        self._apply_default_bucket()

    # ── Bucket / navigation ───────────────────────────────────────

    def _apply_default_bucket(self):
        default = self.settings.get("default_bucket", "").strip()
        if default:
            self._bucket_combo.blockSignals(True)
            self._bucket_combo.clear()
            self._bucket_combo.addItem(default)
            self._bucket_combo.setCurrentText(default)
            self._bucket_combo.blockSignals(False)

    def showEvent(self, event):
        super().showEvent(event)
        self._apply_default_bucket()
        bucket = self._bucket_combo.currentText().strip()
        if bucket and len(bucket) > 2 and self._table.rowCount() == 0:
            self._go_root()

    def _go_root(self):
        self._current_prefix = ""
        self._load_current()

    def _go_up(self):
        if not self._current_prefix:
            return
        trimmed = self._current_prefix.rstrip("/")
        parent  = trimmed.rsplit("/", 1)[0] if "/" in trimmed else ""
        self._current_prefix = parent + "/" if parent else ""
        self._load_current()

    def _load_current(self):
        bucket = self._bucket_combo.currentText().strip()
        if not bucket:
            self._status_lbl.setText("Enter a bucket name first.")
            return
        self._refresh_btn.setEnabled(False)
        self._status_lbl.setText(
            f"Loading s3://{bucket}/{self._current_prefix} ..."
        )
        self._table.setRowCount(0)
        self._update_breadcrumb(bucket)
        t = ListLevelThread(self.s3, bucket, self._current_prefix)
        self._list_workers = [t]
        t.result.connect(self._populate_table)
        t.start()

    def _update_breadcrumb(self, bucket: str):
        self._breadcrumb_lbl.setText(
            f"s3://{bucket}/{self._current_prefix}"
        )
        self._up_btn.setEnabled(bool(self._current_prefix))

    def _populate_table(self, folders: list, files: list):
        self._refresh_btn.setEnabled(True)
        rows = []
        for folder_prefix in sorted(folders):
            name = folder_prefix[len(self._current_prefix):].rstrip("/")
            rows.append(("folder", name, folder_prefix, "", "", ""))
        for f in sorted(files, key=lambda x: x["key"]):
            name     = f["key"][len(self._current_prefix):]
            last_mod = f["last_modified"].strftime("%Y-%m-%d %H:%M") \
                if hasattr(f["last_modified"], "strftime") else str(f["last_modified"])
            rows.append((
                "file", name, f["key"],
                f.get("storage_class", "STANDARD"),
                format_size(f["size"]), last_mod
            ))

        self._table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            kind = row[0]
            if kind == "folder":
                _, name, key, _, _, _ = row
                icon_name = QTableWidgetItem(f"▶  {name}/")
                icon_name.setForeground(QColor("#4af0c4"))
                icon_name.setData(Qt.ItemDataRole.UserRole, ("folder", key))
                type_item = QTableWidgetItem("FOLDER")
                type_item.setForeground(QColor("#7a8fa8"))
                self._table.setItem(r, 0, icon_name)
                self._table.setItem(r, 1, type_item)
                self._table.setItem(r, 2, QTableWidgetItem(""))
                self._table.setItem(r, 3, QTableWidgetItem(""))
                self._table.setItem(r, 4, QTableWidgetItem(""))
            else:
                _, name, key, storage_class, size, last_mod = row
                name_item = QTableWidgetItem(f"   {name}")
                name_item.setData(Qt.ItemDataRole.UserRole, ("file", key))
                type_item = QTableWidgetItem("FILE")
                type_item.setForeground(QColor("#7a8fa8"))
                sc_item = QTableWidgetItem(storage_class)
                # Highlight Glacier storage classes
                if "GLACIER" in storage_class:
                    sc_item.setForeground(QColor("#ffbb44"))
                self._table.setItem(r, 0, name_item)
                self._table.setItem(r, 1, type_item)
                self._table.setItem(r, 2, sc_item)
                self._table.setItem(r, 3, QTableWidgetItem(size))
                self._table.setItem(r, 4, QTableWidgetItem(last_mod))

        folder_count = sum(1 for row in rows if row[0] == "folder")
        file_count   = sum(1 for row in rows if row[0] == "file")
        self._status_lbl.setText(
            f"{folder_count} folder(s)  ·  {file_count} file(s)"
            "  —  double-click to open  ·  select items and click Restore Selected"
        )

    def _on_double_click(self, index):
        item = self._table.item(index.row(), 0)
        if not item:
            return
        data = item.data(Qt.ItemDataRole.UserRole)
        if data and data[0] == "folder":
            self._current_prefix = data[1]
            self._load_current()

    # ── Restore request ───────────────────────────────────────────

    def _browse_dest(self):
        path = QFileDialog.getExistingDirectory(self, "Select Destination Folder")
        if path:
            self._dest_edit.setText(path)

    def _request_restore(self):
        dest   = self._dest_edit.text().strip()
        bucket = self._bucket_combo.currentText().strip()
        if not dest:
            QMessageBox.warning(self, "No Destination",
                "Please select a destination folder.")
            return
        if not bucket:
            QMessageBox.warning(self, "No Bucket", "No bucket selected.")
            return

        selected = self._table.selectionModel().selectedRows()
        if not selected:
            QMessageBox.warning(self, "Nothing Selected",
                "Select at least one file or folder to restore.")
            return

        items = []
        for idx in selected:
            data = self._table.item(idx.row(), 0).data(Qt.ItemDataRole.UserRole)
            if data:
                kind, key = data
                size = 0
                if kind == "file":
                    size_txt = self._table.item(idx.row(), 3)
                items.append({"type": kind, "key": key, "size": size})

        tier = self._tier_combo.currentText()
        self._restore_log_msg(
            f"Requesting restore for {len(items)} item(s)  tier={tier}", "info"
        )
        self._restore_btn.setEnabled(False)

        t = RestoreRequestThread(self.s3, bucket, items, tier, dest)
        self._restore_workers = [t]
        t.progress.connect(self._restore_log_msg)
        t.done.connect(self._on_restore_requested)
        t.start()

    def _on_restore_requested(self, new_items: list):
        self._restore_btn.setEnabled(True)
        self._restore_queue.extend(new_items)
        self._queue_panel.add_items(new_items)
        self._save_queue()

    # ── Polling ───────────────────────────────────────────────────

    def _start_poll_timer(self):
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(POLL_INTERVAL_MS)
        self._poll_timer.timeout.connect(self._poll_now)
        self._poll_timer.start()
        self._update_poll_label()

    def _update_poll_label(self):
        mins = POLL_INTERVAL_MS // 60000
        self._poll_lbl.setText(f"Auto-polls every {mins} min  ·  next poll in ~{mins} min")

    def _poll_now(self):
        pending = [i for i in self._restore_queue if i.get("status") == "Pending"]
        if not pending:
            self._restore_log_msg("Poll: no pending restores.", "info")
            return
        self._restore_log_msg(
            f"Polling {len(pending)} pending restore(s)...", "info"
        )
        t = PollRestoreThread(self.s3, pending)
        self._restore_workers = [t]
        t.update.connect(self._on_poll_update)
        t.log.connect(self._restore_log_msg)
        t.finished.connect(self._on_poll_done)
        t.start()

    def _on_poll_update(self, key: str, status: str, message: str):
        # Update in-memory queue
        for item in self._restore_queue:
            if item["key"] == key:
                item["status"] = status
                if message:
                    item["dest_dir"] = message
                break
        self._queue_panel.update_status(key, status, message)

    def _on_poll_done(self):
        self._save_queue()
        self._restore_log_msg("Poll complete.", "success")

    # ── Queue persistence ─────────────────────────────────────────

    def _save_queue(self):
        try:
            os.makedirs(os.path.dirname(QUEUE_FILE), exist_ok=True)
            with open(QUEUE_FILE, "w") as f:
                json.dump(self._restore_queue, f, indent=2)
        except Exception:
            pass

    def _load_queue(self):
        try:
            if os.path.exists(QUEUE_FILE):
                with open(QUEUE_FILE) as f:
                    self._restore_queue = json.load(f)
                self._queue_panel.load(self._restore_queue)
                pending = sum(
                    1 for i in self._restore_queue if i.get("status") == "Pending"
                )
                if pending:
                    self._restore_log_msg(
                        f"Loaded {len(self._restore_queue)} restore(s) "
                        f"from previous session  ({pending} pending)", "info"
                    )
        except Exception:
            self._restore_queue = []

    # ── Log ───────────────────────────────────────────────────────

    def _restore_log_msg(self, msg: str, level: str = "info"):
        colors = {"success": "#4af0c4", "error": "#ff6666",
                  "warning": "#ffbb44", "info": "#c8d0e0"}
        color = colors.get(level, "#c8d0e0")
        self._restore_log.appendHtml(
            f'<span style="color:{color}; font-family: Courier New;">{msg}</span>'
        )