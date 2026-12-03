"""
sidebar.py - the left settings sidebar of the measurement GUI.

  User info          subject ID, neck length, neck circumference (GUI only;
                     the neck size feeds the NFV equation, the subject ID
                     goes into the recording's file name and first row)
  SpO2 calibration   pick a curve: "No calibration", the published Maxim
                     MAX30102 curve, or a saved calibration; "Run SpO2
                     calibration" (spo2_run.py) records 60 s at rest and saves an
                     offset-only fit of the selected curve; the panel under it
                     shows the selected curve and its fit
  Mode               Demo (always on) or Use (schedule + motion)
  Use mode settings  shown only in Use mode
  Calibrate / sweep  BioZ calibration, BioZ ON/OFF (drive current; off at
                     boot, ON allowed once a calibration has finished) and
                     multi-frequency sweeps

Device settings are sent the moment they change (arrow keys or Enter). The
device keeps them in flash memory and echoes them in its 1 Hz status packet,
so the boxes show what the DEVICE is using.
"""
from __future__ import annotations

import time

from PyQt5 import QtCore, QtWidgets

import protocol as pr
import spo2_cal
from equations import math_label
from spo2_run import SpO2CalPanel

THR_OFF_MG = 2000          # largest threshold the firmware accepts: nothing counts as motion
SWEEP_PERIODS = [(0, "Off"), (30, "every 30 s"), (60, "every 1 min"), (300, "every 5 min"),
                 (600, "every 10 min"), (1800, "every 30 min")]


def _group(title):
    g = QtWidgets.QGroupBox(title)
    g.setStyleSheet("QGroupBox { font-weight: bold; } QGroupBox QLabel, QGroupBox QWidget { font-weight: normal; }")
    f = QtWidgets.QFormLayout(g)
    f.setContentsMargins(6, 4, 6, 6)
    f.setVerticalSpacing(4)
    f.setRowWrapPolicy(QtWidgets.QFormLayout.WrapLongRows)    # never wider than the sidebar
    return g, f


