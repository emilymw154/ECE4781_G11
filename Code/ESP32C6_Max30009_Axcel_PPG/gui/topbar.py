"""
topbar.py - the strip across the top of the measurement GUI.

  Row 1  data source, Connect / Disconnect, status lights (LEDs) for the
         Bluetooth link and each sensor, Refresh, Save settings
  Row 2  the readout boxes (latest or averaged values, updated once a second)

Status lights: green = connected / found, red = not connected / not found.
BioZ has two: "BioZ" (the chip answers over SPI) and "Contact" (electrode
contact, from the MAX30009 drive out-of-range lead-off flag, checked once a
second while the drive current runs; grey while BioZ is not running, because
the chip cannot check contact then). Hover over a light for details.
"""
from __future__ import annotations

from PyQt5 import QtCore, QtWidgets

import protocol as pr
from plots import POSTURE_COLORS, Tile, fnum

GREEN, RED, GREY = "#2ca02c", "#d62728", "#9a9a9a"


class Led(QtWidgets.QWidget):
    """Round status light with a text label to its right."""

    def __init__(self, text):
        super().__init__()
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(4, 0, 4, 0)
        h.setSpacing(5)
        self.dot = QtWidgets.QLabel()
        self.dot.setFixedSize(14, 14)
        self.lbl = QtWidgets.QLabel(text)
        h.addWidget(self.dot)
        h.addWidget(self.lbl)
        self.set(False)

    def set(self, ok: bool | None, tip: str | None = None):
        col = GREY if ok is None else (GREEN if ok else RED)
        self.dot.setStyleSheet(f"background:{col}; border-radius:7px; border:1px solid #555;")
        self.ok = ok
        if tip is not None:
            self.setToolTip(tip)


