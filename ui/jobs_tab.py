"""
Jobs Tab - Create, manage, and run backup/sync jobs
"""

from datetime import datetime
from pathlib import Path

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QHeaderView, QSplitter,
    QPlainTextEdit, QProgressBar, QFrame, QDialog,
    QLineEdit, QComboBox, QGridLayout, QFileDialog,
    QMessageBox, QListWidget, QListWidgetItem, QAbstractItemView,
    QGroupBox
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont, QColor

from core.s3_manager import S3Manager
from core.backup_job import BackupJob, JobStore, SYNC_TIMESTAMP, SYNC_MD5, SYNC_ALWAYS
from core.settings import Settings


class BackupThread(QThread):
    log      = pyqtSignal(str, str)
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(dict)

    def __init__(self, s3: S3Manager, job: BackupJob, max_key_length: int):
        super().__init__()
        self.s3 = s3
        self.job = job
        self.max_key_length = max_key_length

    def run(self):
        stats = self.s3.backup_folders(
            self.job.local_paths,
            self.job.bucket,
            self.job.prefix,
            sync_mode=self.job.sync_mode,
            exclusions=self.job.exclusions,
            max_key_length=self.max_key_length,
            raw_folder_fast_check=self.job.raw_folder_fast_check,
            progress_cb=lambda c, t: self.progress.emit(c, t),
            log_cb=lambda msg, level: self.log.emit(msg, level),
        )
        self.finished.emit(stats)


