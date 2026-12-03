"""
Application stylesheet - dark industrial theme
"""

DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #1a1d24;
    color: #e8eaf0;
    font-family: 'Courier New', monospace;
}

/* ── Sidebar ─────────────────────────────── */
QFrame#sidebar {
    background-color: #13151c;
    border-right: 1px solid #2e3545;
}

QFrame#logoFrame {
    background-color: #13151c;
    padding: 8px;
}

QLabel#logoLabel {
    color: #4af0c4;
    letter-spacing: 2px;
}

QFrame#separator {
    color: #2e3545;
    background-color: #2e3545;
    max-height: 1px;
    margin: 0px;
}

QPushButton#navButton {
    background-color: transparent;
    color: #9aa8be;
    border: none;
    border-left: 3px solid transparent;
    text-align: left;
    padding-left: 16px;
    font-size: 11px;
    letter-spacing: 1px;
}

QPushButton#navButton:hover {
    background-color: #1e2230;
    color: #e8eaf0;
}

QPushButton#navButton:checked {
    background-color: #1a2540;
    color: #4af0c4;
    border-left: 3px solid #4af0c4;
}

QLabel#connLabel {
    color: #ff6666;
    padding: 8px;
    border-top: 1px solid #2e3545;
    letter-spacing: 1px;
    font-size: 9px;
}

/* ── Content Area ────────────────────────── */
QFrame#contentFrame {
    background-color: #1a1d24;
}

/* ── Page Header ─────────────────────────── */
QLabel#pageTitle {
    color: #4af0c4;
    font-size: 18px;
    font-weight: bold;
    letter-spacing: 3px;
    padding: 20px 24px 4px 24px;
}

QLabel#pageSubtitle {
    color: #7a8fa8;
    font-size: 10px;
    letter-spacing: 2px;
    padding: 0px 24px 16px 24px;
}

/* ── Cards ───────────────────────────────── */
QFrame#card {
    background-color: #20242e;
    border: 1px solid #2e3545;
    border-radius: 4px;
}

QFrame#card:hover {
    border: 1px solid #3e5065;
}

QLabel#cardTitle {
    color: #7a8fa8;
    font-size: 9px;
    letter-spacing: 2px;
    padding: 12px 16px 4px 16px;
}

QLabel#cardValue {
    color: #e8eaf0;
    font-size: 26px;
    font-weight: bold;
    padding: 0px 16px 12px 16px;
}

QLabel#cardValueGreen {
    color: #4af0c4;
    font-size: 26px;
    font-weight: bold;
    padding: 0px 16px 12px 16px;
}

/* ── Buttons ─────────────────────────────── */
QPushButton#primaryBtn {
    background-color: #4af0c4;
    color: #0d1018;
    border: none;
    border-radius: 3px;
    padding: 8px 20px;
    font-weight: bold;
    font-size: 11px;
    letter-spacing: 1px;
}

QPushButton#primaryBtn:hover {
    background-color: #6affda;
}

QPushButton#primaryBtn:pressed {
    background-color: #2ad0a4;
}

QPushButton#primaryBtn:disabled {
    background-color: #2e3545;
    color: #6a7a8a;
}

QPushButton#dangerBtn {
    background-color: transparent;
    color: #ff6666;
    border: 1px solid #ff6666;
    border-radius: 3px;
    padding: 8px 20px;
    font-size: 11px;
    letter-spacing: 1px;
}

QPushButton#dangerBtn:hover {
    background-color: #3a1515;
}

QPushButton#secondaryBtn {
    background-color: transparent;
    color: #c8d4e8;
    border: 1px solid #3e4a5e;
    border-radius: 3px;
    padding: 8px 20px;
    font-size: 11px;
    letter-spacing: 1px;
}

QPushButton#secondaryBtn:hover {
    background-color: #20242e;
    border-color: #5a6a80;
    color: #e8eaf0;
}

/* ── Inputs ──────────────────────────────── */
QLineEdit, QComboBox {
    background-color: #13151c;
    color: #e8eaf0;
    border: 1px solid #3e4a5e;
    border-radius: 3px;
    padding: 7px 10px;
    font-size: 11px;
    selection-background-color: #4af0c4;
    selection-color: #0d1018;
}

