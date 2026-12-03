"""
datastore.py - receives packets, keeps the live buffers, logs the CSV,
detects gaps and runs the once-per-second computed readings.

Time stamps
  The device stamps every sample with its own millisecond clock. The GUI maps
  that clock to real (Unix) time with an offset:
      unix_time = device_ms / 1000 + offset
  The offset is the SMALLEST (receive_time - device_time) seen over the last
  minute of status packets. Status packets are sent the moment they are made,
  so the smallest value is the one with the least radio delay. Using a
  1-minute window lets the offset follow slow drift between the ESP32 crystal
  and the PC clock.

Gaps (Bluetooth drops)
  - Disconnect: the time from the last sample before the drop to the first
    sample after reconnecting is written as one "gap" row.
  - Lost packets while connected: the u16 sequence number jumps; a "gap" row
    records how many packets were lost.
  - Device restart: the device clock jumps backwards; logged as a gap.
  Plots break their lines at gaps instead of drawing a straight line across.
"""
from __future__ import annotations

import csv
import os
import time
from collections import deque
from datetime import datetime

import numpy as np
from PyQt5 import QtCore

import processing as P
import protocol as pr

CSV_COLUMNS = [
    "date", "time", "row_type", "mode", "rec_state", "accel_triggered",
    "ax_mg", "ay_mg", "az_mg", "motion_rms_mg",
    "hr_bpm", "spo2_pct", "ppg_red", "ppg_ir",
    "bioz_freq_hz", "bioz_i_counts", "bioz_q_counts", "z_real_ohm", "z_imag_ohm", "z_mag_ohm", "z_phase_deg",
    "cal_valid", "breath_rate_bpm", "breath_source", "posture", "tilt_deg",
    "events_total", "nfv_ml", "nfv_change_pct", "ecw_index", "note",
]


def safe_name(text: str) -> str:
    """Keep letters, digits, - and _ (spaces become _) for a file name."""
    out = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in (text or "").strip())
    return out.strip("_")[:60]


def read_metadata(path: str) -> tuple[dict, int]:
    """Metadata at the top of a recording: ({key: value}, number of '#' lines
    to skip before the CSV header). Older recordings have none: ({}, 0)."""
    meta, n = {}, 0
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for line in f:
            if not line.startswith("#"):
                break
            n += 1
            body = line[1:].strip()
            if ":" in body:
                k, v = body.split(":", 1)
                meta[k.strip()] = v.strip()
    return meta, n


def date_time_str(ut: float):
    """Unix time -> ("YYYY-mm-dd", "HH:MM:SS.mmm") in local time (the CSV's
    date and time columns)."""
    d = datetime.fromtimestamp(ut)
    return d.strftime("%Y-%m-%d"), d.strftime("%H:%M:%S.%f")[:-3]


