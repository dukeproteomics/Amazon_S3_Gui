"""
Settings Tab - AWS credentials and app configuration
"""

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QLineEdit, QComboBox, QGroupBox, QGridLayout, QFrame,
    QSpinBox, QFileDialog
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal

from core.settings import Settings
from core.s3_manager import S3Manager


class ConnectThread(QThread):
    result = pyqtSignal(bool, str)

    def __init__(self, s3, test_bucket: str = ""):
        super().__init__()
        self.s3 = s3
        self.test_bucket = test_bucket

    def run(self):
        ok, msg = self.s3.connect(test_bucket=self.test_bucket)
        self.result.emit(ok, msg)


class SettingsTab(QWidget):
    def __init__(self, settings: Settings, s3: S3Manager, on_connect=None):
        super().__init__()
        self.settings = settings
        self.s3 = s3
        self.on_connect = on_connect
        self._conn_thread = None
        self._build_ui()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 0, 24, 24)
        layout.setSpacing(0)

        title = QLabel("SETTINGS")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        sub = QLabel("AWS CREDENTIALS & PREFERENCES")
        sub.setObjectName("pageSubtitle")
        layout.addWidget(sub)

        creds_group = QGroupBox("AWS CREDENTIALS")
        creds_layout = QGridLayout(creds_group)
        creds_layout.setSpacing(10)
        creds_layout.setColumnMinimumWidth(0, 150)

        def lbl(text):
            l = QLabel(text)
            l.setObjectName("dimLabel")
            return l

        creds_layout.addWidget(lbl("Access Key ID"), 0, 0)
        self._key_edit = QLineEdit(self.settings.get("aws_access_key", ""))
        self._key_edit.setPlaceholderText("AKIA...  (leave blank for AWS CLI / IAM role)")
        creds_layout.addWidget(self._key_edit, 0, 1)

        creds_layout.addWidget(lbl("Secret Access Key"), 1, 0)
        self._secret_edit = QLineEdit(self.settings.get("aws_secret_key", ""))
        self._secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._secret_edit.setPlaceholderText("leave blank for AWS CLI / IAM role")
        creds_layout.addWidget(self._secret_edit, 1, 1)

        creds_layout.addWidget(lbl("Region"), 2, 0)
        self._region_combo = QComboBox()
        regions = [
            "us-east-1", "us-east-2", "us-west-1", "us-west-2",
            "eu-west-1", "eu-west-2", "eu-central-1",
            "ap-southeast-1", "ap-southeast-2", "ap-northeast-1",
            "ca-central-1", "sa-east-1"
        ]
        self._region_combo.addItems(regions)
        current_region = self.settings.get("aws_region", "us-east-1")
        idx = self._region_combo.findText(current_region)
        if idx >= 0:
            self._region_combo.setCurrentIndex(idx)
        creds_layout.addWidget(self._region_combo, 2, 1)

        creds_layout.addWidget(lbl("Default Bucket"), 3, 0)
        self._bucket_edit = QLineEdit(self.settings.get("default_bucket", ""))
        self._bucket_edit.setPlaceholderText("my-bucket-name  (required if you lack ListAllMyBuckets)")
        creds_layout.addWidget(self._bucket_edit, 3, 1)

        layout.addWidget(creds_group)

        # Backup preferences group
        prefs_group = QGroupBox("BACKUP PREFERENCES")
        prefs_layout = QGridLayout(prefs_group)
        prefs_layout.setSpacing(10)
        prefs_layout.setColumnMinimumWidth(0, 150)

        prefs_layout.addWidget(lbl("Base Directory"), 0, 0)
        base_row = QHBoxLayout()
        self._base_dir_edit = QLineEdit(self.settings.get("base_directory", ""))
        self._base_dir_edit.setPlaceholderText("/path/to/RawData")
        base_browse_btn = QPushButton("Browse")
        base_browse_btn.setObjectName("secondaryBtn")
        base_browse_btn.setFixedWidth(80)
        base_browse_btn.clicked.connect(self._browse_base_dir)
        base_row.addWidget(self._base_dir_edit)
        base_row.addWidget(base_browse_btn)
        base_widget = QWidget()
        base_widget.setLayout(base_row)
        prefs_layout.addWidget(base_widget, 0, 1)

        prefs_layout.addWidget(lbl("Max S3 Key Length"), 1, 0)
        self._max_key_spin = QSpinBox()
        self._max_key_spin.setRange(32, 1024)
        self._max_key_spin.setValue(self.settings.get("max_key_length", 255))
        self._max_key_spin.setToolTip("Files whose S3 key exceeds this length will be silently skipped")
        prefs_layout.addWidget(self._max_key_spin, 1, 1)

        layout.addWidget(prefs_group)
        layout.addSpacing(10)

        note = QLabel(
            "If your IAM policy restricts s3:ListAllMyBuckets, enter your bucket name above.\n"
            "The connection test will verify direct access to that bucket instead."
        )
        note.setObjectName("dimLabel")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addSpacing(20)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self._save_btn = QPushButton("SAVE SETTINGS")
        self._save_btn.setObjectName("primaryBtn")
        self._save_btn.setFixedHeight(38)
        self._save_btn.clicked.connect(self._save)
        btn_row.addWidget(self._save_btn)

        self._test_btn = QPushButton("TEST CONNECTION")
        self._test_btn.setObjectName("secondaryBtn")
        self._test_btn.setFixedHeight(38)
        self._test_btn.clicked.connect(self._test_connection)
        btn_row.addWidget(self._test_btn)

        btn_row.addStretch()
        layout.addLayout(btn_row)
        layout.addSpacing(12)

        self._status_lbl = QLabel("")
        self._status_lbl.setWordWrap(True)
        layout.addWidget(self._status_lbl)

        layout.addStretch()

    def _browse_base_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Select Base Directory")
        if path:
            self._base_dir_edit.setText(path)

    def _save(self):
        self.settings.update({
            "aws_access_key":  self._key_edit.text().strip(),
            "aws_secret_key":  self._secret_edit.text().strip(),
            "aws_region":      self._region_combo.currentText(),
            "default_bucket":  self._bucket_edit.text().strip(),
            "base_directory":  self._base_dir_edit.text().strip(),
            "max_key_length":  self._max_key_spin.value(),
        })
        self.s3.aws_access_key  = self._key_edit.text().strip()
        self.s3.aws_secret_key  = self._secret_edit.text().strip()
        self.s3.region          = self._region_combo.currentText()
        self.s3._default_bucket = self._bucket_edit.text().strip()
        self._status_lbl.setText("Settings saved.")
        self._status_lbl.setStyleSheet("color: #4af0c4;")

    def _test_connection(self):
        self._save()
        self._test_btn.setEnabled(False)
        self._test_btn.setText("TESTING...")
        self._status_lbl.setText("Connecting...")
        self._status_lbl.setStyleSheet("color: #ffbb44;")

        test_bucket = self._bucket_edit.text().strip()
        self._conn_thread = ConnectThread(self.s3, test_bucket=test_bucket)
        self._conn_thread.result.connect(self._on_result)
        self._conn_thread.start()

    def _on_result(self, ok: bool, msg: str):
        self._test_btn.setEnabled(True)
        self._test_btn.setText("TEST CONNECTION")
        if ok:
            self._status_lbl.setText(f"SUCCESS:  {msg}")
            self._status_lbl.setStyleSheet("color: #4af0c4;")
        else:
            self._status_lbl.setText(f"FAILED:  {msg}")
            self._status_lbl.setStyleSheet("color: #ff6666;")
        if self.on_connect:
            self.on_connect(ok, msg)