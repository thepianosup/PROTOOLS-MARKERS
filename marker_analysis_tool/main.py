from __future__ import annotations

import argparse
import logging
import sys
import os

from PySide6 import QtWidgets, QtCore

from .ptsl_client import AppConfig, PTSLClient, PTSLCommandError

from .main_window import MainWindow
from . import log_utils


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Analiza markerów Pro Tools")
    parser.add_argument("--config", help="Ścieżka do pliku konfiguracyjnego (JSON/TOML)")
    parser.add_argument("--log-level", default="INFO", help="Poziom logowania (np. INFO, DEBUG)")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    log_utils.setup_logging(args.log_level)

    try:
        config = AppConfig.load(args.config)
    except Exception as exc:  # pragma: no cover - config validation path
        print(f"Nie udało się wczytać konfiguracji: {exc}", file=sys.stderr)
        return 1

    # --- Fix for WebEngine Stability ---
    # Must be set BEFORE QApplication is created.
    os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = "--disable-gpu"
    QtCore.QCoreApplication.setAttribute(QtCore.Qt.AA_ShareOpenGLContexts)
    if getattr(sys, "frozen", False):
        candidates = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(os.path.join(meipass, "PySide6"))

        exe_dir = os.path.dirname(sys.executable)
        candidates.append(os.path.abspath(os.path.join(exe_dir, "..", "Frameworks", "PySide6")))

        pyside_base = next((c for c in candidates if os.path.exists(c)), None)
        if pyside_base:
            qt_base = os.path.join(pyside_base, "Qt")
            resources_dir = os.path.join(
                qt_base, "lib", "QtWebEngineCore.framework", "Resources"
            )
            locales_dir = os.path.join(resources_dir, "qtwebengine_locales")
            process_path = os.path.join(
                qt_base,
                "lib",
                "QtWebEngineCore.framework",
                "Helpers",
                "QtWebEngineProcess.app",
                "Contents",
                "MacOS",
                "QtWebEngineProcess",
            )

            os.environ.setdefault("QTWEBENGINEPROCESS_PATH", process_path)
            os.environ.setdefault("QTWEBENGINE_RESOURCES_PATH", resources_dir)
            os.environ.setdefault("QTWEBENGINE_LOCALES_PATH", locales_dir)

            logging.info("QtWebEngine paths set: process=%s", process_path)
            logging.info("QtWebEngine resources=%s", resources_dir)
            logging.info("QtWebEngine locales=%s", locales_dir)
        else:
            logging.warning("QtWebEngine paths not set: PySide6 bundle not found")
    # -----------------------------------

    app = QtWidgets.QApplication(sys.argv)

    ptsl_client = PTSLClient(config.ptsl)
    try:
        ptsl_client.connect()
        host_ready = ptsl_client.host_ready_check()
        session_id = ptsl_client.register_connection()
        logging.info("Zarejestrowano połączenie PTSL (session_id=%s)", session_id)
        if not host_ready:
            QtWidgets.QMessageBox.warning(
                None,
                "Pro Tools",
                "Pro Tools nie zgłosił gotowości. Kontynuuj dopiero po pełnym uruchomieniu aplikacji.",
            )
    except (PTSLCommandError, Exception) as exc:
        logging.warning("Nie udało się połączyć z Pro Tools przy starcie: %s", exc)
        # Nie zamykamy aplikacji - uruchamiamy w trybie offline
        # ptsl_client.close() - nie zamykamy, może uda się połączyć później

    window = MainWindow(ptsl_client, PTSLCommandError)
    window.show()
    
    # Connect app quit signal to cleanup
    app.aboutToQuit.connect(window.cleanup)

    exit_code = app.exec()

    ptsl_client.close()

    return exit_code


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())