class CsvLogger:
    """One large CSV of every channel. Rows of different types share the same
    columns; a row only fills the columns that apply to it (blank otherwise).
    row_type says what the row is: accel, bioz, sweep, vitals, ppgraw,
    computed, status, cal, gap, mark, log."""

    def __init__(self):
        self.f = None
        self.w = None
        self.path = ""
        self.rows = 0
        self._last_flush = 0.0

    def start(self, folder: str, meta: list[tuple[str, str]] | None = None) -> str:
        """New CSV, written row by row as data arrives (flushed every second),
        so the file on disk is always up to date. It opens as
        BioZ_recording_<start time>.csv and is renamed when it is stopped
        (see finish()).

        The file starts with metadata lines "# key: value" (subject, neck
        size, SpO2 calibration, firmware, start time), then the normal CSV
        header row. read_metadata() reads them back; the readers skip them."""
        self.stop()
        os.makedirs(folder, exist_ok=True)
        self.started = datetime.now()
        self.stamp = self.started.strftime("%Y%m%d_%H%M%S")
        self.path = os.path.join(folder, f"BioZ_recording_{self.stamp}.csv")
        self.f = open(self.path, "w", newline="", encoding="utf-8")
        self.f.write("# NeckBioZ recording\n")
        for k, v in (meta or []):
            self.f.write(f"# {k}: {str(v).replace(chr(10), ' ')}\n")
        self.w = csv.DictWriter(self.f, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        self.w.writeheader()
        self.rows = 0
        return self.path

    def finish(self, name: str) -> str:
        """Close the file and rename it BioZ_<name>_<start time>.csv. Returns
        the final path (unchanged if the name is empty or renaming fails)."""
        self.stop()
        safe = safe_name(name)
        if not self.path or not safe:
            return self.path
        folder = os.path.dirname(self.path)
        new = os.path.join(folder, f"BioZ_{safe}_{self.stamp}.csv")
        k = 2
        while os.path.exists(new) and os.path.abspath(new) != os.path.abspath(self.path):
            new = os.path.join(folder, f"BioZ_{safe}_{self.stamp}_{k}.csv")
            k += 1
        try:
            os.replace(self.path, new)
            self.path = new
        except OSError:
            pass
        return self.path

    def stop(self):
        if self.f:
            self.f.close()
        self.f = self.w = None

    @property
    def active(self):
        return self.w is not None

    def write(self, row: dict):
        if not self.w:
            return
        ut = row.get("unix_time")
        if ut is not None:
            row["date"], row["time"] = date_time_str(ut)
        self.w.writerow(row)
        self.rows += 1
        now = time.time()
        if now - self._last_flush > 1.0:
            self.f.flush()
            self._last_flush = now


class Ring:
    """Fixed-capacity columns stored in preallocated numpy arrays (a ring
    buffer: once full, each new sample overwrites the oldest one).

    Reading a time window uses a binary search on the time column, so cost
    grows with the window being read, not with the whole buffer. That keeps
    a long buffer (KEEP_S) cheap for the 10 Hz live plots."""

    def __init__(self, fields, maxlen):
        self.fields = fields
        self.cap = int(maxlen)
        self.buf = {f: np.full(self.cap, np.nan) for f in fields}
        self.n = 0          # samples held (<= cap)
        self.head = 0       # index where the next sample goes
        self.sorted = True  # time column non-decreasing (False after a device clock jump)
        self._last_t = -np.inf
        self._since_jump = 0

    def append(self, **kw):
        h = self.head
        for f in self.fields:
            v = kw.get(f, np.nan)
            self.buf[f][h] = np.nan if v is None else v
        t = kw.get("t")
        if t is not None:
            if t < self._last_t:
                self.sorted = False
                self._since_jump = 0
            self._last_t = t
        if not self.sorted:
            self._since_jump += 1
            if self._since_jump >= self.cap:   # the out-of-order sample has been overwritten
                self.sorted = True
        self.head = (h + 1) % self.cap
        self.n = min(self.n + 1, self.cap)

    def _ordered(self, f):
        """Column f oldest -> newest (a view when the buffer has not wrapped)."""
        a = self.buf[f]
        if self.n < self.cap:
            return a[:self.n]
        return np.concatenate((a[self.head:], a[:self.head]))

    def _slice(self, since, until):
        t = self._ordered("t")
        if not self.sorted:
            m = np.ones(len(t), bool)
            if since is not None:
                m &= t >= since
            if until is not None:
                m &= t <= until
            return m
        i0 = 0 if since is None else int(np.searchsorted(t, since, "left"))
        i1 = len(t) if until is None else int(np.searchsorted(t, until, "right"))
        return slice(i0, i1)

    def arr(self, f, since=None, until=None):
        """Column f (copy), optionally limited to since <= t <= until."""
        a = self._ordered(f)
        if since is None and until is None:
            return a.copy()
        return a[self._slice(since, until)].copy()

    def cols(self, *fs, since=None, until=None):
        """Several columns over the same time range (one search)."""
        sel = None if since is None and until is None else self._slice(since, until)
        return [self._ordered(f)[sel].copy() if sel is not None else self._ordered(f).copy() for f in fs]

    def t_range(self):
        if self.n == 0:
            return None
        t = self._ordered("t")
        return float(np.nanmin(t)), float(np.nanmax(t))

    def __len__(self):
        return self.n

    def clear(self):
        self.n = self.head = 0
        self.sorted = True
        self._last_t = -np.inf


class DataStore(QtCore.QObject):
    status_changed = QtCore.pyqtSignal(object)
    info_changed = QtCore.pyqtSignal(object)
    log_message = QtCore.pyqtSignal(str)
    sweep_done = QtCore.pyqtSignal(object)
    computed = QtCore.pyqtSignal(object)
    recording_changed = QtCore.pyqtSignal(str)

    KEEP_S = 300  # seconds of raw data kept in memory (live plots + paused scroll-back)

    def __init__(self, record_folder: str):
        super().__init__()
        self.record_folder = record_folder
        self.auto_record = False        # recording starts only with Home > Start recording
        self.subject_id = ""
        self.log = CsvLogger()
        self.reset_session()

    # ------------------------------------------------------------- session --
    def reset_session(self):
        self.status: pr.Status | None = None
        self.info: pr.Info | None = None
        self.cal: dict[int, pr.CalCoef] = {}
        self.offset = None
        self._offset_cands = deque(maxlen=60)
        self.last_seq = None
        self.last_dev_ms = None
        self.last_data_unix = None
        self.pending_gap_from = None
        self.gaps: list[tuple[float, float]] = []
        self.lost_packets = 0
        self.delay_ms = float("nan")
        n = 200 * self.KEEP_S
        self.accel = Ring(["t", "x", "y", "z"], n)
        self.bioz = Ring(["t", "i", "q", "r", "x", "mag", "ph", "moving"], n)
        self.ppg = Ring(["t", "red", "ir"], 100 * self.KEEP_S)
        self.motion = Ring(["t", "rms", "thr"], 4 * self.KEEP_S)
        self.vitals_t, self.hr, self.spo2 = [], [], []
        self.vitals_r = []      # ratio of ratios behind each raw-PPG SpO2 (NaN for device-reported SpO2)
        self.sweeps: list[dict] = []
        self._sweep_acc: dict[int, dict] = {}
        self.trend_t, self.trend_r, self.trend_mag, self.trend_moving, self.trend_posture = [], [], [], [], []
        self.ecw_t, self.ecw_idx = [], []
        self.br_t, self.br_val, self.br_src = [], [], []
        self.posture_t, self.posture_lbl = [], []
        self.events: list[dict] = []
        self.desats: list[dict] = []
        self.marks: list[tuple[float, str]] = []
        self.latest = dict(hr=None, spo2=None, spo2_r=float("nan"), spo2_raw=float("nan"), breath=float("nan"), breath_src="", posture="Unknown",
                           tilt=float("nan"), z_mag=float("nan"), z_ph=float("nan"), nfv=float("nan"), nfv_ml=float("nan"),
                           ecw=float("nan"), events=0, apneas=0, hypopneas=0, desats=0, hours=0.0)
        self.session_start = time.time()
        self.nfv_baseline_r = None
        # neck size for the Gavrilovic NFV equation (cm); kept across sessions
        self.neck_len_cm = getattr(self, "neck_len_cm", 0.0)
        self.neck_circ_cm = getattr(self, "neck_circ_cm", 0.0)
        # SpO2 = A - B R; chosen on the Home tab (110, 25 = uncalibrated)
        self.spo2_a = getattr(self, "spo2_a", P.SPO2_A_DEFAULT)
        self.spo2_b = getattr(self, "spo2_b", P.SPO2_B)
        self.spo2_c = getattr(self, "spo2_c", 0.0)     # quadratic term (0 = line)
        self.spo2_cal_name = getattr(self, "spo2_cal_name", "No calibration (textbook 110 - 25 R)")
        self._last_trend = 0.0
        self._last_events = 0.0

    # --------------------------------------------------------- recording --
    def metadata(self) -> list[tuple[str, str]]:
        cm = lambda v: f"{v:.1f} cm" if v else "not set"
        info = self.info
        return [
            ("start_time", datetime.now().astimezone().isoformat(timespec="seconds")),
            ("subject_id", self.subject_id or "not set"),
            ("neck_length", cm(self.neck_len_cm)),
            ("neck_circumference", cm(self.neck_circ_cm)),
            ("spo2_calibration", self.spo2_cal_name),
            ("spo2_equation", f"SpO2 = {self.spo2_a:.3f} - {self.spo2_b:g} R + {self.spo2_c:g} R^2"),
            ("firmware", info.fw if info else "unknown (not connected yet)"),
            ("max30009_part_id", f"0x{info.part_id:02X}" if info else "unknown"),
            ("bioz_freqs_khz", ", ".join(f"{f / 1000:.1f}" for f in info.freqs_hz) if info else "unknown"),
        ]

    def start_recording(self):
        p = self.log.start(self.record_folder, self.metadata())
        self.recording_changed.emit(p)
        return p

    def stop_recording(self, name: str = "") -> str:
        """Stop and, if a name is given, rename to BioZ_<name>_<start>.csv."""
        if not self.log.active:
            return ""
        p = self.log.finish(name)
        self.recording_changed.emit("")
        return p

    def set_neck_size(self, length_cm: float, circ_cm: float):
        """Neck length (voltage-electrode spacing) and circumference for NFV."""
        self.neck_len_cm, self.neck_circ_cm = float(length_cm), float(circ_cm)
        self._row(time.time(), None, "log",
                  note=f"neck size L={self.neck_len_cm:.1f} cm C={self.neck_circ_cm:.1f} cm (NFV, Gavrilovic 2015)")

    def set_spo2_model(self, a: float, b: float, name: str, c: float = 0.0):
        """Use SpO2 = a - b R + c R^2 from now on AND re-compute every raw-PPG
        SpO2 already in memory, so plots and events show one consistent calibration."""
        self.spo2_a, self.spo2_b, self.spo2_c, self.spo2_cal_name = float(a), float(b), float(c), name
        r = np.asarray(self.vitals_r, float)
        if len(r):
            new = np.clip(P.spo2_curve(r, self.spo2_a, self.spo2_b, self.spo2_c), 0, 100)
            old = np.asarray(self.spo2, float)
            self.spo2 = list(np.where(np.isfinite(r), new, old))
            if np.isfinite(r[-1]):
                self.latest["spo2"] = round(float(new[-1]))
                self.latest["spo2_raw"] = float(P.spo2_curve(r[-1], self.spo2_a, self.spo2_b, self.spo2_c))
        self._row(time.time(), None, "log",
                  note=f"SpO2 calibration '{name}': SpO2 = {self.spo2_a:.3f} - {self.spo2_b:g} R + {self.spo2_c:g} R^2")

    def recompute_derived(self):
        """Re-apply current settings (neck size) to the latest values now,
        instead of waiting for the next 10 s trend point. Used by Refresh."""
        if self.trend_r:
            rm = self.trend_r[-1]
            self.latest["nfv_ml"] = float(P.nfv_ml(rm, self.neck_len_cm, self.neck_circ_cm))
            if self.nfv_baseline_r:
                self.latest["nfv"] = float(P.nfv_change_pct(rm, self.nfv_baseline_r))

    def add_mark(self, text: str):
        t = time.time()
        self.marks.append((t, text))
        self._row(t, None, "mark", note=text)

    # ------------------------------------------------------- connection ---
    def on_connected(self):
        self.last_seq = None
        if self.last_data_unix is not None:
            self.pending_gap_from = self.last_data_unix
        if self.auto_record and not self.log.active:
            self.start_recording()

    def on_disconnected(self):
        self.pending_gap_from = self.last_data_unix
        self.log_message.emit("Disconnected; the gap will be logged when data resumes")

    # ------------------------------------------------------------ helpers --
    def to_unix(self, dev_ms):
        return dev_ms / 1000.0 + (self.offset if self.offset is not None else 0.0)

    def _ctx(self):
        s = self.status
        if not s:
            return {}
        return dict(mode=pr.MODE_NAMES.get(s.mode, s.mode), rec_state=pr.REC_NAMES.get(s.rec_state, s.rec_state),
                    accel_triggered=int(s.flag(pr.ST_ACCEL_TRIG)))

    def _row(self, unix_t, dev_ms, row_type, **kw):
        if not self.log.active:
            return
        row = dict(unix_time=unix_t, device_ms=dev_ms if dev_ms is not None else "", row_type=row_type)
        row.update(self._ctx())
        row.update(kw)
        self.log.write(row)

    def _gap(self, start, end, note):
        self.gaps.append((start, end))
        self._row(start, None, "gap", note=f"{note}; gap {end - start:.1f} s until "
                                           f"{datetime.fromtimestamp(end).strftime('%H:%M:%S')}")
        self.log_message.emit(f"Gap logged: {note} ({end - start:.1f} s)")

    def _mark_data(self, unix_t):
        if self.pending_gap_from is not None and unix_t > self.pending_gap_from:
            self._gap(self.pending_gap_from, unix_t, "Bluetooth disconnected")
            self.pending_gap_from = None
        self.last_data_unix = max(self.last_data_unix or 0, unix_t)

    # --------------------------------------------------------------- input --
    def handle_packet(self, data: bytes, recv_unix: float):
        res = pr.parse(data)
        if res is None:
            return
        h, kind, val = res

        # Device restart: its clock jumped backwards.
        if self.last_dev_ms is not None and h.t_ms + 5000 < self.last_dev_ms:
            self.offset = None
            self._offset_cands.clear()
            self.pending_gap_from = self.last_data_unix
            self.last_seq = None
            self.log_message.emit("Device restarted")
            self.last_dev_ms = h.t_ms       # start tracking the new clock (else every packet looks like a restart)
        else:
            self.last_dev_ms = h.t_ms if self.last_dev_ms is None else max(self.last_dev_ms, h.t_ms)

        # Clock offset from "sent now" packets
        if kind in ("status", "log", "info", "cal", "vitals", "sweep"):
            self._offset_cands.append(recv_unix - h.t_ms / 1000.0)
            self.offset = min(self._offset_cands)
        elif self.offset is None:
            self.offset = recv_unix - h.t_ms / 1000.0

        # Lost packets while connected
        if self.last_seq is not None:
            lost = (h.seq - self.last_seq - 1) & 0xFFFF
            if 0 < lost < 5000:
                self.lost_packets += lost
                t_gap = self.to_unix(h.t_ms)
                self._gap(self.last_data_unix or t_gap, t_gap, f"{lost} Bluetooth packet(s) lost")
        self.last_seq = h.seq

        getattr(self, "_on_" + kind)(h, val, recv_unix)

    def _on_status(self, h, s: pr.Status, recv):
        changed = self.status is None or (s.mode, s.rec_state, s.flags & ~pr.ST_MOTION_NOW) != (
            self.status.mode, self.status.rec_state, self.status.flags & ~pr.ST_MOTION_NOW)
        self.status = s
        t = self.to_unix(h.t_ms)
        self.motion.append(t=t, rms=s.motion_rms_mg, thr=s.motion_thr_mg)
        if changed:
            self._row(t, h.t_ms, "status", motion_rms_mg=s.motion_rms_mg,
                      note=f"flags=0x{s.flags:04X} buffer={s.buffer_ms}ms rate={s.sample_hz_set}Hz "
                           f"thr={s.motion_thr_mg}mg")
        self.status_changed.emit(s)

    def _on_info(self, h, info: pr.Info, recv):
        self.info = info
        self.info_changed.emit(info)
        self._row(self.to_unix(h.t_ms), h.t_ms, "log",
                  note=f"INFO fw={info.fw} part=0x{info.part_id:02X} bist_err={info.bist_err} "
                       f"freqs={[round(f) for f in info.freqs_hz]}")

    def _on_cal(self, h, c: pr.CalCoef, recv):
        self.cal[c.freq_idx] = c
        self._row(self.to_unix(h.t_ms), h.t_ms, "cal", bioz_freq_hz=c.freq_hz, cal_valid=int(c.ok),
                  note=f"rcal={c.rcal_ohm:.2f} Ioff={c.i_off:.3f} Qoff={c.q_off:.3f} Icoef={c.i_coef:.5f} "
                       f"Qcoef={c.q_coef:.5f} Iph={c.i_ph_deg:.3f} Qph={c.q_ph_deg:.3f}")

    def _on_log(self, h, text, recv):
        self.log_message.emit(text)
        self._row(self.to_unix(h.t_ms), h.t_ms, "log", note=text)

    def _delay(self, newest_dev_ms, recv):
        if self.offset is None:
            return
        d = (recv - self.to_unix(newest_dev_ms)) * 1000.0
        self.delay_ms = d if not np.isfinite(self.delay_ms) else 0.8 * self.delay_ms + 0.2 * d

    def _on_accel(self, h, samples, recv):
        moving = self.status.flag(pr.ST_MOTION_NOW) if self.status else False
        for t_ms, x, y, z in samples:
            t = self.to_unix(t_ms)
            self._mark_data(t)
            self.accel.append(t=t, x=x, y=y, z=z)
            self._row(t, t_ms, "accel", ax_mg=x, ay_mg=y, az_mg=z)
        if samples:
            self._delay(samples[-1][0], recv)
        self._moving_now = moving

    def _z(self, fidx, i_cnt, q_cnt):
        if not self.info:
            return i_cnt, q_cnt, float("nan"), float("nan"), float("nan"), float("nan")
        io = P.counts_to_ohm(i_cnt, self.info.ipk_a, self.info.gain_vv, self.info.vref_v)
        qo = P.counts_to_ohm(q_cnt, self.info.ipk_a, self.info.gain_vv, self.info.vref_v)
        r, x, mag, ph = P.apply_calibration(io, qo, self.cal.get(fidx))
        return io, qo, float(r), float(x), float(mag), float(ph)

    def _freq(self, fidx):
        if self.info and fidx < len(self.info.freqs_hz):
            return self.info.freqs_hz[fidx]
        return float("nan")

    def _on_bioz(self, h, val, recv):
        fidx, samples = val
        moving = bool(self.status and self.status.flag(pr.ST_MOTION_NOW))
        cal_ok = int(bool(self.cal.get(fidx) and self.cal[fidx].ok))
        f_hz = self._freq(fidx)
        for t_ms, ic, qc in samples:
            t = self.to_unix(t_ms)
            self._mark_data(t)
            _, _, r, x, mag, ph = self._z(fidx, ic, qc)
            self.bioz.append(t=t, i=ic, q=qc, r=r, x=x, mag=mag, ph=ph, moving=float(moving))
            self._row(t, t_ms, "bioz", bioz_freq_hz=f"{f_hz:.0f}", bioz_i_counts=f"{ic:.2f}",
                      bioz_q_counts=f"{qc:.2f}", z_real_ohm=f"{r:.4f}", z_imag_ohm=f"{x:.4f}",
                      z_mag_ohm=f"{mag:.4f}", z_phase_deg=f"{ph:.3f}", cal_valid=cal_ok)
            self.latest["z_mag"], self.latest["z_ph"] = mag, ph
        if samples:
            self._delay(samples[-1][0], recv)

    def _on_ppgraw(self, h, samples, recv):
        for t_ms, red, ir in samples:
            t = self.to_unix(t_ms)
            self._mark_data(t)
            self.ppg.append(t=t, red=red, ir=ir)
            self._row(t, t_ms, "ppgraw", ppg_red=red, ppg_ir=ir)

    def _on_vitals(self, h, val, recv):
        hr, spo2 = val
        t = self.to_unix(h.t_ms)
        self._mark_data(t)
        self.vitals_t.append(t)
        self.vitals_r.append(np.nan)
        self.hr.append(hr if hr is not None else np.nan)
        self.spo2.append(spo2 if spo2 is not None else np.nan)
        self.latest["hr"], self.latest["spo2"] = hr, spo2
        self._row(t, h.t_ms, "vitals", hr_bpm=hr if hr is not None else "", spo2_pct=spo2 if spo2 is not None else "")

    def _on_sweep(self, h, d, recv):
        t = self.to_unix(h.t_ms)
        io, qo, r, x, mag, ph = self._z(d["freq_idx"], d["i"], d["q"])
        acc = self._sweep_acc.setdefault(d["sweep_id"], dict(t=t, points={}))
        acc["points"][d["freq_idx"]] = dict(f=d["freq_hz"], r=r, x=x, mag=mag, ph=ph, n=d["n"], t=t)
        self._row(t, h.t_ms, "sweep", bioz_freq_hz=f"{d['freq_hz']:.0f}", bioz_i_counts=f"{d['i']:.2f}",
                  bioz_q_counts=f"{d['q']:.2f}", z_real_ohm=f"{r:.4f}", z_imag_ohm=f"{x:.4f}",
                  z_mag_ohm=f"{mag:.4f}", z_phase_deg=f"{ph:.3f}",
                  cal_valid=int(bool(self.cal.get(d['freq_idx']) and self.cal[d['freq_idx']].ok)),
                  note=f"sweep {d['sweep_id']} n={d['n']}")
        if d["last"]:
            sw = self._sweep_acc.pop(d["sweep_id"])
            sw["id"] = d["sweep_id"]
            pts = sw["points"]
            if pts:
                lo, hi = pts[min(pts)], pts[max(pts)]
                if lo["r"] and np.isfinite(lo["r"]) and lo["r"] != 0:
                    sw["ecw"] = float(P.ecw_fraction_index(lo["r"], hi["r"]))
                    self.ecw_t.append(sw["t"])
                    self.ecw_idx.append(sw["ecw"])
                    self.latest["ecw"] = sw["ecw"]
            self.sweeps.append(sw)
            self.sweep_done.emit(sw)

    def sweep_span(self, sw):
        """(start, end) in Unix s of the gap a sweep made in the 50 kHz stream:
        last stream sample before the first sweep point was measured, to the
        first stream sample after the last point. Falls back to estimates
        (2.2 s per point, 0.8 s to restart) until the stream data is there."""
        if "span" in sw:
            return sw["span"]
        ts = [p["t"] for p in sw["points"].values() if "t" in p]
        if not ts:
            return None
        first, last = min(ts), max(ts)
        t0 = first - 2.2
        before = self.bioz.arr("t", since=first - 15, until=first)
        if len(before):
            t0 = float(before[-1])
        after = self.bioz.arr("t", since=last, until=last + 15)
        if len(after):
            sw["span"] = (t0, float(after[0]))        # resolved: cache it
            return sw["span"]
        return t0, last + 0.8

    # ---------------------------------------------------------- computed --
    def compute(self):
        """Once per second: breathing rate, posture, trend, events."""
        now = time.time()
        if self.last_data_unix is None:
            return
        t_end = self.last_data_unix
        out = {}

        # Posture from the last 2 s of acceleration (gravity = the average)
        ta = self.accel.arr("t", since=t_end - 2)
        if len(ta) > 2:
            gx, gy, gz = (np.nanmean(self.accel.arr(a, since=t_end - 2)) for a in "xyz")
            lbl, tilt = P.posture_from_gravity(gx, gy, gz)
            self.latest["posture"], self.latest["tilt"] = lbl, tilt
            if not self.posture_lbl or self.posture_lbl[-1] != lbl:
                self.posture_t.append(t_end)
                self.posture_lbl.append(lbl)

        # Breathing: prefer 50 kHz impedance, else accelerometer
        rate, src = float("nan"), ""
        tb = self.bioz.arr("t", since=t_end - 60)
        if len(tb) > 20 and t_end - tb[-1] < 5:
            tu, zu, fs = P.uniform_resample(tb, self.bioz.arr("r", since=t_end - 60))
            if fs > 1:
                resp = P.respiration_signal(zu, fs)
                rate, q = P.dominant_rate_bpm(resp[-int(30 * fs):], fs)
                src = "BioZ" if q >= 3 else ""
                rate = rate if q >= 3 else float("nan")
        if not src:
            ta = self.accel.arr("t", since=t_end - 60)
            moving = self.status.flag(pr.ST_MOTION_NOW) if self.status else False
            if len(ta) > 100 and not moving:
                fs = 1.0 / np.median(np.diff(ta))
                resp = P.accel_respiration(*(self.accel.arr(a, since=t_end - 60) for a in "xyz"), fs)
                r2, q = P.dominant_rate_bpm(resp[-int(30 * fs):], fs)
                if q >= 3:
                    rate, src = r2, "Accel"
        self.latest["breath"], self.latest["breath_src"] = rate, src
        self.br_t.append(t_end)
        self.br_val.append(rate)
        self.br_src.append(src)

        # Raw-PPG HR/SpO2 (bare MAX30102 only)
        tp = self.ppg.arr("t", since=t_end - 10)
        if len(tp) > 200:
            fs = 1.0 / np.median(np.diff(tp))
            hr, spo2, ratio = P.ppg_hr_spo2(self.ppg.arr("red", since=t_end - 10),
                                            self.ppg.arr("ir", since=t_end - 10), fs,
                                            spo2_a=self.spo2_a, spo2_b=self.spo2_b, spo2_c=self.spo2_c,
                                            return_ratio=True)
            self.latest["hr"] = None if np.isnan(hr) else round(hr)
            self.latest["spo2"] = None if np.isnan(spo2) else round(spo2)
            # unclipped A - B R: shows when a calibration puts every reading above 100 %
            self.latest["spo2_r"] = ratio
            self.latest["spo2_raw"] = P.spo2_curve(ratio, self.spo2_a, self.spo2_b, self.spo2_c)
            self.vitals_t.append(t_end)
            self.vitals_r.append(ratio)
            self.hr.append(hr)
            self.spo2.append(spo2)

        # 10-second impedance trend (motion excluded) -> neck fluid change
        if now - self._last_trend >= 10:
            self._last_trend = now
            tb = self.bioz.arr("t", since=t_end - 10)
            if len(tb) > 5:
                still = self.bioz.arr("moving", since=t_end - 10) < 0.5
                r = self.bioz.arr("r", since=t_end - 10)
                mag = self.bioz.arr("mag", since=t_end - 10)
                use = still if still.sum() > 5 else np.ones_like(still, bool)
                rm = float(np.nanmedian(r[use]))
                self.trend_t.append(t_end)
                self.trend_r.append(rm)
                self.trend_mag.append(float(np.nanmedian(mag[use])))
                self.trend_moving.append(float(1 - still.mean()))
                self.trend_posture.append(self.latest["posture"])
                if self.nfv_baseline_r is None and len(self.trend_r) >= 6:   # first minute = baseline
                    self.nfv_baseline_r = float(np.nanmedian(self.trend_r[:6]))
                if self.nfv_baseline_r:
                    self.latest["nfv"] = float(P.nfv_change_pct(rm, self.nfv_baseline_r))
                self.latest["nfv_ml"] = float(P.nfv_ml(rm, self.neck_len_cm, self.neck_circ_cm))

        # Breathing events on the last 5 minutes, every 5 s
        if now - self._last_events >= 5:
            self._last_events = now
            self._update_events(t_end)

        hrs = max((t_end - self.session_start) / 3600.0, 1e-6)
        self.latest["hours"] = hrs
        self._row(t_end, None, "computed", breath_rate_bpm=_fmt(rate), breath_source=src,
                  posture=self.latest["posture"], tilt_deg=_fmt(self.latest["tilt"]),
                  events_total=self.latest["events"], nfv_change_pct=_fmt(self.latest["nfv"]),
                  nfv_ml=_fmt(self.latest["nfv_ml"], 1),
                  ecw_index=_fmt(self.latest["ecw"]),
                  motion_rms_mg=self.status.motion_rms_mg if self.status else "")
        out.update(self.latest)
        self.computed.emit(out)

    def _update_events(self, t_end):
        tb = self.bioz.arr("t", since=t_end - 300)
        if len(tb) < 50:
            return
        tu, ru, fs = P.uniform_resample(tb, self.bioz.arr("r", since=t_end - 300))
        if fs <= 1 or len(tu) < fs * 60:
            return
        resp = P.respiration_signal(ru, fs)
        vt = np.array(self.vitals_t)
        vs = np.array(self.spo2, dtype=float)
        new = P.detect_breathing_events(tu, resp, fs, vt, vs)
        for ev in new:
            if ev["end"] > t_end - 2:       # still ongoing, wait until it ends
                continue
            if any(abs(ev["start"] - e["start"]) < 5 for e in self.events):
                continue
            self.events.append(ev)
            self._row(ev["start"], None, "computed", note=f"EVENT {ev['kind']} {ev['end'] - ev['start']:.0f} s "
                                                          f"depth {ev['depth'] * 100:.0f}%")
            self.log_message.emit(f"Possible {ev['kind']} ({ev['end'] - ev['start']:.0f} s)")
        if len(vt) > 3:
            self.desats = P.detect_desaturations(vt, vs)
        self.latest["apneas"] = sum(e["kind"] == "apnea" for e in self.events)
        self.latest["hypopneas"] = sum(e["kind"].startswith("hypopnea") for e in self.events)
        self.latest["events"] = len(self.events)
        self.latest["desats"] = len(self.desats)


def _fmt(v, nd=3):
    try:
        return "" if v is None or not np.isfinite(v) else f"{v:.{nd}f}"
    except TypeError:
        return v
