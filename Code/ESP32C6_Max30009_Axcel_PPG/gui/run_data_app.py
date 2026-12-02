"""
run_data_app.py - start the BioZ data app (open and process recordings).

    python run_data_app.py                 lists the recordings folder
    python run_data_app.py FILE.csv        opens FILE.csv straight away
    python run_data_app.py --folder DIR    list DIR instead
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

from run_gui import _log_errors_when_windowless  # noqa: E402


def main():
    _log_errors_when_windowless()
    ap = argparse.ArgumentParser(description="BioZ data app")
    ap.add_argument("csv", nargs="?", help="recording to open")
    ap.add_argument("--folder", default=None, help="recordings folder to list")
    ap.add_argument("--shot", metavar="PNG", help=argparse.SUPPRESS)
    a = ap.parse_args()

    if hasattr(QtGui.QGuiApplication, "setHighDpiScaleFactorRoundingPolicy"):
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")
    from data_app import DataWindow
    w = DataWindow(a.folder)
    w.show()
    if a.csv:
        w.open_path(os.path.abspath(a.csv))
    if a.shot:
        def shot():
            app.processEvents()
            w.grab().save(a.shot)
            app.quit()
        QtCore.QTimer.singleShot(1500, shot)
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
