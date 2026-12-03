"""
spo2_run.py - "Run SpO2 calibration" panel (sidebar, SpO2 calibration group).

Press Run and sit still for 60 s with the sensor in place. The panel then
cuts the raw red/IR light into 10 s windows (2 s apart), checks each window's
signal quality, and fits only the OFFSET of the selected base curve:

    A_new = A_base + ( reference - mean_i SpO2_base(R_i) )

so the mean SpO2 over the good windows equals the reference. The reference
is the optional finger-oximeter reading typed in the box, or 97 % (a typical
resting value for healthy adults) when the box is blank. The curve's shape
(B and C) is kept. The result is saved into the SpO2 dropdown and selected.

A window is rejected for (processing.ppg_window_reject_reason):
  motion            movement RMS above CAL_MOTION_MG, or an implausibly big pulse
  no skin contact   IR light level below CAL_MIN_DC
  saturated         IR light level near the 18-bit ADC full scale
  low perfusion     perfusion index (IR pulse std / IR mean) below CAL_MIN_PI_PCT
  no clear heartbeat  no clean 40-180 beats/min peak in the spectrum
  red/IR disagree   red and IR pulses not correlated (not the same heartbeat)
"""
from __future__ import annotations

import time
from collections import Counter

import numpy as np
from PyQt5 import QtCore, QtGui, QtWidgets

import processing as P
import spo2_cal

RUN_S = 60
DEFAULT_REF = 97.0


def evaluate_windows(store, t0: float, t1: float):
    """Quality-check every 10 s window between t0 and t1 (unix seconds).
    Returns a list of dicts: window end time, quality numbers, motion, reason."""
    t = store.ppg.arr("t", since=t0, until=t1)
    if len(t) < 50:
        return []
    red, ir = store.ppg.arr("red", since=t0, until=t1), store.ppg.arr("ir", since=t0, until=t1)
    fs = 1.0 / np.median(np.diff(t))
    mt, mrms = store.motion.arr("t", since=t0, until=t1), store.motion.arr("rms", since=t0, until=t1)
    at = store.accel.arr("t", since=t0 - 5, until=t1)
    arms = np.array([])
    if len(at) > 20:
        afs = 1.0 / np.median(np.diff(at))
        arms = P.motion_rms(*(store.accel.arr(k, since=t0 - 5, until=t1) for k in "xyz"), afs)
    out = []
    for te in np.arange(t0 + P.CAL_WIN_S, t1 + 1e-6, P.CAL_STEP_S):
        m = (t > te - P.CAL_WIN_S) & (t <= te)
        w = P.ppg_window_quality(red[m], ir[m], fs)
        mm = (mt > te - P.CAL_WIN_S) & (mt <= te)
        am = (at > te - P.CAL_WIN_S) & (at <= te)
        motion = float(np.nanmax(mrms[mm])) if mm.any() else (
            float(np.nanmax(arms[am])) if len(arms) and am.any() else float("nan"))
        w.update(t=float(te), motion=motion, reason=P.ppg_window_reject_reason(w, motion))
        out.append(w)
    return out


def fit_from_windows(wins, ref: float, base: spo2_cal.SpO2Cal):
    """(result dict, error text). Needs CAL_MIN_GOOD good windows and at least half good."""
    good = [w for w in wins if not w["reason"]]
    bad = Counter(w["reason"] for w in wins if w["reason"])
    why = ", ".join(f"{k} {v}" for k, v in bad.most_common())
    if len(good) < P.CAL_MIN_GOOD or len(good) < 0.5 * max(len(wins), 1):
        return None, (f"Only {len(good)} of {len(wins)} windows passed the quality checks "
                      f"(need {P.CAL_MIN_GOOD} and at least half). Rejected: {why or 'none'}.")
    r = np.array([w["r"] for w in good])
    a_new, kept, d = P.spo2_offset_fit(r, ref, base.a, base.b, base.c)
    med = float(np.median(kept))
    spread = float(1.4826 * np.median(np.abs(kept - med)) / med) if med else float("nan")
    return dict(a=a_new, offset=d, n=len(kept), n_total=len(wins), r_med=med, spread=spread,
                r_lo=float(kept.min()), r_hi=float(kept.max()), rejected=why,
                pi_med=float(np.median([w["pi"] for w in good])),
                hr_med=float(np.median([w["hr"] for w in good]))), ""


