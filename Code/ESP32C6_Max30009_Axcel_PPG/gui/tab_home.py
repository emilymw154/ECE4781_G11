"""
tab_home.py - Home tab: connect, settings that change the device live,
big-number readouts, and the neck impedance trend.

Settings are sent to the device the moment you change them (arrow keys or
Enter). The device saves them in its flash memory (NVS), so they survive a
power cycle, and it echoes them back in its 1 Hz status packet. The boxes
always show what the DEVICE is using, not just what was typed.
"""
from __future__ import annotations

import os
import time

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtWidgets

import protocol as pr
from equations import beside
from plots import C, POSTURE_COLORS, Tile, curve, fnum, label, make_plot, set_curve, window_combo


class HomeTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.store = app.store
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(6, 4, 6, 4)
        root.setSpacing(4)

        # ---------------------------------------------------- connection --
        conn = QtWidgets.QFrame()
        conn.setFrameShape(QtWidgets.QFrame.StyledPanel)
        h = QtWidgets.QHBoxLayout(conn)
        h.setContentsMargins(6, 2, 6, 2)
        self.source = QtWidgets.QComboBox()
        self.source.addItems(["Bluetooth (NeckBioZ)", "Simulator (no hardware)"])
        self.source.setToolTip("Simulator = fake device that sends the same packets as the firmware")
        self.btn_connect = QtWidgets.QPushButton("Connect")
        self.btn_disconnect = QtWidgets.QPushButton("Disconnect")
        self.link_lbl = QtWidgets.QLabel("Not connected")
        self.btn_drop = QtWidgets.QPushButton("Simulate 5 s Bluetooth drop")
        self.btn_lose = QtWidgets.QPushButton("Lose 3 packets")
        for w in (label("Connection", bold=True), self.source, self.btn_connect, self.btn_disconnect):
            h.addWidget(w)
        h.addWidget(self.link_lbl, 1)
        h.addWidget(self.btn_drop)
        h.addWidget(self.btn_lose)
        root.addWidget(conn)
        self.btn_connect.clicked.connect(lambda: app.connect_source(self.source.currentIndex() == 1))
        self.btn_disconnect.clicked.connect(app.disconnect_source)
        self.btn_drop.clicked.connect(lambda: app.sim.simulate_drop(5.0))
        self.btn_lose.clicked.connect(lambda: app.sim.lose_packets(3))
        self.source.currentIndexChanged.connect(self._source_changed)
        self._source_changed()

        # ----------------------------------------------------- recording --
        rec = QtWidgets.QFrame()
        rec.setFrameShape(QtWidgets.QFrame.StyledPanel)
        rec.setToolTip("Recording: one CSV with every channel")
        h = QtWidgets.QHBoxLayout(rec)
        h.setContentsMargins(6, 2, 6, 2)
        self.rec_lbl = QtWidgets.QLabel("Not recording")
        self.rec_lbl.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.btn_rec = QtWidgets.QPushButton("Start new recording")
        self.btn_stop = QtWidgets.QPushButton("Stop")
        self.btn_folder = QtWidgets.QPushButton("Folder...")
        self.auto = QtWidgets.QCheckBox("Auto-start on connect")
        self.auto.setChecked(True)
        self.mark_txt = QtWidgets.QLineEdit()
        self.mark_txt.setPlaceholderText("Note, e.g. 'lying down' or 'held breath 15 s'")
        self.btn_mark = QtWidgets.QPushButton("Add mark")
        h.addWidget(label("Recording", bold=True))
        h.addWidget(self.rec_lbl, 2)
        for w in (self.btn_rec, self.btn_stop, self.btn_folder, self.auto):
            h.addWidget(w)
        h.addWidget(self.mark_txt, 1)
        h.addWidget(self.btn_mark)
        root.addWidget(rec)
        self.btn_rec.clicked.connect(self.store.start_recording)
        self.btn_stop.clicked.connect(self.store.stop_recording)
        self.btn_folder.clicked.connect(self._pick_folder)
        self.auto.toggled.connect(lambda v: setattr(self.store, "auto_record", v))
        self.btn_mark.clicked.connect(self._mark)
        self.mark_txt.returnPressed.connect(self._mark)
        self.store.recording_changed.connect(self._rec_changed)

        # Tiles and plots fill the space and shrink with the window (like the
        # Computed tab). Only the long settings panel scrolls, on its own, so a
        # short laptop screen never pushes the tiles and plots out of view.
        mid = QtWidgets.QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        root.addLayout(mid, 1)

        # ------------------------------------------------------ settings --
        sg = QtWidgets.QGroupBox("Device settings (sent live)")
        f = QtWidgets.QFormLayout(sg)
        # Wearer's neck size: GUI only, used by the NFV equation (Gavrilovic et al. 2015).
        # Applied immediately; kept for the next launch with the Save button.
        f.addRow(QtWidgets.QLabel("<b>Wearer neck size</b> (for NFV)"))

        def cm_box(key, tip):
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

        self.neck_len = cm_box("neck_len_cm", "Neck length L: tape distance between the two VOLTAGE (sense) "
                                              "electrodes, measured before lying down (Gavrilovic et al. 2015).")
        self.neck_circ = cm_box("neck_circ_cm", "Neck circumference C: tape around the neck just above the "
                                                "cricothyroid cartilage, measured supine (Gavrilovic et al. 2015).")
        f.addRow("Neck length", self.neck_len)
        f.addRow("Neck circumference", self.neck_circ)
        self.store.set_neck_size(self.neck_len.value(), self.neck_circ.value())

        # SpO2 calibration choice: applies to every tab except Calibration
        f.addRow(QtWidgets.QLabel("<b>SpO₂ calibration</b> (all tabs)"))
        cal_row = QtWidgets.QHBoxLayout()
        self.spo2_cal = QtWidgets.QComboBox()
        self.spo2_cal.setToolTip("Which SpO2 line the GUI uses: SpO2 = A - B R. Past values in memory are "
                                 "re-computed when you switch. New calibrations are made on the Calibration tab.")
        self.btn_cal_remove = QtWidgets.QPushButton("Remove")
        self.btn_cal_remove.setToolTip("Delete the selected calibration from the list")
        self.btn_cal_remove.clicked.connect(self._remove_cal)
        cal_row.addWidget(self.spo2_cal, 1)
        cal_row.addWidget(self.btn_cal_remove)
        f.addRow(cal_row)
        self.spo2_cal_info = QtWidgets.QLabel("")
        self.spo2_cal_info.setWordWrap(True)
        self.spo2_cal_info.setStyleSheet("color:#666; font-size:8pt;")
        f.addRow(self.spo2_cal_info)
        self.spo2_cal.currentIndexChanged.connect(self._cal_selected)

        self.mode = QtWidgets.QComboBox()
        self.mode.addItems(["Demo (always on)", "Use (schedule + motion)"])
        self.mode.currentIndexChanged.connect(lambda i: self.app.send(f"MODE {'USE' if i else 'DEMO'}"))
        f.addRow("Mode", self.mode)

        self.spins = {}

        def spin(key, cmd, lo, hi, step, suffix, tip):
            s = QtWidgets.QSpinBox()
            s.setRange(lo, hi)
            s.setSingleStep(step)
            s.setSuffix(suffix)
            s.setKeyboardTracking(False)       # send on Enter / arrows, not on every keystroke
            s.setToolTip(tip)
            s.valueChanged.connect(lambda v, c=cmd: self.app.send(f"{c} {v}"))
            self.spins[key] = s
            return s

        self.buf_info = QtWidgets.QLabel("")
        self.rate_info = QtWidgets.QLabel("")
        f.addRow("Buffer time", spin("buffer_ms", "BUF", 50, 10000, 50, " ms",
                                     "How long the device collects samples before one Bluetooth send. "
                                     "Longer = fewer packets (more robust), but the plots lag by this much."))
        f.addRow("", self.buf_info)
        f.addRow("Sample rate", spin("sample_hz_set", "RATE", 1, 200, 5, " Hz",
                                     "Accelerometer rate and BioZ output rate. BioZ averages its native "
                                     "195 samples/s down to the nearest whole-number ratio."))
        f.addRow("", self.rate_info)
        f.addRow("Motion threshold", spin("motion_thr_mg", "THR", 1, 2000, 5, " mg",
                                          "Movement (RMS of acceleration after removing gravity) above this "
                                          "counts as motion. HIGHER number = needs MORE movement to trigger."))
        hint = QtWidgets.QLabel("<i>Higher = less sensitive. A still wearer reads about 3 - 10 mg.</i>")
        hint.setWordWrap(True)
        f.addRow(hint)
        f.addRow(QtWidgets.QLabel("<b>Use mode</b>"))
        f.addRow("Record every", spin("use_period_min", "UPER", 1, 600, 5, " min", "Scheduled recording period"))
        f.addRow("Record for", spin("use_record_min", "UREC", 1, 600, 1, " min", "Length of each scheduled recording"))
        f.addRow("Quiet before sleep", spin("use_quiet_min", "UQUIET", 0, 60, 1, " min",
                                            "After a motion trigger, return to the schedule once motion has "
                                            "stayed below the threshold this long"))
        f.addRow("Sweep every", spin("sweep_period_s", "SWP", 0, 3600, 10, " s",
                                     "Multi-frequency impedance sweep period while BioZ runs (0 = off)"))
        b = QtWidgets.QHBoxLayout()
        self.btn_cal = QtWidgets.QPushButton("Calibrate BioZ (~30 s)")
        self.btn_cal.setToolTip("Runs the datasheet calibration on the on-chip 600 Ohm resistor. "
                                "Electrodes can stay on: the chip switches them out internally.")
        self.btn_sweep = QtWidgets.QPushButton("Sweep now")
        self.btn_cal.clicked.connect(lambda: self.app.send("CAL"))
        self.btn_sweep.clicked.connect(lambda: self.app.send("SWEEP"))
        b.addWidget(self.btn_cal)
        b.addWidget(self.btn_sweep)
        f.addRow(b)
        sg_scroll = QtWidgets.QScrollArea()
        sg_scroll.setWidgetResizable(True)
        sg_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        sg_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        sg_scroll.setWidget(sg)
        sg_scroll.setMinimumWidth(300)
        sg_scroll.setMaximumWidth(380)
        mid.addWidget(sg_scroll)

        # --------------------------------------------------------- tiles --
        right = QtWidgets.QVBoxLayout()
        mid.addLayout(right, 1)
        grid = QtWidgets.QGridLayout()
        self.tiles = {}
        spec = [("hr", "Heart rate (estimate)", "beats/min"), ("spo2", "SpO2 (uncalibrated)", "%"), ("breath", "Breathing rate", "breaths/min"),
                ("posture", "Sleep position", ""), ("motion", "Motion", "mg RMS"), ("events", "Breathing events", ""),
                ("z", "Neck impedance |Z| (50 kHz)", "Ohm"), ("nfv", "Neck fluid volume (ECW)", "mL"),
                ("ecw", "ECW index (R 200k / R 5k)", ""), ("state", "Recording state", ""),
                ("sensors", "Sensors", ""), ("link", "Bluetooth", "")]
        for k, (key, title, unit) in enumerate(spec):
            t = Tile(title, unit)
            self.tiles[key] = t
            t.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Minimum)
            grid.addWidget(t, k // 4, k % 4)
        right.addLayout(grid)

        # --------------------------------------------------------- trend --
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Trend window:"))
        self.win = window_combo(900)
        self.win.addItem("Whole session", 10 ** 9)
        top.addWidget(self.win)
        top.addStretch(1)
        right.addLayout(top)
        self.p_trend = make_plot("Neck impedance trend (10 s medians, movement excluded)", "R", "Ohm")
        self.c_trend = curve(self.p_trend, C["trend"], "R (50 kHz)", 1.5, symbol="o")
        self.p_motion = make_plot("Motion", "motion", "mg")
        self.c_motion = curve(self.p_motion, C["motion"], "motion RMS")
        self.thr_line = pg.InfiniteLine(angle=0, pen=pg.mkPen(C["thr"], style=QtCore.Qt.DashLine), label="threshold",
                                        labelOpts=dict(position=0.97, color=C["thr"]))
        self.p_motion.addItem(self.thr_line)
        self.p_motion.setXLink(self.p_trend)
        # No title on the motion plot (the legend names it) so its axis keeps enough
        # height for readable ticks. Small minimums so both plots still fit a
        # 1280 x 720 laptop window; extra height is shared 2 : 1.
        self.p_motion.setTitle(None)
        self.p_trend.setMinimumHeight(90)
        self.p_motion.setMinimumHeight(60)
        right.addWidget(beside(self.p_trend, "home_trend"), 2)
        right.addWidget(beside(self.p_motion, "home_motion"), 1)

        # ----------------------------------------------------------- log --
        self.logbox = QtWidgets.QPlainTextEdit()
        self.logbox.setReadOnly(True)
        self.logbox.setMaximumBlockCount(2000)
        self.logbox.setMaximumHeight(56)
        root.addWidget(self.logbox)

        self.reload_cals()          # needs the tiles, so after they exist
        self.store.status_changed.connect(self.on_status)
        self.store.computed.connect(self.on_computed)
        self.store.log_message.connect(self.log)
        self.store.info_changed.connect(lambda i: self.log(
            f"Device firmware {i.fw}, MAX30009 part ID 0x{i.part_id:02X}, frequencies "
            f"{', '.join(f'{f / 1000:.1f}' for f in i.freqs_hz)} kHz"))

    # -------------------------------------------------------------- slots --
    # ------------------------------------------------- SpO2 calibrations --
    def reload_cals(self, select: str | None = None):
        import spo2_cal
        self.cals = spo2_cal.load()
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
        """Called by the Calibration tab: store a new calibration and select it."""
        import spo2_cal
        cals = [c for c in spo2_cal.load() if c.name != cal.name] + [cal]
        spo2_cal.save(cals)
        self.reload_cals(select=cal.name)

    def _cal_selected(self, *_):
        k = self.spo2_cal.currentIndex()
        if k < 0 or k >= len(self.cals):
            return
        c = self.cals[k]
        self.store.set_spo2_model(c.a, c.b, c.name)
        self.spo2_cal_info.setText(c.describe())
        self.btn_cal_remove.setEnabled(k > 0)
        self.tiles["spo2"].t.setText("SpO2 (uncalibrated)" if k == 0 else "SpO2 (calibrated)")

    def _remove_cal(self):
        import spo2_cal
        k = self.spo2_cal.currentIndex()
        if k <= 0:
            return
        name = self.cals[k].name
        if QtWidgets.QMessageBox.question(self, "Remove calibration", f"Remove '{name}' from the list?") \
                != QtWidgets.QMessageBox.Yes:
            return
        spo2_cal.save([c for c in self.cals if c.name != name])
        self.reload_cals(select=spo2_cal.UNCAL)

    def _neck_changed(self, *_):
        L, Cc = self.neck_len.value(), self.neck_circ.value()
        self.store.set_neck_size(L, Cc)
        self.store.recompute_derived()
        self.log(f"Neck size set: length {L:.1f} cm, circumference {Cc:.1f} cm")

    def log(self, text):
        self.logbox.appendPlainText(time.strftime("%H:%M:%S  ") + text)

    def _source_changed(self):
        sim = self.source.currentIndex() == 1
        self.btn_drop.setVisible(sim)
        self.btn_lose.setVisible(sim)

    def set_link_text(self, text):
        self.link_lbl.setText(text)

    def _pick_folder(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Recordings folder", self.store.record_folder)
        if d:
            self.store.record_folder = d
            self.log(f"Recordings folder: {d}")

    def _rec_changed(self, path):
        self.rec_lbl.setText(f"Recording to {os.path.basename(path)}" if path else "Not recording")
        self.rec_lbl.setToolTip(path)
        if path:
            self.log(f"Recording to {path}")

    def _mark(self):
        txt = self.mark_txt.text().strip() or "mark"
        self.store.add_mark(txt)
        self.log(f"Mark: {txt}")
        self.mark_txt.clear()

    def on_status(self, s: pr.Status):
        # Show the device's values, unless the user is editing that box right now
        if not self.mode.hasFocus():
            self.mode.blockSignals(True)
            self.mode.setCurrentIndex(s.mode)
            self.mode.blockSignals(False)
        for key, sp in self.spins.items():
            if not sp.hasFocus():
                sp.blockSignals(True)
                sp.setValue(getattr(s, key))
                sp.blockSignals(False)
        self.buf_info.setText(f"<small>plots lag about {s.buffer_ms} ms</small>")
        self.rate_info.setText(f"<small>accel {s.accel_hz:.1f} Hz, BioZ {s.bioz_hz:.2f} Hz</small>")
        self.thr_line.setValue(s.motion_thr_mg)

        st = pr.REC_NAMES.get(s.rec_state, "?")
        sub = ""
        if s.rec_state == 1:
            sub = f"next recording in {s.next_rec_s // 60} min {s.next_rec_s % 60} s"
        elif s.rec_state == 3:
            sub = f"motion-triggered; quiet for {s.quiet_s} s of {s.use_quiet_min * 60} s"
        flags = []
        if s.flag(pr.ST_SWEEP_RUNNING):
            flags.append("sweeping")
        if s.flag(pr.ST_CAL_RUNNING):
            flags.append("calibrating")
        if flags:
            sub = (sub + "; " if sub else "") + ", ".join(flags)
        if s.mode == 0:
            st, sub = "Demo", "everything on" + (sub and "; " + sub)
        else:
            st = f"Use: {st}"
        self.tiles["state"].set(st, sub,
                                "#d62728" if s.rec_state == 3 else None)

        ok = lambda b: "OK" if b else "NOT FOUND"
        sens = (f"Accel {ok(s.flag(pr.ST_ACCEL_OK))}, PPG {ok(s.flag(pr.ST_PPG_OK))}"
                f"{' (raw)' if s.flag(pr.ST_PPG_RAW) else ''}, BioZ {ok(s.flag(pr.ST_BIOZ_OK))}")
        sub = (f"calibration {'valid' if s.flag(pr.ST_CAL_VALID) else 'MISSING'}; "
               f"clock {'kit 32.768 kHz' if s.flag(pr.ST_EXT_CLOCK) else 'internal'}")
        if s.flag(pr.ST_ELECTRODE_OFF):
            sub += "; ELECTRODE OFF?"
        bad = not (s.flag(pr.ST_ACCEL_OK) and s.flag(pr.ST_PPG_OK) and s.flag(pr.ST_BIOZ_OK)) or \
            s.flag(pr.ST_ELECTRODE_OFF)
        self.tiles["sensors"].set("All OK" if not bad else "Check", sens + "\n" + sub, "#d62728" if bad else "#2ca02c")

        mv = s.flag(pr.ST_MOTION_NOW)
        self.tiles["motion"].set(f"{s.motion_rms_mg}", f"threshold {s.motion_thr_mg} mg; "
                                 f"{'MOVING' if mv else 'still'}; {s.motion_events} motion events",
                                 "#d62728" if mv else None)

    def refresh(self):
        """Called by the main window every 100 ms while Home is visible. The
        Bluetooth tile is updated here, not in on_computed, because on_computed
        only runs once sensor data arrives (a board with no sensors never sends any)."""
        st = self.store
        if self.app.link_connected():
            lk, color = "Connected", None
            if st.last_data_unix is None:
                sub = "no sensor data received yet"
            else:
                sub = (f"delay {fnum(st.delay_ms, 0)} ms; {st.lost_packets} packets lost; "
                       f"{len(st.gaps)} gaps logged")
        else:
            lk, color = "Disconnected", "#d62728"
            sub = f"{st.lost_packets} packets lost; {len(st.gaps)} gaps logged"
        self.tiles["link"].set(lk, sub, color)
        if not st.trend_t:
            # nothing plotted yet: show the last window of real clock time, not 1970
            now = time.time()
            self.p_trend.setXRange(now - min(self.win.currentData(), 3600), now, padding=0)

    def on_computed(self, d):
        st = self.store
        self.tiles["hr"].set(fnum(d["hr"], 0), "MAX30102 estimate; compare with reference")
        r, raw = d.get("spo2_r", float("nan")), d.get("spo2_raw", float("nan"))
        if raw == raw and raw > 100.5:
            # clipped: say so instead of showing a plain, believable 100
            sub = (f"R {r:.2f} gives {raw:.0f} %, clipped to 100. This calibration does not match the "
                   "current sensor placement; recalibrate or pick another.")
            self.tiles["spo2"].set(fnum(d["spo2"], 0) + "*", sub, color="#ff7f0e")
        else:
            sub = (f"R {r:.2f}; " if r == r else "") + "research estimate only; not clinically validated"
            self.tiles["spo2"].set(fnum(d["spo2"], 0), sub,
                                   color="#d62728" if d["spo2"] and d["spo2"] < 90 else None)
        self.tiles["breath"].set(fnum(d["breath"], 1), f"from {d['breath_src']}" if d["breath_src"] else
                                 "needs ~30 s of still data")
        self.tiles["posture"].set(d["posture"], f"tilt {fnum(d['tilt'], 0)} deg from upright",
                                  POSTURE_COLORS.get(d["posture"]))
        per_h = (d["apneas"] + d["hypopneas"]) / d["hours"] if d["hours"] > 0.05 else float("nan")
        self.tiles["events"].set(f"{d['events']}", f"{d['apneas']} apnea, {d['hypopneas']} hypopnea, "
                                 f"{d['desats']} SpO2 dips; {fnum(per_h)} / hour (screening only)")
        self.tiles["z"].set(fnum(d["z_mag"], 2), f"phase {fnum(d['z_ph'], 2)} deg")
        if d.get("nfv_ml") is not None and d["nfv_ml"] == d["nfv_ml"]:      # not NaN
            self.tiles["nfv"].u.setText("mL")
            self.tiles["nfv"].set(fnum(d["nfv_ml"], 1), f"{fnum(d['nfv'], 2)} % vs. first minute")
        else:
            self.tiles["nfv"].u.setText("% vs. first minute")
            self.tiles["nfv"].set(fnum(d["nfv"], 2), "enter neck length and circumference for mL")
        self.tiles["ecw"].set(fnum(d["ecw"], 3), "from the last sweep")

        # plots
        t = np.array(st.trend_t)
        span = self.win.currentData()
        now = st.last_data_unix or time.time()
        if len(t):
            set_curve(self.c_trend, t, np.array(st.trend_r), max_gap_s=60)
        tm = st.motion.arr("t")
        set_curve(self.c_motion, tm, st.motion.arr("rms"), max_gap_s=3)
        if span < 10 ** 8:
            self.p_trend.setXRange(now - span, now, padding=0.01)
