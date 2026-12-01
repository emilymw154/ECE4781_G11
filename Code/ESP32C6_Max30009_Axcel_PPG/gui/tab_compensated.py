"""
tab_compensated.py - Compensated tab: signals corrected for movement and
posture, one plot per sub-tab.

  1 Respiration      breathing from neck impedance, before and after NLMS
                     motion cancellation (accelerometer as the reference)
  2 Neck impedance   10 s trend points coloured by sleep position; points
                     recorded while moving are excluded (hollow grey)
  3 HR / SpO2        readings taken during movement are flagged (grey),
                     because PPG is very sensitive to motion
  4 Fluid index      neck fluid change % (from 50 kHz R) and the ECW index
                     (from sweeps)
  5 Apnea events     breathing amplitude with apnea / hypopnea candidates and
                     SpO2 dips shaded

Everything here is recomputed every 2 s from the last "Window" of data while
this tab is open, using the functions in processing.py.
"""
from __future__ import annotations

import time

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtWidgets

import processing as P
from equations import beside
from plots import C, POSTURE_COLORS, Regions, curve, make_plot, pause_box, set_curve, window_combo


class CompensatedTab(QtWidgets.QWidget):
    def __init__(self, app):
        super().__init__()
        self.store = app.store
        v = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Window:"))
        self.win = window_combo(300)
        top.addWidget(self.win)
        self.pause = pause_box(self.store.KEEP_S)
        self._paused_done = set()          # sub-tabs already computed over the full history
        self.pause.toggled.connect(lambda _: self._paused_done.clear())
        top.addWidget(self.pause)
        self.info = QtWidgets.QLabel("")
        top.addWidget(self.info, 1)
        v.addLayout(top)
        self.tabs = QtWidgets.QTabWidget()
        v.addWidget(self.tabs, 1)

        # 1 respiration
        self.p1 = make_plot("Breathing from neck impedance (band-pass 0.1 - 0.7 Hz)", "R change", "Ohm")
        self.c1_raw = curve(self.p1, "#bbbbbb", "before motion cancellation", 1.0)
        self.c1_cmp = curve(self.p1, C["comp"], "after NLMS motion cancellation", 1.5)
        self.r1 = Regions(self.p1)
        self.tabs.addTab(beside(self.p1, "comp_resp"), "1  Respiration (motion-compensated)")

        # 2 impedance by posture
        self.p2 = make_plot("Neck resistance trend by sleep position (movement excluded)", "R", "Ohm")
        self.s2 = {}
        for name, col in POSTURE_COLORS.items():
            self.s2[name] = self.p2.plot([], [], pen=None, symbol="o", symbolSize=7, symbolBrush=col,
                                         symbolPen=None, name=name)
        self.s2_moving = self.p2.plot([], [], pen=None, symbol="o", symbolSize=7, symbolBrush=None,
                                      symbolPen=pg.mkPen("#999"), name="excluded (moving)")
        self.tabs.addTab(beside(self.p2, "comp_posture"), "2  Neck impedance (motion-gated)")

        # 3 HR / SpO2
        w3 = QtWidgets.QWidget()
        l3 = QtWidgets.QVBoxLayout(w3)
        self.p3a = make_plot("Heart rate (grey = taken during movement)", "beats/min")
        self.p3b = make_plot("SpO2 (grey = taken during movement)", "%")
        self.p3b.setXLink(self.p3a)
        self.c3_hr = self.p3a.plot([], [], pen=pg.mkPen(C["hr"]), symbol="o", symbolSize=6, symbolBrush=C["hr"],
                                   name="still", connect="finite")
        self.c3_hrm = self.p3a.plot([], [], pen=None, symbol="o", symbolSize=6, symbolBrush="#aaa", name="moving")
        self.c3_sp = self.p3b.plot([], [], pen=pg.mkPen(C["spo2"]), symbol="s", symbolSize=6,
                                   symbolBrush=C["spo2"], name="still", connect="finite")
        self.c3_spm = self.p3b.plot([], [], pen=None, symbol="s", symbolSize=6, symbolBrush="#aaa", name="moving")
        l3.addWidget(beside(self.p3a, "comp_hr"))
        l3.addWidget(beside(self.p3b, "comp_spo2"))
        self.tabs.addTab(w3, "3  HR / SpO2 (motion-gated)")

        # 4 fluid
        w4 = QtWidgets.QWidget()
        l4 = QtWidgets.QVBoxLayout(w4)
        self.p4a = make_plot("Neck fluid volume, extracellular (Gavrilovic et al. 2015, 50 kHz R)", "NFV", "mL")
        self.c4 = curve(self.p4a, C["nfv"], "NFV", 1.5, symbol="o")
        self.p4a.getAxis("left").enableAutoSIPrefix(False)      # keep "mL", never "kmL"
        self.p4b = make_plot("ECW index (R high / R low frequency)", "")
        self.p4b.setXLink(self.p4a)
        self.c4e = curve(self.p4b, C["ecw"], "ECW index", 1.5, symbol="o")
        l4.addWidget(beside(self.p4a, "comp_nfv"))
        l4.addWidget(beside(self.p4b, "comp_ecw"))
        self.tabs.addTab(w4, "4  Fluid index")

        # 5 events
        w5 = QtWidgets.QWidget()
        l5 = QtWidgets.QVBoxLayout(w5)
        self.p5 = make_plot("Breathing and events (red = apnea, orange = hypopnea, light = unconfirmed)", "Ohm")
        self.c5 = curve(self.p5, C["resp"], "breathing", 1.0)
        self.c5e = curve(self.p5, C["env"], "breath amplitude", 1.5)
        self.r5 = Regions(self.p5)
        self.p5b = make_plot("SpO2 (blue bands = desaturation >= 3 %)", "%")
        self.p5b.setXLink(self.p5)
        self.c5s = self.p5b.plot([], [], pen=pg.mkPen(C["spo2"]), symbol="s", symbolSize=5,
                                 symbolBrush=C["spo2"], connect="finite")
        self.r5b = Regions(self.p5b)
        self.ev_lbl = QtWidgets.QLabel("")
        l5.addWidget(beside(self.p5, "comp_events"), 2)
        l5.addWidget(beside(self.p5b, "comp_desat"), 1)
        l5.addWidget(self.ev_lbl)
        self.tabs.addTab(w5, "5  Apnea events")
        self._last = 0.0

    # ------------------------------------------------------------ helpers --
    def _moving_at(self, t):
        """True where motion RMS was above the threshold within +-3 s."""
        st = self.store
        tm, rms, thr = st.motion.arr("t"), st.motion.arr("rms"), st.motion.arr("thr")
        if len(tm) == 0 or len(t) == 0:
            return np.zeros(len(t), bool)
        mv = (rms > thr).astype(float)
        mv = np.maximum(mv, np.r_[mv[1:], 0])          # widen by one status tick each side
        mv = np.maximum(mv, np.r_[0, mv[:-1]])
        return np.interp(t, tm, mv, left=0, right=0) > 0.5

    def refresh(self):
        st = self.store
        k = self.tabs.currentIndex()
        paused = self.pause.isChecked()
        if paused:
            # Compute each sub-tab once over everything still in memory, then
            # leave it alone so the user can pan and zoom through it.
            if k in self._paused_done:
                return
            self._paused_done.add(k)
        elif time.time() - self._last < 2.0:
            return
        self._last = time.time()
        now = st.last_data_unix or time.time()
        if paused:
            rng = st.bioz.t_range() or st.accel.t_range()
            since = rng[0] if rng else now - self.win.currentData()
        else:
            since = now - self.win.currentData()
        t0 = time.perf_counter()
        [self._resp, self._posture, self._vitals, self._fluid, self._events][k](since, now)
        self.info.setText(f"computed in {1000 * (time.perf_counter() - t0):.0f} ms"
                          + (" (whole history, paused)" if paused else ""))
        if not paused:
            for p in (self.p1, self.p3a, self.p4a, self.p5, self.p2):
                p.setXRange(since, now, padding=0.01)

    def _resp(self, since, now):
        st = self.store
        tb = st.bioz.arr("t", since)
        if len(tb) < 50:
            return
        tu, ru, fs = P.uniform_resample(tb, st.bioz.arr("r", since))
        if fs <= 1:
            return
        raw = P.respiration_signal(ru, fs)
        ta = st.accel.arr("t", since)
        refs = [np.interp(tu, ta, st.accel.arr(a, since)) for a in "xyz"] if len(ta) > 10 else None
        if refs is not None:
            refs = [P.butter_filter(r, fs, 0.05, min(5.0, 0.45 * fs)) for r in refs]
            cmp_, _ = P.nlms_cancel(raw, refs)
        else:
            cmp_ = raw
        nan = ~np.isfinite(ru)
        raw, cmp_ = np.where(nan, np.nan, raw), np.where(nan, np.nan, cmp_)
        set_curve(self.c1_raw, tu, raw)
        set_curve(self.c1_cmp, tu, cmp_)
        mv = self._moving_at(tu)
        edges = np.diff(mv.astype(int), prepend=0, append=0)
        spans = [(tu[s], tu[min(e, len(tu) - 1)], "triggered") for s, e in
                 zip(np.where(edges == 1)[0], np.where(edges == -1)[0])]
        self.r1.set(spans)

    def _posture(self, since, now):
        st = self.store
        t = np.array(st.trend_t)
        if len(t) == 0:
            return
        r = np.array(st.trend_r)
        mv = np.array(st.trend_moving) > 0.2
        po = np.array(st.trend_posture)
        for name, sc in self.s2.items():
            m = (po == name) & ~mv
            sc.setData(t[m], r[m])
        self.s2_moving.setData(t[mv], r[mv])

    def _vitals(self, since, now):
        st = self.store
        t = np.array(st.vitals_t)
        if len(t) == 0:
            return
        hr, sp = np.array(st.hr, float), np.array(st.spo2, float)
        mv = self._moving_at(t)
        self.c3_hr.setData(t, np.where(mv, np.nan, hr), connect="finite")
        self.c3_hrm.setData(t[mv], hr[mv])
        self.c3_sp.setData(t, np.where(mv, np.nan, sp), connect="finite")
        self.c3_spm.setData(t[mv], sp[mv])

    def _fluid(self, since, now):
        st = self.store
        if st.trend_t:
            t = np.array(st.trend_t)
            r = np.array(st.trend_r)
            ml = P.nfv_ml(r, st.neck_len_cm, st.neck_circ_cm)
            if np.isfinite(ml).any():
                self.p4a.setLabel("left", "NFV", units="mL")
                self.p4a.setTitle("Neck fluid volume, extracellular (Gavrilovic et al. 2015, 50 kHz R)", size="10pt")
                set_curve(self.c4, t, ml, max_gap_s=60)
            elif st.nfv_baseline_r:
                self.p4a.setLabel("left", "change", units="%")
                self.p4a.setTitle("Neck fluid change vs. first minute (enter neck size on Home for mL)", size="10pt")
                set_curve(self.c4, t, P.nfv_change_pct(r, st.nfv_baseline_r), max_gap_s=60)
        if st.ecw_t:
            self.c4e.setData(np.array(st.ecw_t), np.array(st.ecw_idx))

    def _events(self, since, now):
        st = self.store
        tb = st.bioz.arr("t", since)
        if len(tb) >= 50:
            tu, ru, fs = P.uniform_resample(tb, st.bioz.arr("r", since))
            if fs > 1:
                resp = P.respiration_signal(ru, fs)
                env = P.breathing_envelope(resp, fs)
                nan = ~np.isfinite(ru)
                set_curve(self.c5, tu, np.where(nan, np.nan, resp))
                set_curve(self.c5e, tu, np.where(nan, np.nan, env))
        self.r5.set([(e["start"], e["end"], e["kind"]) for e in st.events if e["end"] >= since])
        vt = np.array(st.vitals_t)
        if len(vt):
            self.c5s.setData(vt, np.array(st.spo2, float), connect="finite")
        self.r5b.set([(d["start"], d["end"], "desaturation") for d in st.desats if d["end"] >= since])
        L = st.latest
        self.ev_lbl.setText(f"Session: {L['apneas']} apnea, {L['hypopneas']} hypopnea candidates, {L['desats']} "
                            f"SpO2 dips over {L['hours'] * 60:.0f} min. Rules adapted from AASM (Berry et al. 2012) "
                            "for a neck-impedance proxy; screening only, not validated against PSG.")
