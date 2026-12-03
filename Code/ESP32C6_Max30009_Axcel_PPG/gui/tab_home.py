"""
tab_home.py - Home tab: recording controls and two live plots.

  Recording   Start recording opens a new CSV and writes every row as it
              arrives (no separate save step). Stop closes it and asks for a
              name; the file becomes BioZ_<name>_<start time>.csv.
  Plots       live BioZ resistance R at the streaming frequency (calibrated,
              Ohm) and live heart rate from the PPG. Sweeps show live: the
              stream gap is shaded and labelled "sweep N", a star marks the
              sweep's 50 kHz R on the trace, and the "Latest sweep" panel on
              the right plots |Z| and phase vs frequency (older sweeps faded).

The readout boxes, status lights and settings are in the top bar and the
left sidebar, so they stay visible on every tab.
"""
from __future__ import annotations

import os
import time

import numpy as np
from PyQt5 import QtCore, QtWidgets

from equations import beside
from plots import (C, LatestSweepPanel, PauseHistory, SweepMarks, curve, in_window, label, make_plot, pause_box,
                   set_curve, window_combo)


class HomeTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.store = app.store
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        # ----------------------------------------------------- recording --
        rec = QtWidgets.QFrame()
        rec.setFrameShape(QtWidgets.QFrame.StyledPanel)
        h = QtWidgets.QHBoxLayout(rec)
        h.setContentsMargins(6, 2, 6, 2)
        self.btn_rec = QtWidgets.QPushButton("●  Start recording")
        self.btn_rec.setToolTip("Opens a new CSV in the recordings folder and writes every row as it arrives. "
                                "There is no separate save step.")
        self.btn_stop = QtWidgets.QPushButton("■  Stop recording")
        self.btn_stop.setToolTip("Closes the CSV and asks for a name: BioZ_<name>_<start time>.csv")
        self.btn_folder = QtWidgets.QPushButton("Folder...")
        self.btn_folder.setToolTip("Where recordings are saved. The data app lists the CSVs in this folder.")
        self.rec_lbl = QtWidgets.QLabel("Not recording")
        self.rec_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.rec_lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        h.addWidget(label("Recording", bold=True))
        h.addWidget(self.btn_rec)
        h.addWidget(self.btn_stop)
        h.addWidget(self.rec_lbl, 1)
        h.addWidget(self.btn_folder)
        root.addWidget(rec)
        self.btn_rec.clicked.connect(self._start)
        self.btn_stop.clicked.connect(lambda: self.stop_and_name(True))
        self.btn_folder.clicked.connect(self._pick_folder)
        self.store.recording_changed.connect(self._rec_changed)
        self._rec_changed("")

        # --------------------------------------------------------- plots --
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Window:"))
        self.win = window_combo(60)
        top.addWidget(self.win)
        self.pause = pause_box(self.store.KEEP_S)
        self.hist = PauseHistory(self.pause, self.win)
        top.addWidget(self.pause)
        top.addStretch(1)
        root.addLayout(top)

        self.p_bz = make_plot("Live BioZ: resistance R (calibrated)", "R", "Ohm")
        self.c_bz = curve(self.p_bz, C["r"], "R")
        self.p_hr = make_plot("Live heart rate (PPG)", "beats/min")
        self.c_hr = curve(self.p_hr, C["hr"], "HR", 1.5, symbol="o")
        self.p_hr.setXLink(self.p_bz)
        for p in (self.p_bz, self.p_hr):
            p.setMinimumHeight(110)
        # Sweeps: shaded stream gap + "sweep N" label + a star at the sweep's
        # 50 kHz R on the live trace; the panel on the right shows the whole
        # sweep (|Z| and phase vs frequency).
        self.sweep_marks = SweepMarks(self.p_bz, key="r")
        self.sweep_panel = LatestSweepPanel(self.store)
        self.sweep_panel.setMinimumWidth(260)
        self.sweep_panel.setMaximumWidth(360)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(beside(self.p_bz, "home_bioz"), 1)
        row.addWidget(self.sweep_panel)
        root.addLayout(row, 1)
        root.addWidget(beside(self.p_hr, "home_hr"), 1)

    # ------------------------------------------------------- recording --
    def _start(self):
        if not self.store.log.active:
            self.store.start_recording()

    def stop_and_name(self, ask=True):
        """Stop recording, ask for a name, rename the file. Returns the path."""
        if not self.store.log.active:
            return ""
        name = self.store.subject_id or ""
        if ask:
            text, ok = QtWidgets.QInputDialog.getText(
                self, "Name this recording",
                "Name for the file (saved as BioZ_<name>_<start time>.csv).\n"
                "Cancel keeps the name BioZ_recording_<start time>.csv.", text=name)
            name = text if ok else ""
        path = self.store.stop_recording(name)
        if path:
            self.app.log(f"Recording saved: {path}")
        return path

    def _pick_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Recordings folder", self.store.record_folder)
        if d:
            self.app.set_record_folder(d)

    def _rec_changed(self, path):
        on = bool(path)
        self.btn_rec.setEnabled(not on)
        self.btn_stop.setEnabled(on)
        self.rec_lbl.setText(f"Recording to {os.path.basename(path)} (written live)" if on else "Not recording")
        self.rec_lbl.setStyleSheet("color:#d62728; font-weight:bold;" if on else "color:#555;")
        self.rec_lbl.setToolTip(path)
        if on:
            self.app.log(f"Recording to {path}")

    # --------------------------------------------------------- refresh --
    def refresh(self):
        st = self.store
        now = st.last_data_unix or time.time()
        redraw, since, follow = self.hist.span(now)
        if not redraw:
            return
        tb, rr = st.bioz.cols("t", "r", since=since)
        set_curve(self.c_bz, tb, rr)
        vt = np.array(st.vitals_t, float)
        m = in_window(vt, since)
        set_curve(self.c_hr, vt[m], np.array(st.hr, float)[m], max_gap_s=30)
        if follow:
            self.p_bz.setXRange(since, now, padding=0)
        info = st.info
        self.sweep_marks.update(st, info.primary_idx if info else 1)
        f = info.freqs_hz[info.primary_idx] if info and len(info.freqs_hz) > info.primary_idx else None
        title = (f"Live BioZ: resistance R at {f / 1000:.0f} kHz (calibrated)" if f
                 else "Live BioZ: resistance R (calibrated)")
        if title != getattr(self, "_bz_title", None):
            self._bz_title = title
            self.p_bz.setTitle(title, size="10pt")
