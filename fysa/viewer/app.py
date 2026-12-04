"""Application entry point: ``python FYSA.py gui [DESIGN]``."""
from __future__ import annotations

import sys
from pathlib import Path


def main(design: Path | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from fysa.viewer.canvas import install_default_surface_format
    from fysa.viewer.fypa_copies.theme import apply_app_theme, load_saved_theme_mode
    from fysa.viewer.window import FysaWindow

    install_default_surface_format()
    # Before any window: Windows then shows FYSA's icon in the taskbar, not
    # python.exe's (FYPA's AppUserModelID approach).
    from fysa.viewer.assets import _set_windows_app_user_model_id, load_app_icon
    _set_windows_app_user_model_id()
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)
    app.setApplicationName("FYSA")
    # Closing the last window returns to the launcher; File > Exit quits.
    from fysa.viewer.launcher import RETURN_PROPERTY
    app.setProperty(RETURN_PROPERTY, True)
    # Preferences saved before the rename from TYSA.
    from fysa.viewer.prefs import migrate_legacy_settings
    migrate_legacy_settings()
    apply_app_theme(app, load_saved_theme_mode())
    icon = load_app_icon()
    if icon is not None:
        app.setWindowIcon(icon)
    if design is None:
        # No design: the launcher, as FYPA starts.
        from fysa.viewer.launcher import LauncherWindow
        launcher = LauncherWindow()
        launcher.show()
        return app.exec()
    if design.suffix.lower() == ".whatif":
        from fysa.viewer.prelayout.window import open_whatif_window
        open_whatif_window(design)
        return app.exec()
    win = FysaWindow()
    win.show()
    win.open_design(design)
    return app.exec()