class Sidebar(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.store = app.store
        self.cals: list[spo2_cal.SpO2Cal] = []
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(6)
        title = QtWidgets.QLabel("<b>Device settings</b>")
        title.setStyleSheet("font-size: 11pt;")
        v.addWidget(title)

        # ------------------------------------------------------ user info --
        g, f = _group("User info")
        self.subject = QtWidgets.QLineEdit()
        self.subject.setPlaceholderText("e.g. S01")
        self.subject.setToolTip("Goes into the recording's file name and its first row. "
                                "Letters, digits, - and _ are kept in the file name.")
        self.subject.editingFinished.connect(self._subject_changed)
        f.addRow("Subject ID", self.subject)

        def cm_box(tip):
            s = QtWidgets.QDoubleSpinBox()
            s.setRange(0.0, 100.0)
            s.setDecimals(1)
            s.setSingleStep(0.5)
            s.setSuffix(" cm")
            s.setSpecialValueText("not set")          # shown at 0.0
            s.setKeyboardTracking(False)
            s.setToolTip(tip)
            s.valueChanged.connect(self._neck_changed)
            return s

        self.neck_len = cm_box("Neck length L: tape distance between the two VOLTAGE (sense) electrodes, "
                               "measured before lying down (Gavrilovic et al. 2015). Used for NFV in mL.")
        self.neck_circ = cm_box("Neck circumference C: tape around the neck just above the cricothyroid "
                                "cartilage, measured lying down (Gavrilovic et al. 2015). Used for NFV in mL.")
        f.addRow("Neck length", self.neck_len)
        f.addRow("Neck circumference", self.neck_circ)
        v.addWidget(g)
        self.store.set_neck_size(self.neck_len.value(), self.neck_circ.value())

        # ----------------------------------------------- SpO2 calibration --
        g, f = _group("SpO₂ calibration (all tabs)")
        self.spo2_cal = QtWidgets.QComboBox()
        self.spo2_cal.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.spo2_cal.setMinimumContentsLength(16)
        self.spo2_cal.setToolTip("Which SpO2 curve the GUI uses: SpO2 = A - B R + C R². Values already in memory "
                                 "are re-computed when you switch. The selected curve is also the base for "
                                 "Run SpO₂ calibration below.")
        f.addRow(self.spo2_cal)
        self.spo2_run = SpO2CalPanel(self)
        f.addRow(self.spo2_run)
        # breakdown: textbook line -> this calibration's line, then the fit details
        self.bd = QtWidgets.QFrame()
        self.bd.setObjectName("bd")
        self.bd.setStyleSheet("#bd { background:#ffffff; border:1px solid #d9dde6; border-radius:4px; }")
        self.bd_lay = QtWidgets.QVBoxLayout(self.bd)
        self.bd_lay.setContentsMargins(6, 4, 6, 4)
        self.bd_lay.setSpacing(3)
        f.addRow(self.bd)
        self.spo2_cal.currentIndexChanged.connect(self._cal_selected)
        v.addWidget(g)

        # ----------------------------------------------------------- mode --
        g, f = _group("Mode")
        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(["Demo (always on)", "Use (schedule + motion)"])
        self.mode.setToolTip("Demo: every sensor runs all the time. Use: records on a schedule and when "
                             "motion is detected; its settings appear below.")
        self.mode.currentIndexChanged.connect(self._mode_changed)
        f.addRow(self.mode)
        v.addWidget(g)

        # ------------------------------------------------ use-mode settings --
        self.use_box, f = _group("Use mode settings")
        self.spins = {}

        def spin(key, cmd, lo, hi, step, suffix, tip):
            s = QtWidgets.QSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)       # send on Enter / arrows, not on every keystroke
            s.setToolTip(tip)
            s.valueChanged.connect(lambda val, c=cmd: self.app.send(f"{c} {val}"))
            self.spins[key] = s
            return s

        f.addRow("Sample rate", spin("sample_hz_set", "RATE", 1, 200, 5, " Hz",
                                     "Accelerometer rate and BioZ output rate. BioZ averages its native "
                                     "195 samples/s down to the nearest whole-number ratio."))
        self.rate_info = QtWidgets.QLabel("")
        f.addRow("", self.rate_info)
        f.addRow("Buffer data", spin("buffer_ms", "BUF", 50, 10000, 50, " ms",
                                              "How long the device collects samples before one Bluetooth send. "
                                              "Longer = fewer packets (more robust), but the plots lag by this much."))
        self.buf_info = QtWidgets.QLabel("")
        f.addRow("", self.buf_info)
        thr_row = QtWidgets.QHBoxLayout()
        self.thr_on = QtWidgets.QCheckBox()
        self.thr_on.setChecked(True)
        self.thr_on.setToolTip("Off: the threshold is set to its maximum (2000 mg), so nothing counts as "
                               "motion and motion never starts a recording.")
        thr = spin("motion_thr_mg", "THR", 1, 1999, 5, " mg",
                   "Movement (RMS of acceleration after removing gravity) above this counts as motion. "
                   "HIGHER number = needs MORE movement to trigger.")
        thr_row.addWidget(self.thr_on)
        thr_row.addWidget(thr, 1)
        f.addRow("Motion threshold", thr_row)
        self.thr_on.toggled.connect(self._thr_toggled)
        hint = QtWidgets.QLabel("<i>Higher = less sensitive. A still wearer reads about 3 - 10 mg.</i>")
        hint.setWordWrap(True)
        f.addRow(hint)
        f.addRow("Record every", spin("use_period_min", "UPER", 1, 600, 5, " min", "Scheduled recording period"))
        f.addRow("Record for", spin("use_record_min", "UREC", 1, 600, 1, " min", "Length of each scheduled recording"))
        f.addRow("Quiet before sleep", spin("use_quiet_min", "UQUIET", 0, 60, 1, " min",
                                            "After a motion trigger, return to the schedule once motion has "
                                            "stayed below the threshold this long"))
        v.addWidget(self.use_box)

        # ------------------------------------------------ calibrate / sweep --
        g, f = _group("Calibrate and sweep")
        self.btn_cal = QtWidgets.QPushButton("Calibrate BioZ (~30 s)")
        self.btn_cal.setToolTip("Runs the datasheet calibration on the on-chip 600 Ohm resistor. "
                                "Electrodes can stay on: the chip switches them out internally.")
        self.btn_cal.clicked.connect(lambda: self.app.send("CAL"))
        f.addRow(self.btn_cal)
        # BioZ ON/OFF: the drive current into the electrodes. The device boots with
        # it off; ON unlocks once a calibration has finished (device reports a
        # valid calibration, or we watched one finish this session).
        self.btn_bioz_on = QtWidgets.QPushButton("BioZ ON")
        self.btn_bioz_off = QtWidgets.QPushButton("BioZ OFF")
        self.btn_bioz_on.setToolTip("Starts BioZ measurement (drive current through the electrodes). "
                                    "Calibrate first.")
        self.btn_bioz_off.setToolTip("Stops BioZ measurement and any sweep: no drive current.")
        self.btn_bioz_on.clicked.connect(self._bioz_on)
        self.btn_bioz_off.clicked.connect(lambda: self.app.send("BIOZ OFF"))
        self.btn_bioz_on.setEnabled(False)
        self.btn_bioz_off.setEnabled(False)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.btn_bioz_on, 1)
        row.addWidget(self.btn_bioz_off, 1)
        f.addRow(row)
        self.bioz_lbl = QtWidgets.QLabel("<small>BioZ off. Connect, then Calibrate.</small>")
        self.bioz_lbl.setStyleSheet("color:#555;")
        self.bioz_lbl.setWordWrap(True)
        f.addRow(self.bioz_lbl)
        self._cal_seen_running = False   # saw ST_CAL_RUNNING since connecting
        self._cal_finished = False       # ...and then saw it end
        self._cal_valid = False
        self._bioz_enabled = False       # device reports BIOZ ON (ST_BIOZ_ENABLED)
        self.btn_sweep = QtWidgets.QPushButton("Sweep now")
        self.btn_sweep.setToolTip("Measures R and X at every frequency (5, 50, 100, 200 kHz), about 6 s per "
                                  "sweep. Results: Computed tab (sweep, Nyquist, ECW).")
        self.btn_sweep.clicked.connect(self._sweep_now)
        self.n_sweeps = QtWidgets.QComboBox()
        for n in (1, 3, 5, 10):
            self.n_sweeps.addItem(f"{n} sweep{'s' if n > 1 else ''}", n)
        self.n_sweeps.setToolTip("How many sweeps one press runs, back to back. Several sweeps show how "
                                 "repeatable the spectrum is (Nyquist plot keeps the last 10).")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.btn_sweep, 1)
        row.addWidget(self.n_sweeps)
        f.addRow(row)
        self.auto_sweep = QtWidgets.QComboBox()
        for s, txt in SWEEP_PERIODS:
            self.auto_sweep.addItem(txt, s)
        self.auto_sweep.setToolTip("Automatic sweeps by the device while BioZ runs (setting SWP).")
        self.auto_sweep.activated.connect(lambda _: self.app.send(f"SWP {self.auto_sweep.currentData()}"))
        f.addRow("Auto-sweep", self.auto_sweep)
        self.sweep_lbl = QtWidgets.QLabel("")
        self.sweep_lbl.setStyleSheet("color:#555;")
        f.addRow(self.sweep_lbl)
        v.addWidget(g)
        v.addStretch(1)

        self._sweeps_left = 0
        self._sweep_total = 0
        self._mode_vis(self.mode.currentIndex())
        self.store.status_changed.connect(self.on_status)
        self.store.sweep_done.connect(self._on_sweep_done)

    # ------------------------------------------------------- user info ---
    def _subject_changed(self):
        sid = self.subject.text().strip()
        if sid != self.store.subject_id:
            self.store.subject_id = sid
            self.app.log(f"Subject ID: {sid or 'not set'} (used for the next recording's file name)")

    def set_subject(self, sid: str):
        self.subject.setText(sid)
        self.store.subject_id = sid.strip()

    def _neck_changed(self, *_):
        L, Cc = self.neck_len.value(), self.neck_circ.value()
        self.store.set_neck_size(L, Cc)
        self.store.recompute_derived()
        self.app.log(f"Neck size set: length {L:.1f} cm, circumference {Cc:.1f} cm")

    # ------------------------------------------------- SpO2 calibrations --
    def reload_cals(self, select: str | None = None):
        self.cals = spo2_cal.load()
        if select in spo2_cal.OLD_UNCAL_NAMES:
            select = spo2_cal.UNCAL
        cur = select or (self.spo2_cal.currentText() if self.spo2_cal.count() else spo2_cal.UNCAL)
        self.spo2_cal.blockSignals(True)
        self.spo2_cal.clear()
        for c in self.cals:
            self.spo2_cal.addItem(c.label())
        k = self.spo2_cal.findText(cur)
        self.spo2_cal.setCurrentIndex(k if k >= 0 else 0)
        self.spo2_cal.blockSignals(False)
        self._cal_selected()

    def add_calibration(self, cal):
        """Called by Run SpO2 calibration: store a new calibration and select it."""
        cals = [c for c in spo2_cal.load() if c.name != cal.name] + [cal]
        spo2_cal.save(cals)
        self.reload_cals(select=cal.name)

    def _cal_selected(self, *_):
        k = self.spo2_cal.currentIndex()
        if k < 0 or k >= len(self.cals):
            return
        c = self.cals[k]
        self.store.set_spo2_model(c.a, c.b, c.name, c.c)
        self.spo2_cal.setToolTip(c.name)
        self._show_breakdown(c)
        self.app.top.set_spo2_title(not c.is_builtin())

    def _show_breakdown(self, c: spo2_cal.SpO2Cal):
        while self.bd_lay.count():
            it = self.bd_lay.takeAt(0)
            if it.widget():
                it.widget().hide()
                it.widget().deleteLater()

        def small(text, color="#555"):
            lab = QtWidgets.QLabel(text)
            lab.setWordWrap(True)
            lab.setStyleSheet(f"color:{color}; font-size:8pt;")
            return lab

        base = spo2_cal.builtin(c.base) if not c.is_builtin() else None
        if base is None and not c.is_builtin():
            base = spo2_cal.BUILTIN
        if base is not None:
            self.bd_lay.addWidget(small(f"Base curve: {base.name}"))
            self.bd_lay.addWidget(math_label(base.latex(), pt=9))
            self.bd_lay.addWidget(small("With this calibration's offset"))
        else:
            self.bd_lay.addWidget(small("Published curve, no fit"))
        self.bd_lay.addWidget(math_label(c.latex(), pt=9))
        for lbl, txt in c.breakdown():
            txt = txt.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            self.bd_lay.addWidget(small(f"<b>{lbl}:</b> {txt}", "#333"))

    # ------------------------------------------------------------- mode --
    def _mode_changed(self, i):
        self._mode_vis(i)
        self.app.send(f"MODE {'USE' if i else 'DEMO'}")

    def _mode_vis(self, i):
        self.use_box.setVisible(i == 1)

    def _thr_toggled(self, on):
        sp = self.spins["motion_thr_mg"]
        sp.setEnabled(on)
        self.app.send(f"THR {sp.value() if on else THR_OFF_MG}")
        self.app.log("Motion threshold " + (f"on: {sp.value()} mg" if on else "off (set to 2000 mg)"))

    # ------------------------------------------------------------- BioZ --
    def _bioz_on(self):
        if not self.app.link_connected():
            self.bioz_lbl.setText("<small>Connect first</small>")
            return
        if not self._cal_valid:
            r = QtWidgets.QMessageBox.warning(
                self, "BioZ calibration not valid",
                "The last calibration did not give valid results (out of range at one or more "
                "frequencies), so R and X will be uncalibrated.\n\nStart BioZ anyway?",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.No)
            if r != QtWidgets.QMessageBox.Yes:
                return
        self.app.send("BIOZ ON")

    def _update_bioz(self, s: pr.Status):
        cal_running = s.flag(pr.ST_CAL_RUNNING)
        self._cal_valid = s.flag(pr.ST_CAL_VALID)
        if cal_running:
            self._cal_seen_running = True
        elif self._cal_seen_running:
            self._cal_finished = True
        enabled = s.flag(pr.ST_BIOZ_ENABLED)
        self._bioz_enabled = enabled
        ready = (self._cal_valid or self._cal_finished) and not cal_running
        found = s.flag(pr.ST_BIOZ_OK)
        self.btn_bioz_on.setEnabled(found and ready and not enabled)
        self.btn_bioz_off.setEnabled(found and (enabled or s.flag(pr.ST_SWEEP_RUNNING)))
        if not found:
            txt = "BioZ chip not found"
        elif cal_running:
            txt = "Calibrating... BioZ ON unlocks when it finishes"
        elif not ready:
            txt = "BioZ off. Calibrate first, then press BioZ ON."
        elif enabled:
            txt = ("BioZ ON (drive current on)" if s.flag(pr.ST_BIOZ_RUNNING) else
                   "BioZ ON, waiting for a recording (Use mode idle)" if s.rec_state == 1 else
                   "BioZ ON, starting...")
        else:
            txt = "BioZ off. Ready: press BioZ ON." + ("" if self._cal_valid else
                                                         " (calibration out of range)")
        self.bioz_lbl.setText(f"<small>{txt}</small>")

    # ------------------------------------------------------------ sweep --
    def _sweep_now(self):
        if not self.app.link_connected():
            self.sweep_lbl.setText("Connect first")
            return
        if not self._bioz_enabled:          # device ignores SWEEP while BioZ is off
            self.sweep_lbl.setText("Turn BioZ ON first")
            return
        self._sweep_total = int(self.n_sweeps.currentData())
        self._sweeps_left = self._sweep_total - 1
        self.sweep_lbl.setText(f"Sweep 1 of {self._sweep_total} running...")
        self.app.logpanel.sweep_started(self._sweep_total)
        self.app.send("SWEEP")

    def _on_sweep_done(self, _sw):
        if self._sweep_total == 0:
            self.sweep_lbl.setText(f"Last sweep {time.strftime('%H:%M:%S')}")
            return
        if self._sweeps_left > 0 and self.app.link_connected():
            done = self._sweep_total - self._sweeps_left
            self._sweeps_left -= 1
            self.sweep_lbl.setText(f"Sweep {done + 1} of {self._sweep_total} running...")
            QtCore.QTimer.singleShot(300, lambda: self.app.send("SWEEP"))
        else:
            self.sweep_lbl.setText(f"{self._sweep_total} sweep(s) done at {time.strftime('%H:%M:%S')}")
            self._sweep_total = 0

    # ----------------------------------------------------------- status --
    def on_status(self, s: pr.Status):
        """Show the device's values, unless the user is editing that box now."""
        self._update_bioz(s)
        if not self.mode.hasFocus():
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(s.mode)
            self.mode.blockSignals(False)
            self._mode_vis(s.mode)
        for key, sp in self.spins.items():
            if sp.hasFocus():
                continue
            val = getattr(s, key)
            if key == "motion_thr_mg":
                if not self.thr_on.isChecked() or val >= THR_OFF_MG:
                    continue            # keep the last real threshold in the greyed box
            sp.blockSignals(True)
            sp.setValue(val)
            sp.blockSignals(False)
        if not self.auto_sweep.hasFocus():
            k = self.auto_sweep.findData(s.sweep_period_s)
            if k < 0:
                self.auto_sweep.addItem(f"every {s.sweep_period_s} s", s.sweep_period_s)
                k = self.auto_sweep.count() - 1
            self.auto_sweep.setCurrentIndex(k)
        self.buf_info.setText(f"<small>plots lag about {s.buffer_ms} ms</small>")
        self.rate_info.setText(f"<small>accel {s.accel_hz:.1f} Hz, BioZ {s.bioz_hz:.2f} Hz</small>")