class SpO2CalPanel(QtWidgets.QWidget):
    def __init__(self, sidebar):
        super().__init__()
        self.sb = sidebar
        self.store = sidebar.store
        lay = QtWidgets.QFormLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setVerticalSpacing(3)
        lay.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)
        self.ref = QtWidgets.QLineEdit()
        self.ref.setPlaceholderText(f"blank = {DEFAULT_REF:g} %")
        v = QtGui.QDoubleValidator(70.0, 100.0, 1, self.ref)
        v.setNotation(QtGui.QDoubleValidator.StandardNotation)
        self.ref.setValidator(v)
        self.ref.setToolTip("Optional: SpO2 from a reference finger oximeter, read during the 60 s. "
                            f"Blank uses {DEFAULT_REF:g} %, a typical resting value for healthy adults.")
        lay.addRow("Reference SpO₂", self.ref)
        self.btn = QtWidgets.QPushButton(f"Run SpO₂ calibration ({RUN_S} s)")
        self.btn.setToolTip(
            f"Sit still for {RUN_S} s with the PPG sensor in place. Keeps the SELECTED curve's shape and "
            "shifts it so the mean SpO2 over the good 10 s windows equals the reference. Windows with "
            "motion, low perfusion, no clear heartbeat or bad contact are rejected. The result is saved "
            "into the dropdown above and selected.")
        self.btn.clicked.connect(self._toggle)
        lay.addRow(self.btn)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, RUN_S)
        self.bar.setTextVisible(True)
        self.bar.setFormat("%v / %m s")
        self.bar.setVisible(False)
        lay.addRow(self.bar)
        self.lbl = QtWidgets.QLabel("")
        self.lbl.setWordWrap(True)
        self.lbl.setStyleSheet("color:#555; font-size:8pt;")
        lay.addRow(self.lbl)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.t0 = None
        self.base: spo2_cal.SpO2Cal | None = None

    # ----------------------------------------------------------------------
    def running(self):
        return self.t0 is not None

    def _now(self):
        return self.store.last_data_unix

    def _toggle(self):
        if self.running():
            self._stop("Cancelled.")
            return
        now = self._now()
        tp = self.store.ppg.arr("t", since=(now or 0) - 3)
        if now is None or len(tp) < 50 or time.time() - now > 5:
            QtWidgets.QMessageBox.warning(
                self, "No raw PPG", "No raw red/IR light is arriving. Connect to the device (firmware "
                "built with USE_MAX30102_RAW) and check the Raw tab, then try again.")
            return
        k = self.sb.spo2_cal.currentIndex()
        self.base = self.sb.cals[k] if 0 <= k < len(self.sb.cals) else spo2_cal.BUILTIN
        self.t0 = now
        self.ref.setEnabled(False)
        self.sb.spo2_cal.setEnabled(False)
        self.btn.setText("Cancel calibration")
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.lbl.setText(f"Recording... sit still. Base curve: {self.base.name}")
        self.sb.app.log(f"SpO2 calibration started ({RUN_S} s, base '{self.base.name}', "
                        f"reference {self._ref_text()})")
        self.timer.start()

    def _ref(self):
        txt = self.ref.text().strip().replace(",", ".")
        try:
            v = float(txt)
            return v if 70 <= v <= 100 else DEFAULT_REF, 70 <= v <= 100
        except ValueError:
            return DEFAULT_REF, False

    def _ref_text(self):
        v, given = self._ref()
        return f"{v:g} %" + ("" if given else " (assumed)")

    def _stop(self, msg):
        self.timer.stop()
        self.t0 = None
        self.ref.setEnabled(True)
        self.sb.spo2_cal.setEnabled(True)
        self.btn.setText(f"Run SpO₂ calibration ({RUN_S} s)")
        self.bar.setVisible(False)
        self.lbl.setText(msg)

    def _tick(self):
        now = self._now()
        if now is None or time.time() - now > 5:
            self._stop("Stopped: data stopped arriving (link lost?). Run it again.")
            return
        el = now - self.t0
        self.bar.setValue(int(min(el, RUN_S)))
        if el >= P.CAL_WIN_S:      # live feedback on the newest window
            w = evaluate_windows(self.store, now - P.CAL_WIN_S - 0.01, now)
            if w:
                w = w[-1]
                self.lbl.setText(f"Last 10 s: {'OK' if not w['reason'] else w['reason']}; R {w['r']:.2f}, "
                                 f"perfusion {w['pi']:.3f} %, HR {w['hr']:.0f}")
        if el >= RUN_S:
            t0 = self.t0
            self._stop("")
            self._finish(t0, now)

    def _finish(self, t0, t1):
        base = self.base
        ref, given = self._ref()
        wins = evaluate_windows(self.store, t0, t1)
        res, err = fit_from_windows(wins, ref, base)
        if res is None:
            self.lbl.setText("Calibration failed. " + err)
            self.sb.app.log("SpO2 calibration failed: " + err)
            QtWidgets.QMessageBox.warning(self, "SpO2 calibration failed",
                                          err + "\n\nKeep still, press the sensor gently against the skin, "
                                          "and check the Raw tab shows a clear pulse; then run it again.")
            return
        slope = abs(float(base.spo2(res["r_med"] + 0.05) - base.spo2(res["r_med"] - 0.05)))
        root = spo2_cal.builtin(base.base) or (base if base.is_builtin() else None)
        root_name = root.name if root else base.name
        a_root = root.a if root else base.a
        ref_txt = f"{ref:g} %" + ("" if given else " (assumed)")
        stamp = time.strftime("%Y-%m-%d %H:%M")
        short = "Maxim" if root_name == spo2_cal.MAXIM else ("Textbook" if root_name == spo2_cal.UNCAL else root_name)
        default = f"{short} + offset, {stamp}, ref {ref:g}{'' if given else ' assumed'}"
        new = spo2_cal.SpO2Cal(
            name=default, a=round(res["a"], 3), b=base.b, c=base.c, n=res["n"],
            spo2_range=ref_txt, r_range=f"{res['r_lo']:.2f}-{res['r_hi']:.2f}", created=stamp,
            base=root_name, offset=round(res["a"] - a_root, 3),
            note=(f"Run calibration: {res['n']} of {res['n_total']} 10 s windows kept, median R {res['r_med']:.3f} "
                  f"(spread {100 * res['spread']:.0f} %), perfusion {res['pi_med']:.3f} %, HR {res['hr_med']:.0f}. "
                  + ("Reference assumed, not measured. " if not given else "")
                  + (f"Steep here: 0.1 in R = {slope:.0f} % SpO2. " if slope > 5 else "")
                  + (f"Rejected: {res['rejected']}." if res["rejected"] else "")))
        warn = ("\n\nWarning: R varied a lot between windows (spread "
                f"{100 * res['spread']:.0f} %), so this offset is uncertain." if res["spread"] > 0.15 else "")
        if slope > 5:
            warn += (f"\n\nWarning: at R = {res['r_med']:.2f} this curve is steep: a 0.1 change in R moves "
                     f"SpO2 by {slope:.0f} %. " + ("The Maxim curve is only defined for R up to 1.84 "
                                                    "in its source table. " if base.c else "")
                     + "Consider the textbook line as the base.")
        txt = (f"Base: {base.name}\nReference: {ref_txt}\nGood windows: {res['n']} of {res['n_total']}"
               f"\nMedian R: {res['r_med']:.3f}  (range {res['r_lo']:.2f}-{res['r_hi']:.2f})"
               f"\nOffset vs base: {res['offset']:+.2f} %\nNew curve: {new.describe().split(': ', 1)[1]}"
               f"{warn}\n\nName this calibration:")
        name, ok = QtWidgets.QInputDialog.getText(self, "Save SpO2 calibration", txt, text=default)
        if not ok or not name.strip():
            self.lbl.setText("Calibration not saved.")
            return
        new.name = name.strip()
        if spo2_cal.builtin(new.name):
            new.name += " (fit)"
        self.sb.add_calibration(new)
        self.lbl.setText(f"Saved '{new.name}': offset {res['offset']:+.2f} % from {res['n']} good windows.")
        self.sb.app.log(f"SpO2 calibration saved: {new.describe()}")
