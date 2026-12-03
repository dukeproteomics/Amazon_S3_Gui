"""
Main Window - Application shell with sidebar navigation
"""

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QVBoxLayout,
    QPushButton, QLabel, QStackedWidget, QFrame, QSizePolicy
)
from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QIcon, QFont, QColor

from core.settings import Settings
from core.backup_job import JobStore
from core.s3_manager import S3Manager
from ui.dashboard_tab import DashboardTab
from ui.jobs_tab import JobsTab
from ui.browser_tab import BrowserTab
from ui.settings_tab import SettingsTab
from ui.cleanup_tab import CleanupTab
from ui.styles import DARK_STYLESHEET


class NavButton(QPushButton):
    def __init__(self, icon_text: str, label: str, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedHeight(52)
        self.setText(f"  {icon_text}  {label}")
        self.setFont(QFont("Courier New", 10))
        self.setCursor(Qt.CursorShape.PointingHandCursor)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = Settings()
        self.job_store = JobStore()
        self.s3 = S3Manager(
            aws_access_key=self.settings.get("aws_access_key"),
            aws_secret_key=self.settings.get("aws_secret_key"),
            region=self.settings.get("aws_region", "us-east-1"),
        )

        self.setWindowTitle("S3 Backup Manager")
        self.setMinimumSize(1100, 720)
        self.resize(1280, 800)
        self.setStyleSheet(DARK_STYLESHEET)

        self._build_ui()
        self._nav_buttons[0].setChecked(True)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # ── Sidebar ──────────────────────────────────────────────
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(210)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)

        # Logo area
        logo_frame = QFrame()
        logo_frame.setObjectName("logoFrame")
        logo_frame.setFixedHeight(70)
        logo_layout = QVBoxLayout(logo_frame)
        logo_label = QLabel("◈ S3 BACKUP")
        logo_label.setObjectName("logoLabel")
        logo_label.setFont(QFont("Courier New", 13, QFont.Weight.Bold))
        logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_layout.addWidget(logo_label)
        sidebar_layout.addWidget(logo_frame)

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setObjectName("separator")
        sidebar_layout.addWidget(sep)

        # Nav buttons
        nav_items = [
            ("▣", "Dashboard"),
            ("⚡", "Backup Jobs"),
            ("⬡", "S3 Browser"),
            ("⌫", "Cleanup"),
            ("⚙", "Settings"),
        ]
        self._nav_buttons = []
        self._page_stack = QStackedWidget()

        for i, (icon, label) in enumerate(nav_items):
            btn = NavButton(icon, label)
            btn.setObjectName("navButton")
            btn.clicked.connect(lambda checked, idx=i: self._switch_page(idx))
            sidebar_layout.addWidget(btn)
            self._nav_buttons.append(btn)

        sidebar_layout.addStretch()

        # Connection status at bottom
        self._conn_label = QLabel("● DISCONNECTED")
        self._conn_label.setObjectName("connLabel")
        self._conn_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._conn_label.setFont(QFont("Courier New", 9))
        self._conn_label.setFixedHeight(36)
        sidebar_layout.addWidget(self._conn_label)

        root_layout.addWidget(sidebar)

        # ── Main content area ────────────────────────────────────
        content_frame = QFrame()
        content_frame.setObjectName("contentFrame")
        content_layout = QVBoxLayout(content_frame)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)

        # Pages
        self.dashboard = DashboardTab(self.s3, self.job_store, self.settings,
                                      on_connect=self._on_connect)
        self.jobs_tab = JobsTab(self.s3, self.job_store, self.settings)
        self.browser_tab = BrowserTab(self.s3, self.settings)
        self.cleanup_tab = CleanupTab(self.s3, self.settings)
        self.settings_tab = SettingsTab(self.settings, self.s3,
                                        on_connect=self._on_connect)

        self._page_stack.addWidget(self.dashboard)
        self._page_stack.addWidget(self.jobs_tab)
        self._page_stack.addWidget(self.browser_tab)
        self._page_stack.addWidget(self.cleanup_tab)
        self._page_stack.addWidget(self.settings_tab)

        content_layout.addWidget(self._page_stack)
        root_layout.addWidget(content_frame)

    def _switch_page(self, index: int):
        for i, btn in enumerate(self._nav_buttons):
            btn.setChecked(i == index)
        self._page_stack.setCurrentIndex(index)

    def _on_connect(self, success: bool, message: str):
        if success:
            self._conn_label.setText("● CONNECTED")
            self._conn_label.setStyleSheet("color: #39ff14;")
        else:
            self._conn_label.setText("● DISCONNECTED")
            self._conn_label.setStyleSheet("color: #ff4444;")