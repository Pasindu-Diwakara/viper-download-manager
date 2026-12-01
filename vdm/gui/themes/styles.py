"""Modern Dark and Light QSS themes with tasteful neon-green (#39FF14) accents."""

from __future__ import annotations

DARK_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #0e1217;
    color: #e6edf3;
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    font-size: 13px;
}

QToolBar {
    background-color: #141a22;
    border: none;
    border-bottom: 1px solid #232c38;
    spacing: 6px;
    padding: 6px 10px;
}

QToolButton {
    background-color: #1a222d;
    color: #e6edf3;
    border: 1px solid #283342;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}

QToolButton:hover {
    background-color: #212b38;
    border-color: #39FF14;
    color: #ffffff;
}

QToolButton:pressed {
    background-color: #152418;
    border-color: #2ecc11;
}

QToolButton:disabled {
    background-color: #131820;
    color: #5b6878;
    border-color: #1f2732;
}

QToolButton#PrimaryAction {
    background-color: #173316;
    border: 1px solid #39FF14;
    color: #39FF14;
    font-weight: 600;
}

QToolButton#PrimaryAction:hover {
    background-color: #204a1e;
    color: #b7ffaa;
}

QFrame#PasteVideoBar {
    background-color: #131921;
    border: none;
    border-bottom: 1px solid #232c38;
}

QListWidget#Sidebar {
    background-color: #12171e;
    border: none;
    border-right: 1px solid #232c38;
    padding: 8px 6px;
    outline: none;
}

QListWidget#Sidebar::item {
    border-radius: 7px;
    padding: 8px 12px;
    margin: 2px 4px;
    color: #b8c4d0;
}

QListWidget#Sidebar::item:hover {
    background-color: #1a222d;
    color: #ffffff;
}

QListWidget#Sidebar::item:selected {
    background-color: #173316;
    color: #39FF14;
    border-left: 3px solid #39FF14;
    font-weight: 600;
}

QTableView, QTableWidget {
    background-color: #0e1217;
    alternate-background-color: #12171e;
    gridline-color: #1d2530;
    border: none;
    selection-background-color: #1a3120;
    selection-color: #ffffff;
    outline: none;
}

QHeaderView::section {
    background-color: #141a22;
    color: #9aa8b8;
    border: none;
    border-bottom: 1px solid #232c38;
    border-right: 1px solid #1c2430;
    padding: 8px 10px;
    font-weight: 600;
    font-size: 12px;
}

QTableWidget::item {
    padding: 6px 8px;
    border-bottom: 1px solid #181f28;
}

QStatusBar {
    background-color: #141a22;
    border-top: 1px solid #232c38;
    color: #9aa8b8;
    padding: 4px 10px;
}

QStatusBar::item {
    border: none;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTimeEdit {
    background-color: #141a22;
    color: #e6edf3;
    border: 1px solid #2a3442;
    border-radius: 6px;
    padding: 6px 10px;
    selection-background-color: #24571c;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTimeEdit:focus {
    border-color: #39FF14;
}

QPushButton {
    background-color: #1a222d;
    color: #e6edf3;
    border: 1px solid #2c3848;
    border-radius: 7px;
    padding: 7px 16px;
    font-weight: 500;
}

QPushButton:hover {
    border-color: #39FF14;
    background-color: #212b38;
}

QPushButton#PrimaryButton {
    background-color: #28b812;
    border: 1px solid #39FF14;
    color: #081008;
    font-weight: 700;
}

QPushButton#PrimaryButton:hover {
    background-color: #39FF14;
    color: #050a05;
}

QPushButton#DangerButton {
    background-color: #3a181c;
    border: 1px solid #dc2626;
    color: #fca5a5;
}

QGroupBox {
    border: 1px solid #232c38;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
    color: #c8d3df;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}

QTabWidget::pane {
    border: 1px solid #232c38;
    border-radius: 8px;
    background-color: #11161d;
}

QTabBar::tab {
    background-color: #141a22;
    color: #9aa8b8;
    border: 1px solid #232c38;
    border-bottom: none;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    padding: 7px 14px;
    margin-right: 4px;
}

QTabBar::tab:selected {
    background-color: #11161d;
    color: #39FF14;
    border-color: #39FF14;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #364354;
    background-color: #141a22;
}

QCheckBox::indicator:checked {
    background-color: #28b812;
    border-color: #39FF14;
}

QMenu {
    background-color: #161d26;
    border: 1px solid #2a3442;
    border-radius: 8px;
    padding: 6px;
}

QMenu::item {
    padding: 6px 18px;
    border-radius: 5px;
}

QMenu::item:selected {
    background-color: #173316;
    color: #39FF14;
}

QScrollBar:vertical {
    background: #0e1217;
    width: 10px;
}

QScrollBar::handle:vertical {
    background: #283342;
    border-radius: 5px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #39FF14;
}
"""

LIGHT_QSS = """
QMainWindow, QDialog, QWidget {
    background-color: #f4f6f9;
    color: #141a22;
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    font-size: 13px;
}

QToolBar {
    background-color: #ffffff;
    border: none;
    border-bottom: 1px solid #dce2ea;
    spacing: 6px;
    padding: 6px 10px;
}

QToolButton {
    background-color: #f8fafc;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 7px;
    padding: 6px 12px;
    font-weight: 500;
}

QToolButton:hover {
    background-color: #ecfdf5;
    border-color: #16a34a;
}

QToolButton#PrimaryAction {
    background-color: #15803d;
    border: 1px solid #16a34a;
    color: #ffffff;
    font-weight: 600;
}

QFrame#PasteVideoBar {
    background-color: #f8fafc;
    border: none;
    border-bottom: 1px solid #dce2ea;
}

QListWidget#Sidebar {
    background-color: #ffffff;
    border: none;
    border-right: 1px solid #dce2ea;
    padding: 8px 6px;
    outline: none;
}

QListWidget#Sidebar::item {
    border-radius: 7px;
    padding: 8px 12px;
    margin: 2px 4px;
    color: #334155;
}

QListWidget#Sidebar::item:selected {
    background-color: #dcfce7;
    color: #15803d;
    border-left: 3px solid #16a34a;
    font-weight: 600;
}

QTableView, QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #f8fafc;
    gridline-color: #e2e8f0;
    border: none;
    selection-background-color: #dcfce7;
    selection-color: #0f172a;
    outline: none;
}

QHeaderView::section {
    background-color: #f8fafc;
    color: #475569;
    border: none;
    border-bottom: 1px solid #dce2ea;
    padding: 8px 10px;
    font-weight: 600;
}

QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #dce2ea;
    color: #475569;
    padding: 4px 10px;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTimeEdit {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 10px;
}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: #16a34a;
}

QPushButton {
    background-color: #ffffff;
    color: #1e293b;
    border: 1px solid #cbd5e1;
    border-radius: 7px;
    padding: 7px 16px;
}

QPushButton#PrimaryButton {
    background-color: #16a34a;
    border: 1px solid #15803d;
    color: #ffffff;
    font-weight: 700;
}

QGroupBox {
    border: 1px solid #dce2ea;
    border-radius: 8px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}
"""


def get_stylesheet(theme: str) -> str:
    """Return QSS stylesheet for `'dark'` or `'light'` theme."""
    return LIGHT_QSS if theme.lower() == "light" else DARK_QSS
