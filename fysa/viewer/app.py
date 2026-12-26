"""Application entry point: ``python FYSA.py gui [DESIGN]``."""
from __future__ import annotations

import sys
from pathlib import Path


def main(design: Path | None = None, *, template: str | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from fysa import splash
    from fysa.surface_format import install_default_surface_format
    from fysa.viewer.fypa_copies.theme import apply_app_theme, load_saved_theme_mode

    install_default_surface_format()
    # Before any window: Windows then shows FYSA's icon in the taskbar, not
    # python.exe's (FYPA's AppUserModelID approach).
    from fysa.viewer.assets import _set_windows_app_user_model_id, load_app_icon
    _set_windows_app_user_model_id()
    # The splash panel, when there is one, has already made it.
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)
    app.setApplicationName("FYSA")
    # The wheel scrolls the page, not a hovered spin box or combo box.
    from fysa.viewer.wheel_guard import install_wheel_guard
    install_wheel_guard(app)
    # Preferences saved before the rename from TYSA.
    from fysa.viewer.prefs import migrate_legacy_settings
    migrate_legacy_settings()
    apply_app_theme(app, load_saved_theme_mode())
    icon = load_app_icon()
    if icon is not None:
        app.setWindowIcon(icon)
    from fysa.viewer.update_ui import update_session
    update_session().start_automatic()
    if template is not None or (design is not None and design.suffix.lower() == ".whatif"):
        from fysa.viewer.prelayout.window import open_whatif_window
        splash.step("Opening the What-if window", 0.9)
        open_whatif_window(design, template=template)
        splash.close()
        return app.exec()
    if design is None:
        # No design: the launcher, as FYPA starts.
        from fysa.viewer.launcher import LauncherWindow
        splash.step("Opening the launcher", 0.9)
        launcher = LauncherWindow()
        launcher.show()
        splash.close()
        return app.exec()
    from fysa.viewer.window import FysaWindow
    splash.step("Opening the board window", 0.9)
    win = FysaWindow()
    win.show()
    splash.close()
    win.open_design(design)
    return app.exec()
