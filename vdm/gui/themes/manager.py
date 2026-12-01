"""JSON-backed ThemeManager with validation, unlock rules, import/export, and live Qt application."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from vdm.db.models import DownloadStats
from vdm.utils.filename import format_bytes
from vdm.utils.logging import get_logger
from vdm.utils.paths import get_app_data_dir

logger = get_logger("vdm.gui.themes")

REQUIRED_COLOR_KEYS: tuple[str, ...] = (
    "bg",
    "surface",
    "surface_alt",
    "border",
    "text",
    "text_muted",
    "accent",
    "accent_hover",
    "success",
    "warning",
    "error",
    "progress_track",
    "progress_fill",
    "selection",
)

SUPPORTED_RARITIES: tuple[str, ...] = ("free", "common", "rare", "legendary")

SUPPORTED_UNLOCK_RULE_TYPES: tuple[str, ...] = (
    "first_media_download",
    "completed_downloads",
    "total_bytes",
    "resumed_downloads",
    "active_days",
    "completed_videos",
)

DEFAULT_THEME_ID = "viper_green"
DEFAULT_LIGHT_THEME_ID = "sahara_horned_viper"

_HEX_COLOR_RE = re.compile(r"^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
_RARITY_ORDER = {"free": 0, "common": 1, "rare": 2, "legendary": 3}


def normalize_hex_color(value: Any) -> str:
    """Validate and normalize a CSS hex color string (`#RRGGBB` or `#RRGGBBAA`)."""
    if not isinstance(value, str):
        raise ValueError(f"Color must be a string, got {type(value).__name__}")
    raw = value.strip()
    if not _HEX_COLOR_RE.match(raw):
        raise ValueError(f"Invalid hex color: {value!r}")
    digits = raw[1:]
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits.upper()}"


def blend_hex(base_hex: str, tint_hex: str, factor: float) -> str:
    """Linearly interpolate two hex colors (`factor=0` -> base, `factor=1` -> tint)."""
    c1 = QColor(base_hex)
    c2 = QColor(tint_hex)
    t = max(0.0, min(1.0, float(factor)))
    r = round(c1.red() + (c2.red() - c1.red()) * t)
    g = round(c1.green() + (c2.green() - c1.green()) * t)
    b = round(c1.blue() + (c2.blue() - c1.blue()) * t)
    return f"#{r:02X}{g:02X}{b:02X}"


def contrast_text_for(bg_hex: str, light_text: str = "#FFFFFF", dark_text: str = "#0B0F14") -> str:
    """Pick high-contrast foreground text (`dark_text` or `light_text`) for a background hex color."""
    c = QColor(bg_hex)

    def _lin(channel: float) -> float:
        s = channel / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    luminance = 0.2126 * _lin(c.red()) + 0.7152 * _lin(c.green()) + 0.0722 * _lin(c.blue())
    return dark_text if luminance > 0.34 else light_text


def set_widget_tone(widget: QWidget, tone: str) -> None:
    """Set a semantic `[tone]` dynamic property and refresh QSS polish."""
    widget.setProperty("tone", tone)
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _format_target_bytes(num_bytes: int) -> str:
    gb = 1024**3
    mb = 1024**2
    if num_bytes >= gb and num_bytes % gb == 0:
        return f"{num_bytes // gb} GB"
    if num_bytes >= mb and num_bytes % mb == 0:
        return f"{num_bytes // mb} MB"
    return format_bytes(num_bytes)


@dataclass(frozen=True, slots=True)
class UnlockRule:
    """Unlock condition for a locked theme."""

    type: str
    value: int

    def to_dict(self) -> dict[str, Any]:
        """Serialize unlock rule for JSON export."""
        return {"type": self.type, "value": self.value}


@dataclass(frozen=True, slots=True)
class UnlockProgress:
    """Computed unlock status and progress bar values for one theme."""

    unlocked: bool
    current: int
    target: int
    requirement_text: str
    progress_text: str

    @property
    def percent(self) -> float:
        """Completion percentage clamped to `[0.0, 100.0]`."""
        if self.unlocked or self.target <= 0:
            return 100.0
        return min(100.0, (self.current / self.target) * 100.0)


def format_unlock_requirement(rule: UnlockRule | None) -> str:
    """Render an unlock rule in clear plain language."""
    if rule is None:
        return "Always unlocked"
    if rule.type == "first_media_download":
        return "Complete your first media download"
    if rule.type == "completed_downloads":
        return f"Complete {rule.value} downloads"
    if rule.type == "total_bytes":
        return f"Download {_format_target_bytes(rule.value)} total"
    if rule.type == "resumed_downloads":
        return f"Resume {rule.value} paused downloads"
    if rule.type == "active_days":
        return f"Use VDM on {rule.value} active days"
    if rule.type == "completed_videos":
        return f"Complete {rule.value} video downloads"
    return "Complete unlock challenge"


def _rule_current_value(rule: UnlockRule, stats: DownloadStats) -> int:
    if rule.type == "first_media_download":
        return stats.media_completed_count
    if rule.type == "completed_downloads":
        return stats.completed_count
    if rule.type == "total_bytes":
        return stats.total_bytes
    if rule.type == "resumed_downloads":
        return stats.resume_count
    if rule.type == "active_days":
        return len(stats.active_days)
    if rule.type == "completed_videos":
        return stats.video_count
    return 0


def evaluate_rule_progress(rule: UnlockRule, stats: DownloadStats) -> tuple[int, int, str]:
    """Return `(current_clamped, target, human_progress_text)` for a rule against `stats`."""
    target = max(1, int(rule.value))
    raw_current = max(0, _rule_current_value(rule, stats))
    clamped = min(raw_current, target)
    if rule.type == "total_bytes":
        progress_text = f"{format_bytes(clamped)} / {_format_target_bytes(target)}"
    elif rule.type == "active_days":
        progress_text = f"{clamped} / {target} days"
    else:
        progress_text = f"{clamped} / {target}"
    return clamped, target, progress_text


@dataclass(frozen=True, slots=True)
class ThemeColors:
    """Validated color token set for a VDM theme."""

    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    accent: str
    accent_hover: str
    success: str
    warning: str
    error: str
    progress_track: str
    progress_fill: str
    selection: str

    @classmethod
    def from_dict(cls, raw: Any) -> ThemeColors:
        """Parse and validate all required color tokens from a JSON object."""
        if not isinstance(raw, dict):
            raise ValueError("Theme 'colors' must be a JSON object")
        missing = [k for k in REQUIRED_COLOR_KEYS if k not in raw]
        if missing:
            raise ValueError(f"Theme missing required color keys: {', '.join(missing)}")
        parsed = {k: normalize_hex_color(raw[k]) for k in REQUIRED_COLOR_KEYS}
        return cls(**parsed)

    def to_dict(self) -> dict[str, str]:
        """Return color tokens as a plain dictionary."""
        return {k: getattr(self, k) for k in REQUIRED_COLOR_KEYS}


@dataclass(frozen=True, slots=True)
class Theme:
    """Complete validated VDM theme definition."""

    id: str
    name: str
    species_note: str
    mode: str  # "dark" | "light"
    colors: ThemeColors
    rarity: str = "free"  # "free" | "common" | "rare" | "legendary"
    locked: bool = False
    unlock: UnlockRule | None = None
    is_custom: bool = False
    source_path: Path | None = None

    @property
    def is_light(self) -> bool:
        """Return True if this theme uses a light appearance."""
        return self.mode == "light"

    def to_export_dict(self, theme_id: str | None = None) -> dict[str, Any]:
        """Serialize theme into a shareable, unlocked JSON dictionary."""
        return {
            "id": theme_id or self.id,
            "name": self.name,
            "species_note": self.species_note,
            "mode": self.mode,
            "rarity": "free",
            "locked": False,
            "unlock": None,
            "colors": self.colors.to_dict(),
        }


BUILTIN_DEFAULT_THEME = Theme(
    id=DEFAULT_THEME_ID,
    name="Viper Green",
    species_note="Inspired by the emerald tree viper — deep obsidian shadows with vivid lime scales.",
    mode="dark",
    rarity="free",
    locked=False,
    unlock=None,
    colors=ThemeColors(
        bg="#0D1117",
        surface="#161B22",
        surface_alt="#1D2430",
        border="#2B3442",
        text="#E6EDF3",
        text_muted="#8B949E",
        accent="#39D353",
        accent_hover="#52E66B",
        success="#2EA043",
        warning="#D29922",
        error="#F85149",
        progress_track="#222A36",
        progress_fill="#39D353",
        selection="#163622",
    ),
)


def validate_theme_payload(
    data: Any,
    source_path: Path | None = None,
    is_custom: bool = False,
) -> Theme:
    """Validate raw JSON payload and return a `Theme`, or raise `ValueError`."""
    if not isinstance(data, dict):
        raise ValueError("Theme JSON root must be an object")

    theme_id = str(data.get("id") or "").strip()
    name = str(data.get("name") or "").strip()
    species_note = str(data.get("species_note") or "").strip()
    mode = str(data.get("mode") or "").strip().lower()

    if not theme_id:
        raise ValueError("Theme 'id' must be a non-empty string")
    if not name:
        raise ValueError("Theme 'name' must be a non-empty string")
    if not species_note:
        raise ValueError("Theme 'species_note' must be a non-empty string")
    if mode not in ("dark", "light"):
        raise ValueError(f"Theme 'mode' must be 'dark' or 'light', got {mode!r}")

    locked = bool(data.get("locked", False)) if not is_custom else False

    raw_rarity = str(data.get("rarity") or "").strip().lower()
    if not raw_rarity:
        rarity = "common" if locked else "free"
    elif raw_rarity not in SUPPORTED_RARITIES:
        raise ValueError(f"Theme 'rarity' must be one of {SUPPORTED_RARITIES}, got {raw_rarity!r}")
    else:
        rarity = "free" if is_custom else raw_rarity

    unlock_rule: UnlockRule | None = None
    raw_unlock = data.get("unlock")
    if locked:
        if not isinstance(raw_unlock, dict):
            raise ValueError("Locked theme must provide an 'unlock' rule object")
        rule_type = str(raw_unlock.get("type") or "").strip()
        if rule_type not in SUPPORTED_UNLOCK_RULE_TYPES:
            raise ValueError(f"Unsupported unlock rule type: {rule_type!r}")
        raw_val = raw_unlock.get("value")
        if not isinstance(raw_val, int) or isinstance(raw_val, bool) or raw_val < 1:
            raise ValueError(f"Unlock rule 'value' must be a positive integer, got {raw_val!r}")
        unlock_rule = UnlockRule(type=rule_type, value=raw_val)

    colors = ThemeColors.from_dict(data.get("colors"))
    return Theme(
        id=theme_id,
        name=name,
        species_note=species_note,
        mode=mode,
        colors=colors,
        rarity=rarity,
        locked=locked,
        unlock=unlock_rule,
        is_custom=is_custom,
        source_path=source_path,
    )


def get_default_themes_dir() -> Path:
    """Locate `assets/themes/` across frozen PyInstaller bundles and source checkouts."""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / "themes")
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / "assets" / "themes")
        candidates.append(exe_dir / "_internal" / "assets" / "themes")

    repo_root = Path(__file__).resolve().parents[3]
    candidates.append(repo_root / "assets" / "themes")

    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[-1]


def get_default_custom_themes_dir() -> Path:
    """Return the user custom themes directory inside VDM's app data folder."""
    return get_app_data_dir(create=False) / "themes"


