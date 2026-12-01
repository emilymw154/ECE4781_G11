"""
run_gui.py - start the NeckBioZ GUI.

    python run_gui.py                 normal start (press Connect on Home)
    python run_gui.py --sim           start and connect to the built-in simulator
    python run_gui.py --open FILE.csv open a recording in the Offline tab
    python run_gui.py --folder DIR    where recordings are saved
                                      (default: ../recordings next to this folder)

    python run_gui.py --selftest 120 --shots DIR
        runs the simulator for 120 s, tests a Bluetooth drop and lost packets,
        saves a screenshot of every tab into DIR and exits (used to test the GUI
        without hardware).
"""
from __future__ import annotations

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from PyQt5 import QtCore, QtGui, QtWidgets  # noqa: E402

from main_window import MainWindow  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="NeckBioZ GUI")
    ap.add_argument("--sim", action="store_true", help="connect to the simulator at start")
    ap.add_argument("--open", metavar="CSV", help="open a recording in the Offline tab")
    ap.add_argument("--folder", default=os.path.normpath(os.path.join(HERE, "..", "recordings")),
                    help="recordings folder")
    ap.add_argument("--selftest", type=float, metavar="SECONDS", help=argparse.SUPPRESS)
    ap.add_argument("--shots", metavar="DIR", help=argparse.SUPPRESS)
    a = ap.parse_args()

    # High-DPI: scale by the monitor's real factor. Qt 5 otherwise rounds
    # Windows' 125 % / 150 % display scaling to 100 % / 200 %, so on a laptop
    # the GUI came out ~33 % too large, and it jumped in size when the window
    # was dragged between the laptop screen and an external monitor.
    if hasattr(QtGui.QGuiApplication, "setHighDpiScaleFactorRoundingPolicy"):   # Qt >= 5.14
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication(sys.argv)
    app.setStyle("Fusion")
    w = MainWindow(a.folder)
    if w.start_maximized:
        w.showMaximized()
    else:
        w.show()
    if a.sim or a.selftest:
        w.home.source.setCurrentIndex(1)
        w.connect_source(True)
    if a.open:
        w.offline.load_path(a.open)
        w.show_tab(w.offline)
    if a.selftest:
        _selftest(app, w, a.selftest, a.shots)
    sys.exit(app.exec_())


def _selftest(app, w, seconds, shots):
    """Scripted run: drop at 30 %, lost packets at 50 %, screenshots at the end."""
    ms = int(seconds * 1000)
    QtCore.QTimer.singleShot(int(ms * 0.3), lambda: w.sim.simulate_drop(5.0))
    QtCore.QTimer.singleShot(int(ms * 0.65), lambda: w.sim.lose_packets(3))
    QtCore.QTimer.singleShot(int(ms * 0.6), lambda: w.send("RATE 100"))
    QtCore.QTimer.singleShot(int(ms * 0.7), lambda: w.send("RATE 50"))

    def finish():
        if shots:
            os.makedirs(shots, exist_ok=True)
            for k in range(w.tabs.count()):
                w.tabs.setCurrentIndex(k)
                if k == 3:
                    for j in range(w.comp.tabs.count()):
                        w.comp.tabs.setCurrentIndex(j)
                        w.comp._last = 0
                        w._refresh()
                        app.processEvents()
                        w.grab().save(os.path.join(shots, f"tab{k}_{j + 1}.png"))
                    continue
                w._refresh()
                app.processEvents()
                w.grab().save(os.path.join(shots, f"tab{k}.png"))
        st = w.store
        print(f"SELFTEST csv={st.log.path} rows={st.log.rows} gaps={len(st.gaps)} lost={st.lost_packets} "
              f"sweeps={len(st.sweeps)} events={len(st.events)} latest={st.latest}")
        w.close()
        app.quit()

    QtCore.QTimer.singleShot(ms, finish)


if __name__ == "__main__":
    main()
