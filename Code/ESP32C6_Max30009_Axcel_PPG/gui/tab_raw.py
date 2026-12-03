"""
tab_raw.py - Raw tab: exactly what the sensors sent, before any calibration
or filtering. Use it to check wiring and signal quality.
  Accelerometer   x, y, z in milli-g (1000 mg = 1 g = gravity)
  BioZ            I and Q in ADC counts (I = in-phase part, Q = quadrature,
                  i.e. 90 degrees shifted, part of the demodulated voltage)
  PPG             separate raw red and infrared light counts, plus preliminary
                  HR and SpO2 estimates derived from the MAX30102
  Motion          device motion RMS with the threshold line
Lines break where data is missing (Bluetooth gaps); grey bands mark gaps.
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from equations import beside
from plots import (C, PauseHistory, Regions, SweepMarks, curve, in_window, make_plot, pause_box, set_curve,
                   window_combo)


class RawTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.store = app.store
        outer = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Window:"))
        self.win = window_combo(30)
        top.addWidget(self.win)
        self.pause = pause_box(self.store.KEEP_S)
        self.hist = PauseHistory(self.pause, self.win)
        top.addWidget(self.pause)
        top.addStretch(1)
        outer.addLayout(top)

        # Two columns in a splitter, like the Computed tab: every plot is always
        # on screen and they share the window height, so resizing the window
        # (or a short laptop screen) shrinks the plots instead of scrolling.
        # Drag the divider to give one column more room.
        split = QtWidgets.QSplitter()
        outer.addWidget(split, 1)

        self.p_acc = make_plot("Accelerometer X / Y / Z", "acceleration", "mg")
        self.c_ax = curve(self.p_acc, C["x"], "x")
        self.c_ay = curve(self.p_acc, C["y"], "y")
        self.c_az = curve(self.p_acc, C["z"], "z")
        self.p_bz = make_plot("BioZ raw — in-phase (I)", "ADC counts")
        self.c_i = curve(self.p_bz, C["i"], "I")
        self.p_bq = make_plot("BioZ raw — quadrature (Q)", "ADC counts")
        self.c_q = curve(self.p_bq, C["q"], "Q")
        self.p_red = make_plot("PPG red LED — raw MAX30102 counts", "ADC counts")
        self.c_red = curve(self.p_red, C["red"], "red")
        self.p_ir = make_plot("PPG infrared LED — raw MAX30102 counts", "ADC counts")
        self.c_ir = curve(self.p_ir, C["ir"], "IR")
        self.p_vitals = make_plot("PPG-derived estimates — uncalibrated", "value")
        self.c_hr = curve(self.p_vitals, C["hr"], "HR (bpm)", symbol="o")
        self.c_spo2 = curve(self.p_vitals, C["spo2"], "SpO2 (%)", symbol="s")
        self.p_mo = make_plot("Motion RMS and threshold", "RMS", "mg")
        self.c_mo = curve(self.p_mo, C["motion"], "motion RMS")
        self.c_thr = curve(self.p_mo, C["thr"], "threshold")

        columns = ([self.p_acc, self.p_bz, self.p_bq, self.p_mo],     # motion + BioZ
                   [self.p_red, self.p_ir, self.p_vitals])            # PPG
        for plots in columns:
            col = QtWidgets.QWidget()
            lay = QtWidgets.QVBoxLayout(col)
            lay.setContentsMargins(0, 0, 0, 0)
            eq_key = {id(self.p_vitals): "raw_vitals", id(self.p_mo): "raw_motion"}
            for plot in plots:
                plot.setMinimumHeight(100)
                key = eq_key.get(id(plot))
                lay.addWidget(beside(plot, key) if key else plot, 1)
            split.addWidget(col)
        split.setSizes([600, 600])

        self.plots = [p for plots in columns for p in plots]
        for plot in self.plots:
            if plot is not self.p_acc:
                plot.setXLink(self.p_acc)

        self.gap_regions = [Regions(p) for p in self.plots]
        self.sweep_marks = [SweepMarks(self.p_bz), SweepMarks(self.p_bq)]   # shaded sweep gaps on I and Q
        self._n_gaps = -1

    def refresh(self):
        st = self.store
        now = st.last_data_unix or time.time()
        redraw, since, follow = self.hist.span(now)
        if not redraw:
            return
        t, x, y, z = st.accel.cols("t", "x", "y", "z", since=since)
        for c, v in ((self.c_ax, x), (self.c_ay, y), (self.c_az, z)):
            set_curve(c, t, v)
        tb, i, q = st.bioz.cols("t", "i", "q", since=since)
        set_curve(self.c_i, tb, i)
        set_curve(self.c_q, tb, q)
        for m in self.sweep_marks:
            m.update(st, st.info.primary_idx if st.info else 1)
        tp, red, ir = st.ppg.cols("t", "red", "ir", since=since)
        if len(tp):          # raw MAX30102
            set_curve(self.c_red, tp, red)
            set_curve(self.c_ir, tp, ir)
            self.p_red.setTitle("PPG red LED (raw MAX30102 counts)")
            self.p_ir.setTitle("PPG infrared LED (raw MAX30102 counts)")
        else:
            self.c_red.setData([], [])
            self.c_ir.setData([], [])
            self.p_red.setTitle("PPG red LED (no raw samples)")
            self.p_ir.setTitle("PPG infrared LED (no raw samples)")
        vt = np.array(st.vitals_t, float)
        m = in_window(vt, since)
        set_curve(self.c_hr, vt[m], np.array(st.hr, float)[m], max_gap_s=30)
        set_curve(self.c_spo2, vt[m], np.array(st.spo2, float)[m], max_gap_s=30)
        name = getattr(st, "spo2_cal_name", "")
        title = ("PPG-derived estimates — uncalibrated" if not name or name.startswith(("Uncalibrated", "No calibration"))
                 else f"PPG-derived estimates — SpO₂ calibration: {name}")
        if title != getattr(self, "_vit_title", None):
            self._vit_title = title
            self.p_vitals.setTitle(title)
        tm, rms, thr = st.motion.cols("t", "rms", "thr", since=since)
        set_curve(self.c_mo, tm, rms, 3)
        set_curve(self.c_thr, tm, thr, 3)
        if follow:
            self.p_acc.setXRange(since, now, padding=0)
        if len(st.gaps) != self._n_gaps:
            self._n_gaps = len(st.gaps)
            for r in self.gap_regions:
                r.set([(s, e, "gap") for s, e in st.gaps])