class TopBar(QtWidgets.QFrame):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.store = app.store
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(6, 3, 6, 3)
        v.setSpacing(3)

        # ------------------------------------------------ row 1: connection --
        h = QtWidgets.QHBoxLayout()
        h.setSpacing(6)
        self.btn_side = QtWidgets.QToolButton()
        self.btn_side.setText("◀ Settings")
        self.btn_side.setCheckable(True)
        self.btn_side.setChecked(True)
        self.btn_side.setToolTip("Show or hide the settings sidebar (gives the plots more room)")
        self.btn_side.toggled.connect(self._side_toggled)
        self.source = QtWidgets.QComboBox()
        self.source.addItems(["Bluetooth (NeckBioZ)", "Simulator (no hardware)"])
        self.source.setToolTip("Simulator = fake device that sends the same packets as the firmware")
        self.btn_connect = QtWidgets.QPushButton("Connect")
        self.btn_disconnect = QtWidgets.QPushButton("Disconnect")
        self.btn_connect.clicked.connect(lambda: app.connect_source(self.source.currentIndex() == 1))
        self.btn_disconnect.clicked.connect(app.disconnect_source)
        self.led_ble = Led("Bluetooth")
        self.led_acc = Led("Accel")
        self.led_ppg = Led("PPG")
        self.led_bioz = Led("BioZ")
        self.led_contact = Led("Contact")
        self.led_contact.set(None, "Electrode contact: no status from the device yet")
        self.led_ble.set(False, "Bluetooth link: not connected")
        for led, name in ((self.led_acc, "Accelerometer (MMA8452Q)"), (self.led_ppg, "Pulse sensor (MAX30102)"),
                          (self.led_bioz, "Bioimpedance (MAX30009)")):
            led.set(False, f"{name}: no status from the device yet")
        self.link_lbl = QtWidgets.QLabel("Not connected")
        self.link_lbl.setStyleSheet("color:#555;")
        self.link_lbl.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Preferred)
        self.btn_drop = QtWidgets.QPushButton("Simulate 5 s drop")
        self.btn_lose = QtWidgets.QPushButton("Lose 3 packets")
        self.btn_drop.clicked.connect(lambda: app.sim.simulate_drop(5.0))
        self.btn_lose.clicked.connect(lambda: app.sim.lose_packets(3))
        self.btn_refresh = QtWidgets.QPushButton("Refresh")
        self.btn_refresh.setToolTip("Re-apply every setting now and redraw all tabs, instead of waiting "
                                    "for the next update.")
        self.btn_refresh.clicked.connect(app.refresh_all)

        h.addWidget(self.btn_side)
        h.addWidget(self.source)
        h.addWidget(self.btn_connect)
        h.addWidget(self.btn_disconnect)
        sep = QtWidgets.QFrame()
        sep.setFrameShape(QtWidgets.QFrame.VLine)
        sep.setFrameShadow(QtWidgets.QFrame.Sunken)
        h.addWidget(sep)
        for led in (self.led_ble, self.led_acc, self.led_ppg, self.led_bioz, self.led_contact):
            h.addWidget(led)
        h.addWidget(self.link_lbl, 1)
        for w in (self.btn_drop, self.btn_lose, self.btn_refresh):
            h.addWidget(w)
        v.addLayout(h)
        self.source.currentIndexChanged.connect(self._source_changed)
        self._source_changed()

        # ---------------------------------------------- row 2: readout boxes --
        g = QtWidgets.QHBoxLayout()
        g.setSpacing(4)
        self.tiles = {}
        spec = [("hr", "Heart rate", "beats/min"), ("spo2", "SpO2", "%"), ("breath", "Breathing rate", "breaths/min"),
                ("posture", "Sleep position", ""), ("motion", "Motion", "mg RMS"), ("events", "Breathing events", ""),
                ("z", "|Z| at 50 kHz", "Ohm"), ("nfv", "Neck fluid volume", "mL"),
                ("ecw", "ECW index", ""), ("state", "Device state", "")]
        for key, title, unit in spec:
            t = Tile(title, unit)
            t.setMinimumWidth(90)
            t.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Minimum)
            self.tiles[key] = t
            g.addWidget(t, 1)
        v.addLayout(g)

        self._was_off = False
        self.store.status_changed.connect(self.on_status)
        self.store.computed.connect(self.on_computed)

    # ----------------------------------------------------------------------
    def _side_toggled(self, on):
        self.btn_side.setText("◀ Settings" if on else "▶ Settings")
        self.app.sidebar_scroll.setVisible(on)

    def _source_changed(self):
        sim = self.source.currentIndex() == 1
        self.btn_drop.setVisible(sim)
        self.btn_lose.setVisible(sim)

    def set_link_text(self, text):
        self.link_lbl.setText(text)
        self.link_lbl.setToolTip(text)

    def set_spo2_title(self, calibrated: bool):
        self.tiles["spo2"].t.setText("SpO2 (calibrated)" if calibrated else "SpO2 (no calibration)")

    def refresh(self):
        """Every 100 ms (whatever tab is open): Bluetooth light."""
        st = self.store
        if self.app.link_connected():
            if st.last_data_unix is None:
                tip = "Bluetooth: connected, no sensor data received yet"
            else:
                tip = (f"Bluetooth: connected; delay {fnum(st.delay_ms, 0)} ms; {st.lost_packets} packets lost; "
                       f"{len(st.gaps)} gaps logged")
            self.led_ble.set(True, tip)
        else:
            if self.led_ble.ok:
                # link went down: the sensor lights cannot be trusted any more
                for led in (self.led_acc, self.led_ppg, self.led_bioz):
                    led.set(False, "Not connected")
                self.led_contact.set(None, "Electrode contact: not connected")
            self.led_ble.set(False, f"Bluetooth: not connected; {st.lost_packets} packets lost; "
                                    f"{len(st.gaps)} gaps logged")

    def on_status(self, s: pr.Status):
        cal = "valid" if s.flag(pr.ST_CAL_VALID) else "MISSING"
        clock = "kit 32.768 kHz" if s.flag(pr.ST_EXT_CLOCK) else "internal"
        acc, ppg, bz = s.flag(pr.ST_ACCEL_OK), s.flag(pr.ST_PPG_OK), s.flag(pr.ST_BIOZ_OK)
        self.led_acc.set(acc, f"Accelerometer (MMA8452Q): {'found' if acc else 'NOT FOUND'}")
        self.led_ppg.set(ppg, f"Pulse sensor (MAX30102): {'found' if ppg else 'NOT FOUND'}"
                              f"{' (raw red/IR mode)' if s.flag(pr.ST_PPG_RAW) else ''}")
        self.led_bioz.set(bz, f"Bioimpedance (MAX30009) communication: {'OK' if bz else 'NOT FOUND'}; "
                              f"calibration {cal}; clock {clock}")
        off = s.flag(pr.ST_ELECTRODE_OFF)
        if not bz or not (s.flag(pr.ST_BIOZ_RUNNING) or s.flag(pr.ST_SWEEP_RUNNING)):
            self.led_contact.set(None, "Electrode contact: unknown (BioZ is not running, so the chip "
                                       "cannot check the drive electrodes)")
        else:
            self.led_contact.set(not off, "Electrode contact: " + (
                "a DRIVE electrode looks disconnected (MAX30009 drive out-of-range flag)" if off else
                "OK (drive electrodes in range). Only the two drive electrodes are checked."))
        if off and not self._was_off:
            self.app.log("Electrode contact lost: a drive electrode looks disconnected")
        self._was_off = off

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
        self.tiles["state"].set(st, sub, RED if s.rec_state == 3 else None)

        mv = s.flag(pr.ST_MOTION_NOW)
        self.tiles["motion"].set(f"{s.motion_rms_mg}", f"threshold {s.motion_thr_mg} mg; "
                                 f"{'MOVING' if mv else 'still'}; {s.motion_events} motion events",
                                 RED if mv else None)

    def on_computed(self, d):
        self.tiles["hr"].set(fnum(d["hr"], 0), "MAX30102 estimate; compare with reference")
        r, raw = d.get("spo2_r", float("nan")), d.get("spo2_raw", float("nan"))
        if raw == raw and raw > 100.5:
            sub = (f"R {r:.2f} gives {raw:.0f} %, clipped to 100. This calibration does not match the "
                   "current sensor placement; recalibrate or pick another.")
            self.tiles["spo2"].set(fnum(d["spo2"], 0) + "*", sub, color="#ff7f0e")
        else:
            sub = (f"R {r:.2f}; " if r == r else "") + "research estimate only; not clinically validated"
            self.tiles["spo2"].set(fnum(d["spo2"], 0), sub,
                                   color=RED if d["spo2"] and d["spo2"] < 90 else None)
        self.tiles["breath"].set(fnum(d["breath"], 1), f"from {d['breath_src']}" if d["breath_src"] else
                                 "needs ~30 s of still data")
        self.tiles["posture"].set(d["posture"], f"tilt {fnum(d['tilt'], 0)} deg from upright",
                                  POSTURE_COLORS.get(d["posture"]))
        per_h = (d["apneas"] + d["hypopneas"]) / d["hours"] if d["hours"] > 0.05 else float("nan")
        self.tiles["events"].set(f"{d['events']}", f"{d['apneas']} apnea, {d['hypopneas']} hypopnea, "
                                 f"{d['desats']} SpO2 dips; {fnum(per_h)} / hour (screening only)")
        self.tiles["z"].set(fnum(d["z_mag"], 2), f"phase {fnum(d['z_ph'], 2)} deg")
        if d.get("nfv_ml") is not None and d["nfv_ml"] == d["nfv_ml"]:
            self.tiles["nfv"].u.setText("mL")
            self.tiles["nfv"].set(fnum(d["nfv_ml"], 1), f"{fnum(d['nfv'], 2)} % vs. first minute")
        else:
            self.tiles["nfv"].u.setText("% vs. 1st min")
            self.tiles["nfv"].set(fnum(d["nfv"], 2), "enter neck length and circumference for mL")
        self.tiles["ecw"].set(fnum(d["ecw"], 3), "R 200 kHz / R 5 kHz, from the last sweep")
