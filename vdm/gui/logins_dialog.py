"""Site Login Manager dialog storing passwords securely in the OS keyring."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from vdm.gui.bridge import EngineBridge
from vdm.gui.themes.manager import set_widget_tone
from vdm.utils.credentials import SiteLoginEntry


class SiteLoginsDialog(QDialog):
    """Manage domain HTTP credentials stored via the OS keyring."""

    def __init__(self, bridge: EngineBridge, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Site Login Manager (OS Keyring)")
        self.resize(520, 400)
        self._bridge = bridge
        self._entries: list[SiteLoginEntry] = []

        self._build_ui()
        self._bridge.site_logins_loaded.connect(self._on_logins_loaded)
        self._bridge.load_site_logins()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(10)

        note = QLabel(
            "Passwords are stored securely in your operating system keyring "
            "(Windows Credential Manager / macOS Keychain / SecretService), never in plaintext SQLite."
        )
        note.setWordWrap(True)
        set_widget_tone(note, "muted")
        note.setStyleSheet("font-size: 12px;")
        root.addWidget(note)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["Domain", "Username"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)

        add_box = QGroupBox("Add / Update Site Login")
        form = QFormLayout(add_box)
        self.domain_edit = QLineEdit()
        self.domain_edit.setPlaceholderText("e.g. files.example.com")
        self.user_edit = QLineEdit()
        self.pass_edit = QLineEdit()
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Domain:", self.domain_edit)
        form.addRow("Username:", self.user_edit)
        form.addRow("Password:", self.pass_edit)

        add_row = QHBoxLayout()
        delete_btn = QPushButton("Delete Selected")
        delete_btn.setObjectName("DangerButton")
        delete_btn.clicked.connect(self._delete_selected)
        save_btn = QPushButton("Save Login")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._save_login)
        add_row.addWidget(delete_btn)
        add_row.addStretch(1)
        add_row.addWidget(save_btn)
        form.addRow(add_row)
        root.addWidget(add_box)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

    def _on_logins_loaded(self, entries: list[SiteLoginEntry]) -> None:
        self._entries = list(entries)
        self.table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            self.table.setItem(row, 0, QTableWidgetItem(entry.domain))
            self.table.setItem(row, 1, QTableWidgetItem(entry.username))

    def _save_login(self) -> None:
        domain = self.domain_edit.text().strip()
        username = self.user_edit.text().strip()
        password = self.pass_edit.text()
        if not domain or not username or not password:
            QMessageBox.warning(self, "Missing Fields", "Enter domain, username, and password.")
            return
        self._bridge.save_site_login(domain, username, password)
        self.domain_edit.clear()
        self.user_edit.clear()
        self.pass_edit.clear()

    def _delete_selected(self) -> None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self._entries):
            return
        entry = self._entries[row]
        self._bridge.delete_site_login(entry.domain, entry.username)
