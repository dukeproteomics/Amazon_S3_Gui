"""
Dashboard Tab - Overview, stats, quick actions
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QFrame, QGridLayout, QScrollArea
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QFont

from core.s3_manager import S3Manager
from core.backup_job import JobStore
from core.settings import Settings


class ConnectThread(QThread):
    result = pyqtSignal(bool, str)

    def __init__(self, s3: S3Manager, test_bucket: str = ""):
        super().__init__()
        self.s3 = s3
        self.test_bucket = test_bucket

    def run(self):
        ok, msg = self.s3.connect(test_bucket=self.test_bucket)
        self.result.emit(ok, msg)


class StatCard(QFrame):
    def __init__(self, title: str, value: str = "—", accent: bool = False):
        super().__init__()
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        t = QLabel(title.upper())
        t.setObjectName("cardTitle")
        layout.addWidget(t)

        self._val = QLabel(value)
        self._val.setObjectName("cardValueGreen" if accent else "cardValue")
        layout.addWidget(self._val)

    def set_value(self, v: str):
        self._val.setText(v)


class DashboardTab(QWidget):
    def __init__(self, s3: S3Manager, job_store: JobStore,
                 settings: Settings, on_connect=None):
        super().__init__()
        self.s3 = s3
        self.job_store = job_store
        self.settings = settings
        self.on_connect = on_connect
        self._conn_thread = None
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 24)
        layout.setSpacing(0)

        # Header
        title = QLabel("DASHBOARD")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        sub = QLabel("SYSTEM OVERVIEW")
        sub.setObjectName("pageSubtitle")
        layout.addWidget(sub)

        # Stat cards row
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        self._card_jobs = StatCard("Backup Jobs", "0")
        self._card_buckets = StatCard("S3 Buckets", "—")
        self._card_status = StatCard("Connection", "OFFLINE", accent=False)
        self._card_region = StatCard("Region",
                                     self.settings.get("aws_region", "us-east-1"),
                                     accent=True)
        cards_row.addWidget(self._card_jobs)
        cards_row.addWidget(self._card_buckets)
        cards_row.addWidget(self._card_status)
        cards_row.addWidget(self._card_region)
        layout.addLayout(cards_row)
        layout.addSpacing(20)

        # Quick actions
        actions_label = QLabel("QUICK ACTIONS")
        actions_label.setObjectName("cardTitle")
        actions_label.setContentsMargins(0, 0, 0, 8)
        layout.addWidget(actions_label)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(10)

        self._btn_connect = QPushButton("⚡  CONNECT TO AWS")
        self._btn_connect.setObjectName("primaryBtn")
        self._btn_connect.setFixedHeight(40)
        self._btn_connect.clicked.connect(self._connect)
        actions_row.addWidget(self._btn_connect)

        self._btn_refresh = QPushButton("↻  REFRESH BUCKETS")
        self._btn_refresh.setObjectName("secondaryBtn")
        self._btn_refresh.setFixedHeight(40)
        self._btn_refresh.clicked.connect(self._refresh_buckets)
        actions_row.addWidget(self._btn_refresh)

        actions_row.addStretch()
        layout.addLayout(actions_row)
        layout.addSpacing(20)

        # Jobs summary
        jobs_label = QLabel("CONFIGURED JOBS")
        jobs_label.setObjectName("cardTitle")
        jobs_label.setContentsMargins(0, 0, 0, 8)
        layout.addWidget(jobs_label)

        self._jobs_frame = QFrame()
        self._jobs_frame.setObjectName("card")
        self._jobs_layout = QVBoxLayout(self._jobs_frame)
        layout.addWidget(self._jobs_frame)

        layout.addStretch()

        self._refresh_jobs()

    def _refresh_jobs(self):
        # Clear
        while self._jobs_layout.count():
            item = self._jobs_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        jobs = self.job_store.all()
        self._card_jobs.set_value(str(len(jobs)))

        if not jobs:
            lbl = QLabel("  No backup jobs configured yet. Go to Backup Jobs to add one.")
            lbl.setObjectName("dimLabel")
            lbl.setContentsMargins(12, 12, 12, 12)
            self._jobs_layout.addWidget(lbl)
            return

        for job in jobs:
            row = QHBoxLayout()
            name_lbl = QLabel(f"  ▣  {job.name}")
            name_lbl.setFixedWidth(220)
            path_lbl = QLabel(job.paths_summary)
            path_lbl.setObjectName("dimLabel")
            bucket_lbl = QLabel(f"→  s3://{job.bucket}/{job.prefix}")
            bucket_lbl.setObjectName("dimLabel")

            status_color = {
                "success": "#4af0c4",
                "failed": "#ff4444",
                "running": "#ffaa00",
                "never": "#3a4a5a",
            }.get(job.last_status, "#3a4a5a")

            status_lbl = QLabel(f"●  {job.last_status.upper()}")
            status_lbl.setStyleSheet(f"color: {status_color};")
            status_lbl.setFont(QFont("Courier New", 9))
            status_lbl.setFixedWidth(100)

            row.addWidget(name_lbl)
            row.addWidget(path_lbl)
            row.addStretch()
            row.addWidget(bucket_lbl)
            row.addSpacing(20)
            row.addWidget(status_lbl)

            container = QWidget()
            container.setLayout(row)
            container.setFixedHeight(38)
            self._jobs_layout.addWidget(container)

            sep = QFrame()
            sep.setFrameShape(QFrame.Shape.HLine)
            sep.setStyleSheet("color: #111520;")
            self._jobs_layout.addWidget(sep)

    def _connect(self):
        self._btn_connect.setEnabled(False)
        self._btn_connect.setText("⟳  CONNECTING...")
        # Refresh S3 credentials and default bucket from settings
        self.s3.aws_access_key  = self.settings.get("aws_access_key", "")
        self.s3.aws_secret_key  = self.settings.get("aws_secret_key", "")
        self.s3.region          = self.settings.get("aws_region", "us-east-1")
        self.s3._default_bucket = self.settings.get("default_bucket", "")

        self._conn_thread = ConnectThread(self.s3, self.s3._default_bucket)
        self._conn_thread.result.connect(self._on_connect_result)
        self._conn_thread.start()

    def _on_connect_result(self, ok: bool, msg: str):
        self._btn_connect.setEnabled(True)
        self._btn_connect.setText("⚡  CONNECT TO AWS")
        if ok:
            self._card_status.set_value("ONLINE")
            self._card_status._val.setStyleSheet("color: #4af0c4;")
            self._refresh_buckets()
        else:
            self._card_status.set_value("FAILED")
            self._card_status._val.setStyleSheet("color: #ff4444;")
        if self.on_connect:
            self.on_connect(ok, msg)

    def _refresh_buckets(self):
        buckets = self.s3.list_buckets()
        self._card_buckets.set_value(str(len(buckets)) if buckets else "—")
        self._refresh_jobs()