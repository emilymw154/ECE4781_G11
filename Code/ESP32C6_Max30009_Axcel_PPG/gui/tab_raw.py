"""
tab_raw.py - Raw tab: exactly what the sensors sent, before any calibration
or filtering. Use it to check wiring and signal quality.
  Accelerometer   x, y, z in milli-g (1000 mg = 1 g = gravity)
  BioZ            I and Q in ADC counts (I = in-phase part, Q = quadrature,
                  i.e. 90 degrees shifted, part of the demodulated voltage)
  PPG             SEN0344: heart rate and SpO2 numbers; bare MAX30102:
                  red and infrared light counts
  Motion          device motion RMS with the threshold line
Lines break where data is missing (Bluetooth gaps); grey bands mark gaps.
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from plots import C, Regions, curve, make_plot, set_curve, window_combo


class RawTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.store = app.store
        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Window:"))
        self.win = window_combo(30)
        top.addWidget(self.win)
        self.pause = QtWidgets.QCheckBox("Pause (zoom and pan freely)")
        top.addWidget(self.pause)
        top.addStretch(1)
        v.addLayout(top)

        self.p_acc = make_plot("Accelerometer", "acceleration", "mg")
        self.c_ax = curve(self.p_acc, C["x"], "x")
        self.c_ay = curve(self.p_acc, C["y"], "y")
        self.c_az = curve(self.p_acc, C["z"], "z")
        self.p_bz = make_plot("BioZ raw (primary frequency)", "ADC counts")
        self.c_i = curve(self.p_bz, C["i"], "I")
        self.p_bq = make_plot("", "ADC counts")
        self.c_q = curve(self.p_bq, C["q"], "Q")
        self.p_ppg = make_plot("PPG", "")
        self.c_hr = curve(self.p_ppg, C["hr"], "HR (bpm)", symbol="o")
        self.c_spo2 = curve(self.p_ppg, C["spo2"], "SpO2 (%)", symbol="s")
        self.c_red = curve(self.p_ppg, C["red"], "red")
        self.c_ir = curve(self.p_ppg, C["ir"], "IR")
        self.p_mo = make_plot("Motion", "RMS", "mg")
        self.c_mo = curve(self.p_mo, C["motion"], "motion RMS")
        self.c_thr = curve(self.p_mo, C["thr"], "threshold")
        self.plots = [self.p_acc, self.p_bz, self.p_bq, self.p_ppg, self.p_mo]
        self.gap_regions = []
        for p in self.plots:
            v.addWidget(p)
            if p is not self.p_acc:
                p.setXLink(self.p_acc)
            self.gap_regions.append(Regions(p))
        self._n_gaps = -1

    def refresh(self):
        if self.pause.isChecked():
            return
        st = self.store
        now = st.last_data_unix or time.time()
        since = now - self.win.currentData()
        a = st.accel
        t = a.arr("t", since)
        for c, k in ((self.c_ax, "x"), (self.c_ay, "y"), (self.c_az, "z")):
            set_curve(c, t, a.arr(k, since))
        b = st.bioz
        tb = b.arr("t", since)
        set_curve(self.c_i, tb, b.arr("i", since))
        set_curve(self.c_q, tb, b.arr("q", since))
        tp = st.ppg.arr("t", since)
        if len(tp):          # raw MAX30102
            set_curve(self.c_red, tp, st.ppg.arr("red", since))
            set_curve(self.c_ir, tp, st.ppg.arr("ir", since))
            self.p_ppg.setTitle("PPG raw (MAX30102)")
        else:
            vt = np.array(st.vitals_t)
            m = vt >= since
            set_curve(self.c_hr, vt[m], np.array(st.hr, float)[m], max_gap_s=30)
            set_curve(self.c_spo2, vt[m], np.array(st.spo2, float)[m], max_gap_s=30)
            self.p_ppg.setTitle("PPG (SEN0344 heart rate and SpO2)")
        tm = st.motion.arr("t", since)
        set_curve(self.c_mo, tm, st.motion.arr("rms", since), 3)
        set_curve(self.c_thr, tm, st.motion.arr("thr", since), 3)
        self.p_acc.setXRange(since, now, padding=0)
        if len(st.gaps) != self._n_gaps:
            self._n_gaps = len(st.gaps)
            for r in self.gap_regions:
                r.set([(s, e, "gap") for s, e in st.gaps])
