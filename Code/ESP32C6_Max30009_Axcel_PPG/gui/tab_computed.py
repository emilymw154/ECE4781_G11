"""
tab_computed.py - Computed tab: calibrated impedance and the derived signals.

Left: calibrated resistance R, reactance X, and impedance magnitude |Z| with
phase at the streaming frequency (Ohm, after the datasheet calibration),
breathing rate and sleep position.
Right: the latest multi-frequency sweep (bioimpedance spectroscopy, BIS:
measuring impedance at several frequencies to separate fluid inside and
outside cells), shown as R and -X versus frequency and as a Nyquist plot
(-X against R; tissue traces an arc, the Cole model), plus the ECW index
trend from each sweep.
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from equations import beside
from plots import (C, POSTURE_COLORS, PauseHistory, SweepMarks, curve, in_window, make_plot, pause_box, set_curve,
                   window_combo, with_gaps)

POSTURE_Y = {"Inverted": 5, "Upright": 4, "Supine": 3, "Prone": 2, "Right side": 1, "Left side": 0, "Unknown": -1}


class ComputedTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.store = app.store
        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Window:"))
        self.win = window_combo(120)
        top.addWidget(self.win)
        self.pause = pause_box(self.store.KEEP_S)
        self.hist = PauseHistory(self.pause, self.win)
        top.addWidget(self.pause)
        self.cal_lbl = QtWidgets.QLabel("")
        self.cal_lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        top.addWidget(self.cal_lbl, 1)
        v.addLayout(top)

        split = QtWidgets.QSplitter()
        v.addWidget(split, 1)
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        self.p_r = make_plot("Resistance R (calibrated)", "R", "Ohm")
        self.c_r = curve(self.p_r, C["r"], "R")
        self.p_x = make_plot("Reactance X (calibrated)", "X", "Ohm")
        self.c_x = curve(self.p_x, C["xr"], "X")
        self.p_z = make_plot("Impedance magnitude |Z| and phase (calibrated)", "|Z|", "Ohm")
        self.c_z = curve(self.p_z, C["mag"], "|Z|")
        # phase on its own right-hand axis (degrees)
        self.p_z.showAxis("right")
        self.p_z.getAxis("right").setLabel("phase (deg)")
        self._ph_vb = pg.ViewBox()
        self.p_z.scene().addItem(self._ph_vb)
        self.p_z.getAxis("right").linkToView(self._ph_vb)
        self._ph_vb.setXLink(self.p_z.getPlotItem())
        self.c_ph = pg.PlotCurveItem(pen=pg.mkPen(C["ph"], width=1.0, style=QtCore.Qt.DashLine), connect="finite")
        self._ph_vb.addItem(self.c_ph)
        # sweeps: shaded stream gaps on R, X and |Z|; star = the sweep's 50 kHz |Z|
        self.sweep_marks = [SweepMarks(self.p_r, key="r"), SweepMarks(self.p_x),
                            SweepMarks(self.p_z, key="mag")]
        self.p_z.getPlotItem().legend.addItem(self.c_ph, "phase (right axis)")
        self.p_z.getPlotItem().vb.sigResized.connect(
            lambda *_: self._ph_vb.setGeometry(self.p_z.getPlotItem().vb.sceneBoundingRect()))
        self.p_br = make_plot("Breathing rate", "breaths/min")
        self.c_br = curve(self.p_br, C["resp"], "rate", symbol="o")
        self.p_po = make_plot("Sleep position", "")
        self.c_po = self.p_po.plot([], [], pen=pg.mkPen("#444", width=2), stepMode="center")
        self.c_po.setClipToView(False)        # step curves need every edge; posture is a short list anyway
        self.c_po.setDownsampling(ds=1, auto=False)
        ax = self.p_po.getAxis("left")
        ax.setTicks([[(y, k) for k, y in POSTURE_Y.items() if y >= 0]])
        self.p_po.setYRange(-0.5, 5.5)
        for p in (self.p_x, self.p_z, self.p_br, self.p_po):
            p.setXLink(self.p_r)
        for p, key in ((self.p_r, "computed_r"), (self.p_x, "computed_x"), (self.p_z, "computed_z"),
                       (self.p_br, "computed_br"),
                       (self.p_po, "computed_posture")):
            lv.addWidget(beside(p, key))
        split.addWidget(left)

        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        self.p_sp = make_plot("Latest sweep: R and -X vs frequency", "Ohm", clock=False)
        self.p_sp.setLabel("bottom", "frequency (kHz)")
        self.p_sp.setLogMode(x=True, y=False)
        # fixed decade ticks; pyqtgraph's automatic log ticks overlap on a narrow plot
        self.p_sp.getAxis("bottom").setTicks(
            [[(np.log10(k), str(k)) for k in (5, 10, 20, 50, 100, 200)], []])
        self.c_sr = curve(self.p_sp, C["r"], "R", 2, symbol="o")
        self.c_sx = curve(self.p_sp, C["xr"], "-X", 2, symbol="s")
        self.p_ny = make_plot("Nyquist plot (last 10 sweeps, newest dark)", "-X (Ohm)", clock=False)
        self.p_ny.setLabel("bottom", "R", units="Ohm")
        self.ny_curves = []
        self.p_ecw = make_plot("ECW index per sweep (R 200 kHz / R 5 kHz)", "")
        self.c_ecw = curve(self.p_ecw, C["ecw"], "ECW index", 1.5, symbol="o")
        self.table = QtWidgets.QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["f (kHz)", "R (Ohm)", "X (Ohm)", "|Z| (Ohm)", "phase (deg)"])
        self.table.verticalHeader().setDefaultSectionSize(22)
        self.table.setMinimumHeight(135)       # header + 4 frequency rows without scrolling
        self.table.setMaximumHeight(160)
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Stretch)
        for w, key in ((self.p_sp, "computed_sweep"), (self.p_ny, "computed_nyquist"),
                       (self.p_ecw, "computed_ecw"), (self.table, None)):
            rv.addWidget(beside(w, key) if key else w)
        split.addWidget(right)
        split.setSizes([700, 500])
        self.store.sweep_done.connect(self.on_sweep)

    def on_sweep(self, sw):
        pts = [sw["points"][k] for k in sorted(sw["points"])]
        f = np.array([p["f"] for p in pts])
        r = np.array([p["r"] for p in pts])
        x = np.array([p["x"] for p in pts])
        self.c_sr.setData(f / 1000, r)
        self.c_sx.setData(f / 1000, -x)
        self.table.setRowCount(len(pts))
        for k, p in enumerate(pts):
            for j, val in enumerate((p["f"] / 1000, p["r"], p["x"], p["mag"], p["ph"])):
                self.table.setItem(k, j, QtWidgets.QTableWidgetItem(f"{val:.3f}"))
        # Nyquist history
        hist = self.store.sweeps[-10:]
        for c in self.ny_curves:
            self.p_ny.removeItem(c)
        self.ny_curves = []
        for k, s in enumerate(hist):
            pp = [s["points"][i] for i in sorted(s["points"])]
            shade = int(220 - 200 * (k + 1) / len(hist))
            c = self.p_ny.plot([p["r"] for p in pp], [-p["x"] for p in pp],
                               pen=pg.mkPen((shade, shade, 255 if k == len(hist) - 1 else shade), width=1.5),
                               symbol="o", symbolSize=5, symbolBrush=(shade, shade, shade))
            self.ny_curves.append(c)
        st = self.store
        if st.ecw_t:
            self.c_ecw.setData(np.array(st.ecw_t), np.array(st.ecw_idx))

    def refresh(self):
        st = self.store
        now = st.last_data_unix or time.time()
        redraw, since, follow = self.hist.span(now)
        if not redraw:
            return
        tb, rr, xx, mag, ph = st.bioz.cols("t", "r", "x", "mag", "ph", since=since)
        set_curve(self.c_r, tb, rr)
        set_curve(self.c_x, tb, xx)
        set_curve(self.c_z, tb, mag)
        t2, ph2 = with_gaps(tb, ph)
        self.c_ph.setData(t2, ph2, connect="finite")
        bt = np.array(st.br_t, float)
        m = in_window(bt, since)
        set_curve(self.c_br, bt[m], np.array(st.br_val, float)[m], max_gap_s=5)
        if st.posture_t:
            pt = np.array(st.posture_t + [now])
            py = np.array([POSTURE_Y.get(p, -1) for p in st.posture_lbl], float)
            self.c_po.setData(pt, py)
        if follow:
            self.p_r.setXRange(since, now, padding=0)
        for m in self.sweep_marks:
            m.update(st, st.info.primary_idx if st.info else 1)
        cal = [c for c in st.cal.values()]
        if cal:
            ok = sum(c.ok for c in cal)
            self.cal_lbl.setText(f"Calibration: {ok}/{len(cal)} frequencies valid (on-chip "
                                 f"{cal[0].rcal_ohm:.1f} Ohm reference)")
        else:
            self.cal_lbl.setText("Calibration: none received yet (values shown uncalibrated)")
