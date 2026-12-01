"""Token-driven Qt stylesheet generator for VDM themes."""

from __future__ import annotations

from vdm.gui.themes.manager import Theme, ThemeManager, blend_hex, contrast_text_for


def generate_stylesheet(theme: Theme) -> str:
    """Generate a complete Qt stylesheet using only tokens derived from `theme`."""
    c = theme.colors
    on_accent = contrast_text_for(c.accent, light_text="#FFFFFF", dark_text="#071007")
    on_accent_hover = contrast_text_for(c.accent_hover, light_text="#FFFFFF", dark_text="#050A05")
    accent_tint_bg = blend_hex(c.surface, c.accent, 0.16)
    accent_tint_hover = blend_hex(c.surface, c.accent, 0.25)
    danger_bg = blend_hex(c.surface, c.error, 0.16)
    hover_surface = blend_hex(c.surface, c.text, 0.06)
    hover_row = blend_hex(c.bg, c.text, 0.05)
    subtle_grid = blend_hex(c.bg, c.border, 0.45)
    disabled_bg = blend_hex(c.surface, c.bg, 0.5)
    disabled_border = blend_hex(c.border, c.bg, 0.45)
    input_bg = c.surface_alt if theme.is_light else c.bg
    card_bg = c.surface_alt if theme.is_light else c.surface

    return f"""
QMainWindow, QDialog, QWidget {{
    background-color: {c.bg};
    color: {c.text};
    font-family: "Segoe UI", "Inter", system-ui, sans-serif;
    font-size: 13px;
}}

QLabel {{
    background: transparent;
    color: {c.text};
}}

QLabel[tone="muted"] {{
    background: transparent;
    color: {c.text_muted};
}}

QLabel[tone="accent"] {{
    background: transparent;
    color: {c.accent};
}}

QLabel[tone="success"] {{
    background: transparent;
    color: {c.success};
}}

QLabel[tone="warning"] {{
    background: transparent;
    color: {c.warning};
}}

QLabel[tone="error"] {{
    background: transparent;
    color: {c.error};
}}

QLabel#ThumbPreview {{
    background-color: {c.surface_alt};
    border: 1px solid {c.border};
    border-radius: 6px;
    color: {c.text_muted};
}}

QFrame#TopHeader {{
    background-color: {c.surface};
    border: none;
    border-bottom: 1px solid {c.border};
}}

QLabel#AppTitle {{
    background: transparent;
    color: {c.text};
    font-size: 17px;
    font-weight: 800;
    letter-spacing: 0.4px;
}}

QLabel#AppSubtitle {{
    background: transparent;
    color: {c.text_muted};
    font-size: 11px;
    font-weight: 500;
}}

QLineEdit#GlobalSearch {{
    background-color: {input_bg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 10px;
    padding: 7px 14px;
    font-size: 13px;
}}

QLineEdit#GlobalSearch:hover {{
    border-color: {c.text_muted};
}}

QLineEdit#GlobalSearch:focus {{
    border-color: {c.accent};
    background-color: {c.surface_alt};
}}

QPushButton#ExtensionStatusPill {{
    border-radius: 13px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#ExtensionStatusPill[connected="false"] {{
    background-color: {c.surface_alt};
    color: {c.text_muted};
    border: 1px solid {c.border};
}}

QPushButton#ExtensionStatusPill[connected="false"]:hover {{
    border-color: {c.accent};
    color: {c.text};
}}

QPushButton#ExtensionStatusPill[connected="true"] {{
    background-color: {blend_hex(c.surface, c.success, 0.16)};
    color: {c.success};
    border: 1px solid {c.success};
}}

QPushButton#ExtensionStatusPill[connected="true"]:hover {{
    background-color: {blend_hex(c.surface, c.success, 0.24)};
}}

QPushButton#ThemeToggleBtn {{
    background-color: {c.surface_alt};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 9px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}}

QPushButton#ThemeToggleBtn:hover {{
    background-color: {hover_surface};
    border-color: {c.accent};
    color: {c.accent};
}}

QToolBar, QToolBar#SecondaryToolbar {{
    background-color: {c.surface};
    border: none;
    border-bottom: 1px solid {c.border};
    spacing: 4px;
    padding: 3px 10px;
}}

QToolBar::separator {{
    background-color: {c.border};
    width: 1px;
    margin: 4px 4px;
}}

QWidget#ToolbarSpacer {{
    background-color: transparent;
    border: none;
}}

QToolButton {{
    background-color: {c.surface_alt};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 7px;
    padding: 3px 7px;
    font-size: 11px;
    font-weight: 500;
}}

QToolButton:hover {{
    background-color: {hover_surface};
    border-color: {c.accent};
    color: {c.text};
}}

QToolButton:pressed {{
    background-color: {c.selection};
    border-color: {c.accent};
}}

QToolButton:disabled {{
    background-color: {disabled_bg};
    color: {c.text_muted};
    border-color: {disabled_border};
}}

QToolButton#PrimaryAction {{
    background-color: {accent_tint_bg};
    border: 1px solid {c.accent};
    color: {c.accent};
    font-weight: 600;
}}

QToolButton#PrimaryAction:hover {{
    background-color: {accent_tint_hover};
    color: {c.accent_hover};
}}

QFrame#PasteVideoBar {{
    background-color: {c.surface};
    border: none;
    border-bottom: 1px solid {c.border};
}}

QLabel#PasteBarTitle {{
    background: transparent;
    color: {c.text};
    font-weight: 700;
}}

QLineEdit#PasteHeroInput {{
    background-color: {input_bg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 10px;
    padding: 8px 14px;
    font-size: 14px;
}}

QLineEdit#PasteHeroInput:hover {{
    border-color: {c.text_muted};
}}

QLineEdit#PasteHeroInput:focus {{
    border-color: {c.accent};
    background-color: {c.surface_alt};
}}

QSplitter::handle {{
    background-color: {c.border};
    width: 1px;
}}

QListWidget#Sidebar {{
    background-color: {c.surface};
    border: none;
    border-right: 1px solid {c.border};
    padding: 8px 8px;
    outline: none;
}}

QListWidget#Sidebar::item {{
    border-radius: 8px;
    padding: 7px 10px;
    margin: 1px 2px;
    color: {c.text};
    border-left: 3px solid transparent;
}}

QListWidget#Sidebar::item:hover {{
    background-color: {hover_surface};
    color: {c.text};
}}

QListWidget#Sidebar::item:selected {{
    background-color: {accent_tint_bg};
    color: {c.accent};
    border-left: 3px solid {c.accent};
    font-weight: 600;
}}

QListWidget#Sidebar::item:disabled {{
    background-color: transparent;
    color: {c.text_muted};
    font-size: 11px;
    font-weight: 700;
    padding: 10px 8px 4px 8px;
}}

QTableView, QTableWidget {{
    background-color: {c.bg};
    alternate-background-color: {c.surface_alt};
    gridline-color: {subtle_grid};
    border: none;
    selection-background-color: {c.selection};
    selection-color: {c.text};
    outline: none;
}}

QHeaderView::section {{
    background-color: {c.surface};
    color: {c.text_muted};
    border: none;
    border-bottom: 1px solid {c.border};
    border-right: 1px solid {subtle_grid};
    padding: 9px 10px;
    font-weight: 600;
    font-size: 12px;
}}

QTableWidget::item {{
    padding: 6px 10px;
    border-bottom: 1px solid {subtle_grid};
}}

QTableWidget::item:hover {{
    background-color: {hover_row};
}}

QTableWidget::item:selected {{
    background-color: {c.selection};
    color: {c.text};
}}

QFrame#EmptyCard {{
    background-color: {card_bg};
    border: 1px dashed {c.border};
    border-radius: 16px;
}}

QFrame#EmptyCard:hover {{
    border-color: {c.accent};
}}

QLabel#EmptyHeading {{
    background: transparent;
    color: {c.text};
    font-size: 19px;
    font-weight: 700;
}}

QLabel#EmptySubtitle {{
    background: transparent;
    color: {c.text_muted};
    font-size: 13px;
}}

QLabel#EmptyHint {{
    background: transparent;
    color: {c.text_muted};
    font-size: 12px;
}}

QLineEdit#EmptyLinkInput {{
    background-color: {input_bg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 9px;
    padding: 8px 14px;
    font-size: 13px;
}}

QLineEdit#EmptyLinkInput:focus {{
    border-color: {c.accent};
}}

QFrame#DashboardStrip {{
    background-color: {c.surface};
    border: none;
    border-top: 1px solid {c.border};
}}

QFrame#StatCard {{
    background-color: {card_bg};
    border: 1px solid {c.border};
    border-radius: 10px;
}}

QFrame#StatCard:hover {{
    border-color: {c.accent};
}}

QLabel#StatCardTitle {{
    background: transparent;
    color: {c.text_muted};
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.6px;
}}

QLabel#StatCardValue {{
    background: transparent;
    color: {c.text};
    font-size: 15px;
    font-weight: 700;
}}

QFrame#ThemeCard {{
    background-color: {card_bg};
    border: 1px solid {c.border};
    border-radius: 12px;
}}

QFrame#ThemeCard:hover {{
    border-color: {c.accent_hover};
}}

QFrame#ThemeCard[selected="true"] {{
    background-color: {accent_tint_bg};
    border: 2px solid {c.accent};
}}

QFrame#ThemeCard[locked="true"] {{
    background-color: {disabled_bg};
    border: 1px dashed {c.border};
}}

QFrame#ThemeCard[locked="true"]:hover {{
    border-color: {c.text_muted};
}}

QProgressBar {{
    background-color: {c.progress_track};
    border: none;
    border-radius: 4px;
    height: 7px;
    text-align: center;
}}

QProgressBar::chunk {{
    background-color: {c.progress_fill};
    border-radius: 4px;
}}

QFrame#UnlockToast {{
    background-color: {c.surface};
    border: 1px solid {c.accent};
    border-radius: 12px;
}}

QStatusBar {{
    background-color: {c.surface};
    border-top: 1px solid {c.border};
    color: {c.text_muted};
    padding: 3px 12px;
    font-size: 12px;
}}

QStatusBar::item {{
    border: none;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTimeEdit {{
    background-color: {input_bg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 7px;
    padding: 6px 10px;
    selection-background-color: {c.selection};
    selection-color: {c.text};
}}

QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus, QTimeEdit:focus {{
    border-color: {c.accent};
}}

QComboBox QAbstractItemView {{
    background-color: {c.surface};
    color: {c.text};
    border: 1px solid {c.border};
    selection-background-color: {c.selection};
    selection-color: {c.text};
}}

QPushButton {{
    background-color: {c.surface_alt};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 8px;
    padding: 7px 15px;
    font-weight: 500;
}}

QPushButton:hover {{
    border-color: {c.accent};
    background-color: {hover_surface};
}}

QPushButton:disabled {{
    background-color: {disabled_bg};
    color: {c.text_muted};
    border-color: {disabled_border};
}}

QPushButton#PrimaryButton {{
    background-color: {c.accent};
    border: 1px solid {c.accent};
    color: {on_accent};
    font-weight: 700;
}}

QPushButton#PrimaryButton:hover {{
    background-color: {c.accent_hover};
    border-color: {c.accent_hover};
    color: {on_accent_hover};
}}

QPushButton#DangerButton {{
    background-color: {danger_bg};
    border: 1px solid {c.error};
    color: {c.error};
    font-weight: 600;
}}

QGroupBox {{
    border: 1px solid {c.border};
    border-radius: 9px;
    margin-top: 10px;
    padding-top: 12px;
    font-weight: 600;
    color: {c.text};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
}}

QTabWidget::pane {{
    border: 1px solid {c.border};
    border-radius: 9px;
    background-color: {c.surface};
}}

QTabBar::tab {{
    background-color: {c.surface_alt};
    color: {c.text_muted};
    border: 1px solid {c.border};
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 7px 14px;
    margin-right: 4px;
}}

QTabBar::tab:selected {{
    background-color: {c.surface};
    color: {c.accent};
    border-color: {c.accent};
    font-weight: 600;
}}

QCheckBox, QRadioButton {{
    color: {c.text};
    spacing: 8px;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid {c.border};
    background-color: {input_bg};
}}

QCheckBox::indicator:checked {{
    background-color: {c.accent};
    border-color: {c.accent};
}}

QMenu {{
    background-color: {c.surface};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 9px;
    padding: 6px;
}}

QMenu::item {{
    padding: 6px 18px;
    border-radius: 5px;
}}

QMenu::item:selected {{
    background-color: {accent_tint_bg};
    color: {c.accent};
}}

QMenu::separator {{
    height: 1px;
    background-color: {c.border};
    margin: 4px 8px;
}}

QToolTip {{
    background-color: {c.surface};
    color: {c.text};
    border: 1px solid {c.border};
    padding: 5px 8px;
    border-radius: 6px;
}}

QListWidget {{
    background-color: {input_bg};
    color: {c.text};
    border: 1px solid {c.border};
    border-radius: 7px;
}}

QScrollBar:vertical {{
    background: {c.bg};
    width: 10px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background: {c.border};
    border-radius: 5px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: {c.accent};
}}

QScrollBar:horizontal {{
    background: {c.bg};
    height: 10px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background: {c.border};
    border-radius: 5px;
    min-width: 24px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {c.accent};
}}
"""


def get_stylesheet(theme: str) -> str:
    """Return QSS stylesheet for a theme ID (supports `'dark'` / `'light'` aliases)."""
    manager = ThemeManager.instance()
    return manager.build_stylesheet(manager.get_theme(theme))