QLineEdit:focus, QComboBox:focus {
    border-color: #4af0c4;
}

QComboBox::drop-down {
    border: none;
    padding-right: 8px;
}

QComboBox QAbstractItemView {
    background-color: #13151c;
    color: #e8eaf0;
    border: 1px solid #3e4a5e;
    selection-background-color: #1a2540;
    selection-color: #4af0c4;
}

QCheckBox {
    color: #e8eaf0;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #3e4a5e;
    border-radius: 2px;
    background: #13151c;
}

QCheckBox::indicator:checked {
    background-color: #4af0c4;
    border-color: #4af0c4;
}

/* ── Table ───────────────────────────────── */
QTableWidget {
    background-color: #13151c;
    color: #e8eaf0;
    gridline-color: #2e3545;
    border: 1px solid #2e3545;
    border-radius: 4px;
    selection-background-color: #1a2540;
    selection-color: #4af0c4;
    font-size: 11px;
}

QTableWidget::item {
    padding: 6px 10px;
    border-bottom: 1px solid #20242e;
}

QHeaderView::section {
    background-color: #13151c;
    color: #8a9ab8;
    border: none;
    border-bottom: 1px solid #2e3545;
    border-right: 1px solid #2e3545;
    padding: 8px 10px;
    font-size: 10px;
    letter-spacing: 1px;
}

/* ── Log Output ──────────────────────────── */
QPlainTextEdit#logOutput {
    background-color: #0f1218;
    color: #4af0c4;
    border: 1px solid #2e3545;
    border-radius: 4px;
    font-family: 'Courier New', monospace;
    font-size: 11px;
    padding: 8px;
}

/* ── Progress Bar ────────────────────────── */
QProgressBar {
    background-color: #13151c;
    border: 1px solid #2e3545;
    border-radius: 3px;
    text-align: center;
    color: #e8eaf0;
    font-size: 10px;
    height: 20px;
}

QProgressBar::chunk {
    background-color: #4af0c4;
    border-radius: 2px;
}

/* ── Scroll bars ─────────────────────────── */
QScrollBar:vertical {
    background: #13151c;
    width: 8px;
    border-radius: 4px;
}

QScrollBar::handle:vertical {
    background: #3e4a5e;
    border-radius: 4px;
    min-height: 20px;
}

QScrollBar::handle:vertical:hover {
    background: #5a6a80;
}

QScrollBar:horizontal {
    background: #13151c;
    height: 8px;
}

QScrollBar::handle:horizontal {
    background: #3e4a5e;
    border-radius: 4px;
}

QScrollBar::add-line, QScrollBar::sub-line {
    width: 0;
    height: 0;
}

/* ── Splitter ────────────────────────────── */
QSplitter::handle {
    background-color: #2e3545;
}

/* ── Tab styling (within pages) ──────────── */
QTabWidget::pane {
    border: 1px solid #2e3545;
    background-color: #1a1d24;
}

QTabBar::tab {
    background-color: #13151c;
    color: #7a8fa8;
    padding: 8px 16px;
    border: 1px solid #2e3545;
    border-bottom: none;
    font-size: 10px;
    letter-spacing: 1px;
}

QTabBar::tab:selected {
    background-color: #1a1d24;
    color: #4af0c4;
}

QTabBar::tab:hover {
    color: #e8eaf0;
}

/* ── Label variants ──────────────────────── */
QLabel#statusSuccess { color: #4af0c4; }
QLabel#statusError   { color: #ff6666; }
QLabel#statusWarning { color: #ffbb44; }
QLabel#dimLabel      { color: #8a9ab8; font-size: 10px; }

/* ── GroupBox ────────────────────────────── */
QGroupBox {
    border: 1px solid #2e3545;
    border-radius: 4px;
    margin-top: 16px;
    padding-top: 8px;
    color: #8a9ab8;
    font-size: 10px;
    letter-spacing: 1px;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    color: #8a9ab8;
}
"""