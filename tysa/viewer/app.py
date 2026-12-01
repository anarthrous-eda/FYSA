"""Application entry point: ``python TYSA.py gui [DESIGN]``."""
from __future__ import annotations

import sys
from pathlib import Path


def main(design: Path | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from tysa.viewer.canvas import install_default_surface_format
    from tysa.viewer.fypa_copies.theme import apply_app_theme, load_saved_theme_mode
    from tysa.viewer.window import TysaWindow

    install_default_surface_format()
    # Before any window: Windows then shows TYSA's icon in the taskbar, not
    # python.exe's (FYPA's AppUserModelID approach).
    from tysa.viewer.assets import _set_windows_app_user_model_id, load_app_icon
    _set_windows_app_user_model_id()
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(sys.argv)
    app.setApplicationName("TYSA")
    # Closing the last window returns to the launcher; File > Exit quits.
    from tysa.viewer.launcher import RETURN_PROPERTY
    app.setProperty(RETURN_PROPERTY, True)
    apply_app_theme(app, load_saved_theme_mode())
    icon = load_app_icon()
    if icon is not None:
        app.setWindowIcon(icon)
    if design is None:
        # No design: the launcher, as FYPA starts.
        from tysa.viewer.launcher import LauncherWindow
        launcher = LauncherWindow()
        launcher.show()
        return app.exec()
    if design.suffix.lower() == ".whatif":
        from tysa.viewer.prelayout.window import open_whatif_window
        open_whatif_window(design)
        return app.exec()
    win = TysaWindow()
    win.show()
    win.open_design(design)
    return app.exec()
