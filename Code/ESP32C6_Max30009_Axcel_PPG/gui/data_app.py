"""
data_app.py - the BioZ data app: open recordings made by the measurement GUI
and process them offline (the Offline tab, see tab_offline.py and
offline_methods.py).

The dropdown lists every CSV in the measurement GUI's recordings folder,
newest first. The folder is shared through the same QSettings entry the
measurement GUI writes (Home > Folder...), so both apps always point at the
same place.

Run:  python run_data_app.py            (or the "BioZ data app GUI" shortcut)
      python run_data_app.py FILE.csv   open a file straight away
"""
from __future__ import annotations

import os
import time
from types import SimpleNamespace

from PyQt5 import QtCore, QtWidgets

from datastore import read_metadata
from tab_offline import OfflineTab

HERE = os.path.dirname(os.path.abspath(__file__))
QS_KEY = ("NeckBioZ", "GUI")           # same settings as the measurement GUI


def default_record_folder() -> str:
    d = QtCore.QSettings(*QS_KEY).value("record_folder", "")
    return str(d) if d else os.path.normpath(os.path.join(HERE, "..", "recordings"))


class DataWindow(QtWidgets.QMainWindow):
    def __init__(self, folder: str | None = None):
        super().__init__()
        self.setWindowTitle("BioZ data app - NeckBioZ recordings")
        self.folder = folder or default_record_folder()
        # OfflineTab only needs app.store.record_folder (start folder for Browse)
        self.store = SimpleNamespace(record_folder=self.folder)

        central = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(central)
        v.setContentsMargins(6, 6, 6, 4)

        bar = QtWidgets.QFrame()
        bar.setFrameShape(QtWidgets.QFrame.StyledPanel)
        h = QtWidgets.QHBoxLayout(bar)
        h.setContentsMargins(6, 3, 6, 3)
        lab = QtWidgets.QLabel("<b>Recording</b>")
        self.pick = QtWidgets.QComboBox()
        self.pick.setMinimumContentsLength(40)
        self.pick.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pick.setToolTip("CSV files in the recordings folder, newest first")
        self.btn_open = QtWidgets.QPushButton("Open")
        self.btn_open.setDefault(True)
        self.btn_list = QtWidgets.QPushButton("Refresh list")
        self.btn_folder = QtWidgets.QPushButton("Folder...")
        self.btn_folder.setToolTip("Change the recordings folder (also changes it for the measurement GUI)")
        self.folder_lbl = QtWidgets.QLabel("")
        self.folder_lbl.setStyleSheet("color:#666;")
        self.folder_lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        for w in (lab, self.pick, self.btn_open, self.btn_list, self.btn_folder):
            h.addWidget(w)
        h.addWidget(self.folder_lbl, 1)
        v.addWidget(bar)

        self.meta_lbl = QtWidgets.QLabel("")
        self.meta_lbl.setWordWrap(True)
        self.meta_lbl.setStyleSheet("color:#333; padding:2px 6px;")
        self.meta_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        v.addWidget(self.meta_lbl)

        self.offline = OfflineTab(self)
        self.offline.btn_load.setText("Browse...")
        self.offline.btn_load.setToolTip("Open a CSV from any folder")
        v.addWidget(self.offline, 1)
        self.setCentralWidget(central)

        self.btn_open.clicked.connect(self.open_selected)
        self.pick.activated.connect(lambda _: self.open_selected())
        self.btn_list.clicked.connect(self.refresh_list)
        self.btn_folder.clicked.connect(self._pick_folder)
        self.refresh_list()
        self._fit_to_screen()

    def _fit_to_screen(self):
        scr = QtWidgets.QApplication.primaryScreen()
        if scr is None:
            self.resize(1400, 900)
            return
        g = scr.availableGeometry()
        w, h = min(1500, int(g.width() * 0.95)), min(950, int(g.height() * 0.92))
        self.resize(w, h)
        self.move(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2)

    # ------------------------------------------------------------- list --
    def refresh_list(self, select: str | None = None):
        cur = select or self.pick.currentData()
        self.pick.clear()
        files = []
        if os.path.isdir(self.folder):
            for n in os.listdir(self.folder):
                p = os.path.join(self.folder, n)
                if n.lower().endswith(".csv") and os.path.isfile(p):
                    files.append((os.path.getmtime(p), os.path.getsize(p), n, p))
        files.sort(reverse=True)
        for mt, size, n, p in files:
            self.pick.addItem(f"{n}    ({time.strftime('%Y-%m-%d %H:%M', time.localtime(mt))}, "
                              f"{size / 1e6:.1f} MB)", p)
        if not files:
            self.pick.addItem("(no CSV files in this folder)", None)
        k = self.pick.findData(cur) if cur else -1
        self.pick.setCurrentIndex(max(k, 0))
        self.btn_open.setEnabled(bool(files))
        self.folder_lbl.setText(f"Folder: {self.folder}  ·  {len(files)} file(s)")
        self.folder_lbl.setToolTip(self.folder)

    def _pick_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Recordings folder", self.folder)
        if d:
            self.folder = self.store.record_folder = d
            qs = QtCore.QSettings(*QS_KEY)
            qs.setValue("record_folder", d)
            qs.sync()
            self.refresh_list()

    def open_selected(self):
        p = self.pick.currentData()
        if p:
            self.open_path(p)

    def open_path(self, p: str):
        try:
            meta, _ = read_metadata(p)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Cannot open", str(e))
            return
        self.offline.load_path(p)
        k = self.pick.findData(p)
        if k >= 0:
            self.pick.setCurrentIndex(k)
        if meta:
            keep = ("subject_id", "start_time", "neck_length", "neck_circumference", "spo2_calibration",
                    "spo2_equation", "firmware")
            txt = "  ·  ".join(f"<b>{k.replace('_', ' ')}</b>: {meta[k]}" for k in keep if k in meta)
        else:
            txt = "<i>No metadata header (recorded with an older GUI version).</i>"
        self.meta_lbl.setText(f"{os.path.basename(p)}<br>{txt}")
        self.setWindowTitle(f"BioZ data app - {os.path.basename(p)}")