def detect_windows_theme_mode() -> str | None:
    """Detect OS light/dark app mode (`'light'`, `'dark'`, or `None` if unavailable)."""
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "light" if int(val) == 1 else "dark"
        except OSError:
            pass

    app = QGuiApplication.instance()
    if app is not None:
        hints = app.styleHints()
        if hints is not None:
            scheme = hints.colorScheme()
            if scheme == Qt.ColorScheme.Light:
                return "light"
            if scheme == Qt.ColorScheme.Dark:
                return "dark"
    return None


class ThemeManager(QObject):
    """Loads, validates, unlocks, imports/exports, and live-applies JSON themes."""

    theme_changed = Signal(object)  # Theme

    _default_instance: ThemeManager | None = None

    def __init__(
        self,
        themes_dir: Path | str | None = None,
        custom_themes_dir: Path | str | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.themes_dir = Path(themes_dir) if themes_dir is not None else get_default_themes_dir()
        if custom_themes_dir is not None:
            self.custom_themes_dir = Path(custom_themes_dir)
        elif themes_dir is not None:
            # Isolated test directory: keep custom themes separate unless explicitly provided.
            self.custom_themes_dir = Path(themes_dir) / "_custom"
        else:
            self.custom_themes_dir = get_default_custom_themes_dir()

        self._themes: dict[str, Theme] = {}
        self._builtin_ids: set[str] = set()
        self._unlocked_ids: set[str] = set()
        self._stats: DownloadStats = DownloadStats()
        self._current_theme: Theme = BUILTIN_DEFAULT_THEME
        self.reload_themes()

    @classmethod
    def instance(cls) -> ThemeManager:
        """Return the shared application `ThemeManager` singleton."""
        if cls._default_instance is None:
            cls._default_instance = cls()
        return cls._default_instance

    @property
    def current_theme(self) -> Theme:
        """Return the currently active `Theme`."""
        return self._current_theme

    @property
    def current_stats(self) -> DownloadStats:
        """Return the latest synchronized `DownloadStats`."""
        return self._stats

    def reload_themes(self) -> None:
        """Scan built-in and custom `*.json` files, validate each, and ensure default fallback."""
        loaded: dict[str, Theme] = {}
        builtin_ids: set[str] = set()

        if self.themes_dir.is_dir():
            for path in sorted(self.themes_dir.glob("*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    theme = validate_theme_payload(raw, source_path=path, is_custom=False)
                    loaded[theme.id] = theme
                    builtin_ids.add(theme.id)
                except Exception as exc:
                    logger.warning("Skipping invalid theme file %s: %s", path.name, exc)

        if DEFAULT_THEME_ID not in loaded:
            loaded[DEFAULT_THEME_ID] = BUILTIN_DEFAULT_THEME
            builtin_ids.add(DEFAULT_THEME_ID)

        if self.custom_themes_dir.is_dir():
            for path in sorted(self.custom_themes_dir.glob("*.json")):
                try:
                    raw = json.loads(path.read_text(encoding="utf-8"))
                    theme = validate_theme_payload(raw, source_path=path, is_custom=True)
                    if theme.id in builtin_ids:
                        continue
                    loaded[theme.id] = theme
                except Exception as exc:
                    logger.warning("Skipping invalid custom theme file %s: %s", path.name, exc)

        self._themes = loaded
        self._builtin_ids = builtin_ids
        if self._current_theme.id in self._themes and self.is_theme_unlocked(self._current_theme.id):
            self._current_theme = self._themes[self._current_theme.id]
        else:
            self._current_theme = self._themes[DEFAULT_THEME_ID]

    def list_themes(self) -> list[Theme]:
        """Return all valid loaded themes ordered: Viper Green, Free/Custom, Common, Rare, Legendary."""
        return sorted(
            self._themes.values(),
            key=lambda t: (
                0 if t.id == DEFAULT_THEME_ID else 1,
                _RARITY_ORDER.get(t.rarity, 99),
                0 if not t.is_custom else 1,
                t.name.lower(),
            ),
        )

    def normalize_theme_id(self, theme_id: str | None) -> str:
        """Map legacy `'dark'`/`'light'` values and unknown IDs to a valid theme ID."""
        cleaned = (theme_id or "").strip().lower()
        if cleaned == "dark" or not cleaned:
            return DEFAULT_THEME_ID
        if cleaned == "light":
            if DEFAULT_LIGHT_THEME_ID in self._themes:
                return DEFAULT_LIGHT_THEME_ID
            for t in self._themes.values():
                if t.is_light:
                    return t.id
            return DEFAULT_THEME_ID
        for tid in self._themes:
            if tid.lower() == cleaned:
                return tid
        return DEFAULT_THEME_ID

    def get_theme(self, theme_id: str | None) -> Theme:
        """Return the requested `Theme`, falling back safely to the default theme."""
        resolved_id = self.normalize_theme_id(theme_id)
        return self._themes.get(resolved_id, self._themes[DEFAULT_THEME_ID])

    # ------------------------------------------------------------------
    # Unlock Evaluation & State
    # ------------------------------------------------------------------

    def set_unlocked_themes(self, theme_ids: Iterable[str]) -> None:
        """Load persisted unlocked theme IDs (typically from SQLite)."""
        self._unlocked_ids = {str(tid) for tid in theme_ids if tid}

    def set_stats(self, stats: DownloadStats) -> list[str]:
        """Update cumulative stats and return any newly unlocked theme IDs."""
        self._stats = stats
        newly = self.evaluate_unlocks(stats)
        self._unlocked_ids.update(newly)
        return newly

    def is_theme_unlocked(self, theme_id: str | None) -> bool:
        """Return True if the theme is free, custom, persisted unlocked, or meets its unlock rule."""
        theme = self.get_theme(theme_id)
        if not theme.locked or theme.is_custom:
            return True
        if theme.id in self._unlocked_ids:
            return True
        if theme.unlock is not None:
            current, target, _txt = evaluate_rule_progress(theme.unlock, self._stats)
            return current >= target
        return False

    def evaluate_unlocks(self, stats: DownloadStats) -> list[str]:
        """Return IDs of locked themes whose unlock rules are now satisfied and not yet unlocked."""
        newly_unlocked: list[str] = []
        for theme in self.list_themes():
            if not theme.locked or theme.is_custom:
                continue
            if theme.id in self._unlocked_ids:
                continue
            if theme.unlock is None:
                continue
            current, target, _txt = evaluate_rule_progress(theme.unlock, stats)
            if current >= target:
                newly_unlocked.append(theme.id)
        return newly_unlocked

    def get_unlock_progress(self, theme: Theme | str) -> UnlockProgress:
        """Compute current unlock status, plain-English requirement, and progress bar text."""
        resolved = theme if isinstance(theme, Theme) else self.get_theme(theme)
        unlocked = self.is_theme_unlocked(resolved.id)
        if not resolved.locked or resolved.is_custom or resolved.unlock is None:
            return UnlockProgress(
                unlocked=True,
                current=1,
                target=1,
                requirement_text="Always unlocked",
                progress_text="Unlocked",
            )
        req_text = format_unlock_requirement(resolved.unlock)
        current, target, prog_text = evaluate_rule_progress(resolved.unlock, self._stats)
        if unlocked:
            current = target
            prog_text = "Unlocked"
        return UnlockProgress(
            unlocked=unlocked,
            current=current,
            target=target,
            requirement_text=req_text,
            progress_text=prog_text,
        )

    # ------------------------------------------------------------------
    # Import / Export Custom Themes
    # ------------------------------------------------------------------

    def import_theme(self, json_path: Path | str) -> Theme:
        """Validate a user JSON theme file, save it as an unlocked custom theme, and reload."""
        src = Path(json_path)
        raw = json.loads(src.read_text(encoding="utf-8"))
        validated = validate_theme_payload(raw, source_path=src, is_custom=True)

        candidate_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", validated.id).strip("_") or "custom_theme"
        if candidate_id in self._builtin_ids:
            candidate_id = f"{candidate_id}_custom"
            suffix = 2
            while candidate_id in self._themes:
                candidate_id = f"{validated.id}_custom_{suffix}"
                suffix += 1

        self.custom_themes_dir.mkdir(parents=True, exist_ok=True)
        dest = self.custom_themes_dir / f"{candidate_id}.json"
        payload = validated.to_export_dict(theme_id=candidate_id)
        dest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self.reload_themes()
        return self.get_theme(candidate_id)

    def export_theme(self, theme_id: str, dest_path: Path | str) -> Path:
        """Export a theme to a clean shareable JSON file."""
        theme = self.get_theme(theme_id)
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(theme.to_export_dict(), indent=2), encoding="utf-8")
        return dest

    # ------------------------------------------------------------------
    # Resolution & Live Application
    # ------------------------------------------------------------------

    def resolve_effective_theme_id(
        self,
        saved_theme_id: str | None,
        follow_windows_theme: bool,
    ) -> str:
        """Resolve which unlocked theme ID should be active, accounting for Windows mode."""
        base = self.get_theme(saved_theme_id)
        if not self.is_theme_unlocked(base.id):
            base = self._themes[DEFAULT_THEME_ID]

        if not follow_windows_theme:
            return base.id

        os_mode = detect_windows_theme_mode()
        if os_mode == "light":
            if base.is_light:
                return base.id
            if DEFAULT_LIGHT_THEME_ID in self._themes and self.is_theme_unlocked(DEFAULT_LIGHT_THEME_ID):
                return DEFAULT_LIGHT_THEME_ID
            for t in self.list_themes():
                if t.is_light and self.is_theme_unlocked(t.id):
                    return t.id
        elif os_mode == "dark":
            if not base.is_light:
                return base.id
            return DEFAULT_THEME_ID
        return base.id

    def build_stylesheet(self, theme: Theme | str | None = None) -> str:
        """Generate a complete Qt stylesheet from the given `Theme` (or theme ID)."""
        from vdm.gui.themes.styles import generate_stylesheet

        resolved = theme if isinstance(theme, Theme) else self.get_theme(theme)
        return generate_stylesheet(resolved)

    def _apply_palette(self, app: QApplication, theme: Theme) -> None:
        c = theme.colors
        pal = QPalette()
        pal.setColor(QPalette.ColorRole.Window, QColor(c.bg))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(c.text))
        pal.setColor(QPalette.ColorRole.Base, QColor(c.surface_alt))
        pal.setColor(QPalette.ColorRole.AlternateBase, QColor(c.surface))
        pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(c.surface))
        pal.setColor(QPalette.ColorRole.ToolTipText, QColor(c.text))
        pal.setColor(QPalette.ColorRole.Text, QColor(c.text))
        pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(c.text_muted))
        pal.setColor(QPalette.ColorRole.Button, QColor(c.surface_alt))
        pal.setColor(QPalette.ColorRole.ButtonText, QColor(c.text))
        pal.setColor(QPalette.ColorRole.Highlight, QColor(c.selection))
        pal.setColor(QPalette.ColorRole.HighlightedText, QColor(c.text))
        pal.setColor(QPalette.ColorRole.Link, QColor(c.accent))
        app.setPalette(pal)

    def apply_theme(self, theme_id: str | None, app: QApplication | None = None) -> Theme:
        """Validate, check unlock status, apply to QApplication palette + QSS, and notify listeners."""
        theme = self.get_theme(theme_id)
        if not self.is_theme_unlocked(theme.id):
            logger.warning("Blocked attempt to apply locked theme: %s", theme.id)
            return self._current_theme

        self._current_theme = theme

        target_app = app
        if target_app is None:
            inst = QApplication.instance()
            if isinstance(inst, QApplication):
                target_app = inst

        if target_app is not None:
            self._apply_palette(target_app, theme)
            target_app.setStyleSheet(self.build_stylesheet(theme))

        self.theme_changed.emit(theme)
        return theme