class AddJobDialog(QDialog):
    """Dialog to add or edit a backup job with multi-select folder picker."""

    def __init__(self, s3: S3Manager, settings: Settings, parent=None, job: BackupJob = None):
        super().__init__(parent)
        self.s3 = s3
        self.settings = settings
        self.existing_job = job
        self.setWindowTitle("Add Backup Job" if not job else "Edit Backup Job")
        self.setMinimumWidth(640)
        self.setMinimumHeight(580)
        self.setStyleSheet(parent.styleSheet() if parent else "")
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnMinimumWidth(0, 120)

        def lbl(text):
            l = QLabel(text)
            l.setObjectName("dimLabel")
            return l

        # Job name
        self.name_edit = QLineEdit(self.existing_job.name if self.existing_job else "")
        self.name_edit.setPlaceholderText("e.g. batch-jan-2024")
        grid.addWidget(lbl("Job Name"), 0, 0)
        grid.addWidget(self.name_edit, 0, 1)

        # Base directory
        base_dir = self.settings.get("base_directory", "")
        base_row = QHBoxLayout()
        self.base_dir_edit = QLineEdit(base_dir)
        self.base_dir_edit.setPlaceholderText("/path/to/RawData")
        self.base_dir_edit.textChanged.connect(self._populate_folder_list)
        base_browse = QPushButton("Browse")
        base_browse.setObjectName("secondaryBtn")
        base_browse.setFixedWidth(80)
        base_browse.clicked.connect(self._browse_base)
        base_row.addWidget(self.base_dir_edit)
        base_row.addWidget(base_browse)
        base_widget = QWidget()
        base_widget.setLayout(base_row)
        grid.addWidget(lbl("Base Directory"), 1, 0)
        grid.addWidget(base_widget, 1, 1)
        layout.addLayout(grid)

        # Folder picker
        folder_group = QGroupBox("SELECT PROJECT FOLDERS  (ctrl+click or shift+click for multiple)")
        folder_layout = QVBoxLayout(folder_group)
        folder_layout.setSpacing(6)

        self.folder_list = QListWidget()
        self.folder_list.setFixedHeight(180)
        self.folder_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.folder_list.itemSelectionChanged.connect(self._on_selection_changed)
        folder_layout.addWidget(self.folder_list)

        self.selected_count_lbl = QLabel("No folders selected.")
        self.selected_count_lbl.setObjectName("dimLabel")
        folder_layout.addWidget(self.selected_count_lbl)
        layout.addWidget(folder_group)

        # S3 destination
        dest_grid = QGridLayout()
        dest_grid.setSpacing(10)
        dest_grid.setColumnMinimumWidth(0, 120)

        self.bucket_combo = QComboBox()
        buckets = self.s3.list_buckets()
        default_bucket = self.settings.get("default_bucket", "")
        if buckets:
            self.bucket_combo.addItems(buckets)
        elif default_bucket:
            self.bucket_combo.addItem(default_bucket)
        else:
            self.bucket_combo.addItem("(connect to load buckets)")
        if self.existing_job:
            idx = self.bucket_combo.findText(self.existing_job.bucket)
            if idx >= 0:
                self.bucket_combo.setCurrentIndex(idx)
        elif default_bucket:
            idx = self.bucket_combo.findText(default_bucket)
            if idx >= 0:
                self.bucket_combo.setCurrentIndex(idx)

        self.sync_mode_combo = QComboBox()
        self.sync_mode_combo.addItem("Timestamp  —  skip if S3 is newer (fast, ideal for raw data)", SYNC_TIMESTAMP)
        self.sync_mode_combo.addItem("MD5 Hash   —  skip if content unchanged (thorough)", SYNC_MD5)
        self.sync_mode_combo.addItem("Always     —  upload everything every run", SYNC_ALWAYS)
        current_mode = self.existing_job.sync_mode if self.existing_job else SYNC_TIMESTAMP
        for i in range(self.sync_mode_combo.count()):
            if self.sync_mode_combo.itemData(i) == current_mode:
                self.sync_mode_combo.setCurrentIndex(i)
                break

        from PyQt6.QtWidgets import QCheckBox
        self.raw_fast_check_cb = QCheckBox(
            "Fast-check .raw folders  (compare file counts, skip if match)"
        )
        self.raw_fast_check_cb.setChecked(
            self.existing_job.raw_folder_fast_check if self.existing_job else False
        )

        dest_grid.addWidget(lbl("S3 Bucket"), 0, 0)
        dest_grid.addWidget(self.bucket_combo, 0, 1)
        dest_grid.addWidget(lbl("Sync Mode"), 1, 0)
        dest_grid.addWidget(self.sync_mode_combo, 1, 1)
        dest_grid.addWidget(self.raw_fast_check_cb, 2, 1)
        layout.addLayout(dest_grid)

        # Exclusions
        excl_group = QGroupBox("FILE EXCLUSIONS")
        excl_layout = QVBoxLayout(excl_group)
        excl_layout.setSpacing(6)

        excl_hint = QLabel("Files matching these patterns will be silently skipped (e.g. *.png, *.tmp)")
        excl_hint.setObjectName("dimLabel")
        excl_hint.setWordWrap(True)
        excl_layout.addWidget(excl_hint)

        self.excl_list = QListWidget()
        self.excl_list.setFixedHeight(80)
        default_excl = self.existing_job.exclusions if self.existing_job else ["*.png"]
        for pattern in default_excl:
            self.excl_list.addItem(pattern)
        excl_layout.addWidget(self.excl_list)

        excl_add_row = QHBoxLayout()
        self.excl_input = QLineEdit()
        self.excl_input.setPlaceholderText("*.ext or filename")
        self.excl_input.returnPressed.connect(self._add_exclusion)
        excl_add_btn = QPushButton("Add")
        excl_add_btn.setObjectName("secondaryBtn")
        excl_add_btn.setFixedWidth(60)
        excl_add_btn.clicked.connect(self._add_exclusion)
        excl_remove_btn = QPushButton("Remove")
        excl_remove_btn.setObjectName("dangerBtn")
        excl_remove_btn.setFixedWidth(80)
        excl_remove_btn.clicked.connect(self._remove_exclusion)
        excl_add_row.addWidget(self.excl_input)
        excl_add_row.addWidget(excl_add_btn)
        excl_add_row.addWidget(excl_remove_btn)
        excl_layout.addLayout(excl_add_row)
        layout.addWidget(excl_group)

        # Dialog buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("secondaryBtn")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Job")
        save_btn.setObjectName("primaryBtn")
        save_btn.clicked.connect(self._validate_and_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(save_btn)
        layout.addLayout(btn_row)

        # Populate and restore
        if base_dir:
            self._populate_folder_list(base_dir)
        if self.existing_job:
            self._restore_selections()

    def _browse_base(self):
        path = QFileDialog.getExistingDirectory(self, "Select Base Directory")
        if path:
            self.base_dir_edit.setText(path)

    def _populate_folder_list(self, base_dir: str):
        self.folder_list.clear()
        base = Path(base_dir)
        if not base.exists() or not base.is_dir():
            return
        try:
            folders = sorted([d for d in base.iterdir() if d.is_dir()],
                             key=lambda d: d.name.lower())
            for folder in folders:
                item = QListWidgetItem(f"  {folder.name}")
                item.setData(Qt.ItemDataRole.UserRole, str(folder))
                self.folder_list.addItem(item)
        except PermissionError:
            pass

    def _on_selection_changed(self):
        count = len(self.folder_list.selectedItems())
        if count == 0:
            self.selected_count_lbl.setText("No folders selected.")
        elif count == 1:
            path = self.folder_list.selectedItems()[0].data(Qt.ItemDataRole.UserRole)
            self.selected_count_lbl.setText(f"1 folder selected: {Path(path).name}")
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(path).name)
        else:
            names = [Path(i.data(Qt.ItemDataRole.UserRole)).name
                     for i in self.folder_list.selectedItems()]
            self.selected_count_lbl.setText(
                f"{count} folders selected: {', '.join(names[:4])}{'...' if count > 4 else ''}"
            )

    def _restore_selections(self):
        """Re-select folders from existing job when editing."""
        existing_paths = set(self.existing_job.local_paths)
        for i in range(self.folder_list.count()):
            item = self.folder_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) in existing_paths:
                item.setSelected(True)

    def _add_exclusion(self):
        pattern = self.excl_input.text().strip()
        if pattern:
            existing = [self.excl_list.item(i).text()
                        for i in range(self.excl_list.count())]
            if pattern not in existing:
                self.excl_list.addItem(pattern)
            self.excl_input.clear()

    def _remove_exclusion(self):
        for item in self.excl_list.selectedItems():
            self.excl_list.takeItem(self.excl_list.row(item))

    def _get_selected_paths(self) -> list[str]:
        return [item.data(Qt.ItemDataRole.UserRole)
                for item in self.folder_list.selectedItems()]

    def _validate_and_accept(self):
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Missing Name", "Please enter a job name.")
            return
        if not self._get_selected_paths():
            QMessageBox.warning(self, "No Folders Selected",
                                "Please select at least one project folder.")
            return
        self.accept()

    def get_job(self) -> BackupJob:
        exclusions = [self.excl_list.item(i).text()
                      for i in range(self.excl_list.count())]
        return BackupJob(
            name=self.name_edit.text().strip(),
            local_paths=self._get_selected_paths(),
            bucket=self.bucket_combo.currentText(),
            prefix="",
            sync_mode=self.sync_mode_combo.currentData(),
            exclusions=exclusions,
            raw_folder_fast_check=self.raw_fast_check_cb.isChecked(),
            last_status=self.existing_job.last_status if self.existing_job else "never",
            last_run=self.existing_job.last_run if self.existing_job else None,
        )


