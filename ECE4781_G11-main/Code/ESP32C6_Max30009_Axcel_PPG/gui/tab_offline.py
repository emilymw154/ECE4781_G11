"""
tab_offline.py - Offline tab: load a recording CSV and try processing
methods on it by number (see offline_methods.py for the list and the reasons).

  1. "Load CSV..." and pick a channel (and optionally a time range).
  2. Click a method to see why you would use it and edit its settings.
  3. Type a pipeline, e.g. "3, 7, 14", or double-click methods to add them,
     then "Run". Each step feeds the next.
  4. "Export result" saves time + input + output (+ extra curves) to a CSV.
Grey bands = Bluetooth gaps, yellow = accelerometer-triggered recording,
red/orange = detected events, vertical lines = your marks.
"""
from __future__ import annotations

import os

import numpy as np
import pandas as pd
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

from datastore import date_time_str

import offline_methods as OM
from plots import Regions, curve, make_plot, set_curve

EXTRA_COLORS = ["#ff7f0e", "#9467bd", "#8c564b", "#e377c2"]


class OfflineTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.rec: OM.Recording | None = None
        self.params = {m.num: m.defaults() for m in OM.METHODS}
        self.result = None
        self._benchmarked = False

        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        self.btn_load = QtWidgets.QPushButton("Load CSV...")
        self.file_lbl = QtWidgets.QLabel("No file loaded")
        self.chan = QtWidgets.QComboBox()
        self.chan.setMinimumWidth(200)
        self.t_from = QtWidgets.QDoubleSpinBox()
        self.t_to = QtWidgets.QDoubleSpinBox()
        for s in (self.t_from, self.t_to):
            s.setDecimals(1)
            s.setSuffix(" min")
            s.setRange(0, 1e6)
        self.fs = QtWidgets.QDoubleSpinBox()
        self.fs.setRange(0, 1000)
        self.fs.setDecimals(2)
        self.fs.setSpecialValueText("native")
        self.fs.setSuffix(" Hz")
        self.fs.setToolTip("Resample rate for the even time grid (0 = the channel's own median rate)")
        for w in (self.btn_load, self.file_lbl):
            top.addWidget(w)
        top.addStretch(1)
        for w in (QtWidgets.QLabel("Channel"), self.chan, QtWidgets.QLabel("from"), self.t_from,
                  QtWidgets.QLabel("to"), self.t_to, QtWidgets.QLabel("grid"), self.fs):
            top.addWidget(w)
        v.addLayout(top)
        self.btn_load.clicked.connect(self._load)
        self.chan.currentIndexChanged.connect(self._update_estimates)

        split = QtWidgets.QSplitter()
        v.addWidget(split, 1)

        # left: methods
        left = QtWidgets.QWidget()
        lv = QtWidgets.QVBoxLayout(left)
        self.table = QtWidgets.QTableWidget(len(OM.METHODS), 3)
        self.table.setHorizontalHeaderLabels(["#", "Method", "~time"])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        for r, m in enumerate(OM.METHODS):
            self.table.setItem(r, 0, QtWidgets.QTableWidgetItem(str(m.num)))
            it = QtWidgets.QTableWidgetItem(m.name)
            it.setToolTip(m.why)
            self.table.setItem(r, 1, it)
            self.table.setItem(r, 2, QtWidgets.QTableWidgetItem("?"))
        self.table.itemSelectionChanged.connect(self._select)
        self.table.cellDoubleClicked.connect(self._add_to_pipeline)
        lv.addWidget(self.table, 2)
        self.why = QtWidgets.QLabel("")
        self.why.setWordWrap(True)
        lv.addWidget(self.why)
        self.form_box = QtWidgets.QGroupBox("Settings")
        self.form = QtWidgets.QFormLayout(self.form_box)
        lv.addWidget(self.form_box)
        pl = QtWidgets.QHBoxLayout()
        self.pipe = QtWidgets.QLineEdit()
        self.pipe.setPlaceholderText("Pipeline, e.g. 3, 7, 14")
        self.btn_run = QtWidgets.QPushButton("Run")
        self.btn_run.setDefault(True)
        self.pipe.returnPressed.connect(self._run)
        self.btn_run.clicked.connect(self._run)
        pl.addWidget(self.pipe, 1)
        pl.addWidget(self.btn_run)
        lv.addLayout(pl)
        self.btn_export = QtWidgets.QPushButton("Export result...")
        self.btn_export.clicked.connect(self._export)
        lv.addWidget(self.btn_export)
        self.out = QtWidgets.QPlainTextEdit()
        self.out.setReadOnly(True)
        lv.addWidget(self.out, 1)
        split.addWidget(left)

        # right: plots
        right = QtWidgets.QWidget()
        rv = QtWidgets.QVBoxLayout(right)
        self.p_in = make_plot("Input (on an even time grid)", "")
        self.c_in = curve(self.p_in, "#555", "input", 1.0)
        self.p_out = make_plot("Result", "")
        self.p_out.setXLink(self.p_in)
        self.c_out = curve(self.p_out, "#1f77b4", "output", 1.3)
        self.c_extra = [curve(self.p_out, c, None, 1.0) for c in EXTRA_COLORS]
        self.p_spec = make_plot("Spectrum", "power", clock=False)
        self.p_spec.setLabel("bottom", "frequency", units="Hz")
        self.p_spec.setLogMode(x=False, y=True)
        self.c_spec = curve(self.p_spec, "#1f77b4", "Welch PSD", 1.3)
        self.p_spec.hide()
        self.reg_in, self.reg_out = Regions(self.p_in), Regions(self.p_out)
        self.mark_lines = []
        for w in (self.p_in, self.p_out, self.p_spec):
            rv.addWidget(w)
        split.addWidget(right)
        split.setSizes([520, 900])
        self.table.selectRow(0)

    # --------------------------------------------------------------- setup --
    def showEvent(self, e):
        super().showEvent(e)
        if not self._benchmarked:
            self._benchmarked = True
            QtCore.QTimer.singleShot(100, self._benchmark)

    def _benchmark(self):
        self.out.appendPlainText("Timing each method on this computer...")
        QtWidgets.QApplication.processEvents()
        OM.benchmark()
        self._update_estimates()
        self.out.appendPlainText("Done. '~time' is for the selected channel and time range.")

    def _n_samples(self):
        if not self.rec or not self.chan.currentText():
            return 60 * 60 * 50     # one hour at 50 Hz as a reference
        t, _ = self.rec.channel(self.chan.currentText())
        fs = self.fs.value() or (1 / np.median(np.diff(t)) if len(t) > 2 else 1)
        dur = (min(t[-1] - self.rec.t0, self.t_to.value() * 60) - self.t_from.value() * 60)
        return max(1, int(dur * fs))

    def _update_estimates(self):
        n = self._n_samples()
        for r, m in enumerate(OM.METHODS):
            self.table.item(r, 2).setText(OM.fmt_time(m.est_s_per_sample * n))
        self.table.setHorizontalHeaderLabels(["#", "Method", f"~time ({n:,} samples)" if self.rec else
                                              "~time (1 h at 50 Hz)"])

    def _select(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        m = OM.METHODS[rows[0].row()]
        self.why.setText(f"<b>{m.num}. {m.name}</b><br>{m.why}")
        while self.form.rowCount():
            self.form.removeRow(0)
        for p in m.params:
            s = QtWidgets.QDoubleSpinBox()
            s.setRange(p.lo, p.hi)
            s.setSingleStep(p.step)
            s.setDecimals(p.decimals if p.step < 1 else 0)
            s.setValue(self.params[m.num][p.key])
            s.valueChanged.connect(lambda val, n=m.num, k=p.key: self.params[n].__setitem__(k, val))
            self.form.addRow(p.label, s)
        if not m.params:
            self.form.addRow(QtWidgets.QLabel("(no settings)"))

    def _add_to_pipeline(self, row, _col):
        n = OM.METHODS[row].num
        cur = self.pipe.text().strip()
        self.pipe.setText(f"{cur}, {n}" if cur else str(n))

    # ---------------------------------------------------------------- load --
    def _load(self):
        start = self.app.store.record_folder if os.path.isdir(self.app.store.record_folder) else ""
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open recording", start, "CSV (*.csv)")
        if path:
            self.load_path(path)

    def load_path(self, path):
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            self.rec = OM.Recording(path)
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.warning(self, "Load failed", str(e))
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        r = self.rec
        dur_min = (r.df["unix_time"].max() - r.t0) / 60
        self.file_lbl.setText(f"{os.path.basename(path)}: {len(r.df):,} rows, {dur_min:.1f} min, "
                              f"{len(r.gaps)} gaps, {len(r.marks)} marks")
        self.chan.blockSignals(True)
        self.chan.clear()
        self.chan.addItems(list(r.channels))
        self.chan.blockSignals(False)
        self.t_from.setValue(0)
        self.t_to.setValue(np.ceil(dur_min * 10) / 10)
        self._update_estimates()
        self.out.appendPlainText(f"Loaded {path}")

    # ----------------------------------------------------------------- run --
    def _run(self):
        if not self.rec or not self.chan.currentText():
            self.out.appendPlainText("Load a CSV first.")
            return
        try:
            nums = [int(s) for s in self.pipe.text().replace(";", ",").split(",") if s.strip()]
        except ValueError:
            self.out.appendPlainText("Pipeline must be method numbers separated by commas.")
            return
        bad = [n for n in nums if n not in OM.BY_NUM]
        if bad or not nums:
            self.out.appendPlainText(f"Unknown method number(s): {bad}" if bad else "Type at least one method number.")
            return
        name = self.chan.currentText()
        t, x, fs = OM.prepare(self.rec, name, self.fs.value() or None)
        a, b = self.rec.t0 + self.t_from.value() * 60, self.rec.t0 + self.t_to.value() * 60
        m = (t >= a) & (t <= b)
        t, x = t[m], x[m]
        if len(t) < 10:
            self.out.appendPlainText("Too few samples in that time range.")
            return
        ctx = OM.Ctx(self.rec, t)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res, steps = OM.run_pipeline(nums, x, fs, ctx, self.params)
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            self.out.appendPlainText(f"Error: {e}")
            return
        QtWidgets.QApplication.restoreOverrideCursor()
        self.out.appendPlainText(f"\n{name}: {len(x):,} samples at {fs:.2f} Hz")
        for n, r, sec in steps:
            self.out.appendPlainText(f"  {n}. {OM.BY_NUM[n].name}: {sec:.2f} s" + (f" - {r.text}" if r.text else ""))
        final_y = next((r.y for _, r, _ in reversed(steps) if r.y is not None), None)
        self.result = (name, t, x, final_y, res)
        self._plot(name, t, x, final_y, res)

    def _plot(self, name, t, x, y, res):
        self.p_in.setTitle(f"Input: {name}")
        set_curve(self.c_in, t, x)
        if y is not None:
            set_curve(self.c_out, t, y)
        else:
            self.c_out.setData([], [])
        for c in self.c_extra:
            c.setData([], [])
        leg = self.p_out.plotItem.legend
        leg.clear()
        leg.addItem(self.c_out, "output")
        for c, (lbl, arr) in zip(self.c_extra, res.extra.items()):
            set_curve(c, t, arr)
            leg.addItem(c, lbl)
        if res.spectrum is not None:
            f, p = res.spectrum
            self.c_spec.setData(f[1:], p[1:])
            self.p_spec.show()
        else:
            self.p_spec.hide()
        spans = [(s, e, "gap") for s, e, _ in self.rec.gaps] + [(s, e, "triggered") for s, e in self.rec.triggered]
        self.reg_in.set(spans)
        self.reg_out.set(spans + list(res.events))
        for ln in self.mark_lines:
            self.p_in.removeItem(ln)
        self.mark_lines = []
        for tm, txt in self.rec.marks:
            ln = pg.InfiniteLine(tm, angle=90, pen=pg.mkPen("#444", style=QtCore.Qt.DotLine), label=txt,
                                 labelOpts=dict(position=0.9, color="#444"))
            self.p_in.addItem(ln)
            self.mark_lines.append(ln)
        self.p_in.setXRange(t[0], t[-1], padding=0.01)

    def _export(self):
        if not self.result:
            self.out.appendPlainText("Run a pipeline first.")
            return
        name, t, x, y, res = self.result
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export result", "processed.csv", "CSV (*.csv)")
        if not path:
            return
        dts = [date_time_str(v) for v in t]
        d = {"date": [a for a, _ in dts], "time": [b for _, b in dts], "input": x}
        if y is not None:
            d["output"] = y
        d.update({k: v for k, v in res.extra.items()})
        pd.DataFrame(d).to_csv(path, index=False, float_format="%.6g")
        if res.events:
            ev = [(*date_time_str(a), date_time_str(b)[1], round(b - a, 1), k) for a, b, k in res.events]
            pd.DataFrame(ev, columns=["date", "start_time", "end_time", "duration_s", "kind"]).to_csv(
                os.path.splitext(path)[0] + "_events.csv", index=False)
        self.out.appendPlainText(f"Exported {path}")