class JobsTab(QWidget):
    def __init__(self, s3: S3Manager, job_store: JobStore, settings: Settings):
        super().__init__()
        self.s3 = s3
        self.job_store = job_store
        self.settings = settings
        self._backup_thread = None
        self._current_job = None
        self._job_queue = []          # list of BackupJob waiting to run
        self._queue_stats = []        # accumulated stats per completed job
        self._build_ui()
        self._refresh_table()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 24)
        layout.setSpacing(0)

        title = QLabel("BACKUP JOBS")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        sub = QLabel("MANAGE AND SYNC PROJECT FOLDERS TO S3")
        sub.setObjectName("pageSubtitle")
        layout.addWidget(sub)

        # Toolbar
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        add_btn = QPushButton("＋  NEW JOB")
        add_btn.setObjectName("primaryBtn")
        add_btn.setFixedHeight(36)
        add_btn.clicked.connect(self._add_job)
        toolbar.addWidget(add_btn)

        self._run_btn = QPushButton("▶  RUN SELECTED")
        self._run_btn.setObjectName("secondaryBtn")
        self._run_btn.setFixedHeight(36)
        self._run_btn.clicked.connect(self._run_selected)
        toolbar.addWidget(self._run_btn)

        self._cancel_btn = QPushButton("■  CANCEL")
        self._cancel_btn.setObjectName("dangerBtn")
        self._cancel_btn.setFixedHeight(36)
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self._cancel_backup)
        toolbar.addWidget(self._cancel_btn)

        toolbar.addStretch()

        self._edit_btn = QPushButton("Edit")
        self._edit_btn.setObjectName("secondaryBtn")
        self._edit_btn.setFixedHeight(36)
        self._edit_btn.clicked.connect(self._edit_job)
        toolbar.addWidget(self._edit_btn)

        self._del_btn = QPushButton("Delete")
        self._del_btn.setObjectName("dangerBtn")
        self._del_btn.setFixedHeight(36)
        self._del_btn.clicked.connect(self._delete_job)
        toolbar.addWidget(self._del_btn)

        layout.addLayout(toolbar)
        layout.addSpacing(12)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # Jobs table
        self._table = QTableWidget()
        self._table.setColumnCount(5)
        self._table.setHorizontalHeaderLabels(
            ["NAME", "FOLDERS", "BUCKET", "SYNC MODE", "STATUS"])
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.setColumnWidth(0, 160)
        self._table.setColumnWidth(2, 200)
        self._table.setColumnWidth(3, 110)
        self._table.setColumnWidth(4, 90)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        splitter.addWidget(self._table)

        # Log area
        log_frame = QFrame()
        log_frame.setObjectName("card")
        log_layout = QVBoxLayout(log_frame)
        log_layout.setContentsMargins(8, 8, 8, 8)
        log_layout.setSpacing(6)

        log_header = QHBoxLayout()
        log_lbl = QLabel("OUTPUT LOG")
        log_lbl.setObjectName("dimLabel")
        self._clear_log_btn = QPushButton("Clear")
        self._clear_log_btn.setObjectName("secondaryBtn")
        self._clear_log_btn.setFixedSize(60, 24)
        self._clear_log_btn.setFont(QFont("Courier New", 9))
        self._clear_log_btn.clicked.connect(lambda: self._log.clear())
        log_header.addWidget(log_lbl)
        log_header.addStretch()
        log_header.addWidget(self._clear_log_btn)
        log_layout.addLayout(log_header)

        self._progress = QProgressBar()
        self._progress.setVisible(False)
        log_layout.addWidget(self._progress)

        self._queue_lbl = QLabel("")
        self._queue_lbl.setObjectName("dimLabel")
        self._queue_lbl.setVisible(False)
        log_layout.addWidget(self._queue_lbl)

        self._log = QPlainTextEdit()
        self._log.setObjectName("logOutput")
        self._log.setReadOnly(True)
        log_layout.addWidget(self._log)

        splitter.addWidget(log_frame)
        splitter.setSizes([380, 280])
        layout.addWidget(splitter)

    def _refresh_table(self):
        jobs = self.job_store.all()
        self._table.setRowCount(len(jobs))
        mode_labels = {SYNC_TIMESTAMP: "Timestamp", SYNC_MD5: "MD5", SYNC_ALWAYS: "Always"}
        for r, job in enumerate(jobs):
            items = [
                job.name,
                job.paths_summary,
                f"s3://{job.bucket}/",
                mode_labels.get(job.sync_mode, job.sync_mode),
                job.last_status.upper(),
            ]
            for c, text in enumerate(items):
                item = QTableWidgetItem(text)
                if c == 4:
                    color = {
                        "SUCCESS": "#4af0c4",
                        "FAILED":  "#ff6666",
                        "RUNNING": "#ffbb44",
                        "NEVER":   "#7a8fa8",
                    }.get(text, "#c8d0e0")
                    item.setForeground(QColor(color))
                self._table.setItem(r, c, item)

    def _selected_job(self):
        """Returns the single most-recently-clicked job (for edit/delete)."""
        row = self._table.currentRow()
        if row < 0:
            return None
        jobs = self.job_store.all()
        return jobs[row] if row < len(jobs) else None

    def _add_job(self):
        dlg = AddJobDialog(self.s3, self.settings, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            job = dlg.get_job()
            if job.name:
                self.job_store.add(job)
                self._refresh_table()

    def _edit_job(self):
        job = self._selected_job()
        if not job:
            return
        dlg = AddJobDialog(self.s3, self.settings, self, job)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            updated = dlg.get_job()
            # If name changed, remove old entry and add new one
            if updated.name != job.name:
                self.job_store.remove(job.name)
                self.job_store.add(updated)
            else:
                self.job_store.update(updated)
            self._refresh_table()

    def _delete_job(self):
        job = self._selected_job()
        if not job:
            return
        reply = QMessageBox.question(self, "Delete Job",
                                     f"Delete job '{job.name}'?",
                                     QMessageBox.StandardButton.Yes |
                                     QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            self.job_store.remove(job.name)
            self._refresh_table()

    def _selected_jobs(self) -> list:
        """Return all currently selected jobs in table order."""
        all_jobs = self.job_store.all()
        rows = sorted(set(idx.row() for idx in self._table.selectedIndexes()))
        return [all_jobs[r] for r in rows if r < len(all_jobs)]

    def _run_selected(self):
        if self._backup_thread and self._backup_thread.isRunning():
            self._append_log("A sync is already running — cancel it first.", "warning")
            return

        jobs = self._selected_jobs()
        if not jobs:
            self._append_log("No jobs selected.", "warning")
            return

        self._job_queue = list(jobs)
        self._queue_stats = []
        self._log.clear()
        self._append_log(
            f"Queue: {len(jobs)} job(s) selected — running in sequence.", "success"
        )
        self._append_log("  " + "  →  ".join(j.name for j in jobs), "info")
        self._append_log("═" * 60, "dim")

        self._run_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress.setVisible(True)
        self._queue_lbl.setVisible(True)

        self._run_next_in_queue()

    def _run_next_in_queue(self):
        """Start the next job in the queue, or finish if empty."""
        if not self._job_queue:
            self._on_queue_complete()
            return

        job = self._job_queue.pop(0)
        remaining = len(self._job_queue)
        self._current_job = job
        max_key_length = self.settings.get("max_key_length", 255)

        mode_labels = {
            SYNC_TIMESTAMP: "Timestamp (skip if S3 newer)",
            SYNC_MD5:       "MD5 hash comparison",
            SYNC_ALWAYS:    "Always upload"
        }

        self._queue_lbl.setText(
            f"Running: {job.name}" +
            (f"  ·  {remaining} job(s) remaining in queue" if remaining else "")
        )
        self._progress.setValue(0)
        self._progress.setFormat("0%")

        self._append_log("", "info")
        self._append_log(f"▶  JOB: {job.name}", "success")
        self._append_log(f"  Folders    : {job.folder_count}", "info")
        for p in job.local_paths:
            self._append_log(f"    {p}", "info")
        self._append_log(f"  Dest       : s3://{job.bucket}/", "info")
        self._append_log(f"  Sync Mode  : {mode_labels.get(job.sync_mode, job.sync_mode)}", "info")
        self._append_log(f"  Exclusions : {', '.join(job.exclusions) or 'none'}", "info")
        self._append_log("─" * 60, "dim")

        job.last_status = "running"
        job.last_run = datetime.now().strftime("%Y-%m-%d %H:%M")
        self.job_store.update(job)
        self._refresh_table()

        self._backup_thread = BackupThread(self.s3, job, max_key_length)
        self._backup_thread.log.connect(self._append_log)
        self._backup_thread.progress.connect(self._update_progress)
        self._backup_thread.finished.connect(self._on_backup_done)
        self._backup_thread.start()

    def _cancel_backup(self):
        self._job_queue.clear()   # clear remaining queue
        self.s3.cancel()
        self._cancel_btn.setEnabled(False)
        self._queue_lbl.setText("Cancelled — queue cleared.")

    def _update_progress(self, current: int, total: int):
        if total > 0:
            self._progress.setMaximum(total)
            self._progress.setValue(current)
            self._progress.setFormat(f"{current} / {total}  ({int(current/total*100)}%)")

    def _on_backup_done(self, stats: dict):
        # Log this job's summary
        self._append_log("─" * 60, "dim")
        self._append_log(f"  Uploaded : {stats['uploaded']}", "success")
        self._append_log(f"  Skipped  : {stats['skipped']}", "info")
        self._append_log(f"  Excluded : {stats.get('excluded', 0)}", "info")
        self._append_log(f"  Failed   : {stats['failed']}",
                         "error" if stats["failed"] else "info")
        self._append_log(f"  Total    : {stats['total']}", "info")

        if self._current_job:
            status = "success" if stats["failed"] == 0 else "failed"
            self._current_job.last_status = status
            self._current_job.last_stats = stats
            self.job_store.update(self._current_job)
            self._queue_stats.append((self._current_job.name, stats, status))
            self._refresh_table()

        # Run next job or finish
        self._run_next_in_queue()

    def _on_queue_complete(self):
        """Called when all queued jobs have finished."""
        self._run_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)
        self._progress.setVisible(False)

        total_jobs    = len(self._queue_stats)
        total_up      = sum(s["uploaded"] for _, s, _ in self._queue_stats)
        total_skip    = sum(s["skipped"]  for _, s, _ in self._queue_stats)
        total_excl    = sum(s.get("excluded", 0) for _, s, _ in self._queue_stats)
        total_fail    = sum(s["failed"]   for _, s, _ in self._queue_stats)
        failed_jobs   = [n for n, _, st in self._queue_stats if st == "failed"]

        if total_jobs > 1:
            self._append_log("", "info")
            self._append_log("═" * 60, "dim")
            self._append_log(f"QUEUE COMPLETE  —  {total_jobs} job(s)", "success")
            self._append_log(f"  Total Uploaded : {total_up}",  "success")
            self._append_log(f"  Total Skipped  : {total_skip}", "info")
            self._append_log(f"  Total Excluded : {total_excl}", "info")
            self._append_log(f"  Total Failed   : {total_fail}",
                             "error" if total_fail else "info")
            if failed_jobs:
                self._append_log(f"  Failed jobs    : {', '.join(failed_jobs)}", "error")

        self._queue_lbl.setText(
            f"Queue complete — {total_jobs} job(s) finished." +
            (f"  {len(failed_jobs)} failed." if failed_jobs else "")
        )

    def _append_log(self, msg: str, level: str = "info"):
        colors = {
            "success": "#4af0c4",
            "error":   "#ff6666",
            "warning": "#ffbb44",
            "skip":    "#3a5a4a",
            "dim":     "#3a4a5a",
            "info":    "#c8d0e0",
        }
        color = colors.get(level, "#c8d0e0")
        self._log.appendHtml(
            f'<span style="color:{color}; font-family: Courier New;">{msg}</span>'
        )