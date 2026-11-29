#!/usr/bin/env python3
"""
BioWearable live monitor  -  Bluetooth LE (default) or USB serial (fallback).

Shows:
  * Accelerometer X/Y/Z waveform
  * Heart rate and SpO2:
      - SEN0344 module (default): the module's own values, plus 2-minute trends.
        This board has no raw red/IR output.
      - bare MAX30102 (PPG_RAW_MAX30102 1 in the sketch): red and IR raw and
        pulse (AC) waveforms, with HR/SpO2 estimated here from them.
  * Signal-quality warnings: sensor missing, no finger, saturation, motion
  * Pause (freeze the display) and Record (save CSV files)

Install (once):
    py -m pip install bleak pyserial pyqtgraph PyQt5 numpy

Run:
    py biowearable_monitor.py                  Bluetooth LE (finds "BioWearable")
    py biowearable_monitor.py --serial         USB serial, auto-detect port
    py biowearable_monitor.py --serial COM4    USB serial, specific port
  (USB serial needs  #define STREAM_SERIAL 1  in the sketch, and the Arduino
   Serial Monitor closed.)

NOTE: In raw-waveform mode, HR and SpO2 are ESTIMATES (uncalibrated textbook
formula). This is not a medical device.
"""
import argparse
import asyncio
import csv
import os
import struct
import sys
import threading
import time
from collections import deque

import numpy as np

SERVICE_UUID = "b10a3e00-0001-4c6f-9b0f-5a1e0b10be11"
CHAR_UUID = "b10a3e00-0002-4c6f-9b0f-5a1e0b10be11"
DEVICE_NAME = "BioWearable"

WINDOW_S = 10          # seconds of history shown
BASELINE_S = 1.5       # moving-average length used to remove DC
ADC_MAX = 262143       # 18-bit full scale
NO_FINGER_IR = 10000   # IR below this -> probably no finger
MOTION_G = 0.15        # accel std (g, last 2 s) above this -> "motion"
HOLD_S = 8.0           # keep showing the last good HR/SpO2 this long (greyed out)
STRONG_PERIODICITY = 0.60   # needed to trust a reading while moving (motion cancel on)
SMOOTH_UPDATES = 5     # module mode: big numbers = median of this many still readings
MODULE_WINDOW_S = 4.0  # the SEN0344 averages about this much data per update
VITALS_WINDOW_S = 120  # seconds of HR/SpO2 trend shown (module mode)
MIN_PI = 0.2           # perfusion index (%) below this -> do not report vitals
MIN_PERIODICITY = 0.40        # confidence (0..1) the signal repeats; noise stays below ~0.3


# --------------------------------------------------------------------------
#  Signal processing
# --------------------------------------------------------------------------
def remove_baseline(y, n):
    """y minus a trailing moving average of length n (no edge zero-padding)."""
    y = np.asarray(y, dtype=float)
    c = np.cumsum(np.insert(y, 0, 0.0))
    idx = np.arange(len(y))
    lo = np.maximum(idx + 1 - n, 0)
    ma = (c[idx + 1] - c[lo]) / (idx + 1 - lo)
    return y - ma


def smooth(y, n):
    n = max(int(n), 1)
    return np.convolve(y, np.ones(n) / n, mode="same")


def bandpass(x, fs, n_base):
    """Keep roughly 0.7-5 Hz: remove slow baseline, light smoothing, 1 s high-pass."""
    y = smooth(remove_baseline(x, n_base), fs * 0.1)
    return y - smooth(y, fs * 1.0)


def cancel_motion(sig, acc_bp, sl):
    """Remove the part of sig that is linearly explained by acceleration
    (each axis, with +/-3 sample lags). Fitted on the slice sl."""
    cols = []
    for k in range(acc_bp.shape[1]):
        for lag in (-3, 0, 3):
            cols.append(np.roll(acc_bp[:, k], lag))
    a = np.column_stack(cols)
    coef, *_ = np.linalg.lstsq(a[sl], sig[sl], rcond=None)
    return sig - a @ coef


def estimate_vitals(red, ir, fs, acc=None):
    """From ~10 s of raw red/IR counts return (hr_bpm, spo2_pct, pi_ir_pct, strength).

    HR comes from the dominant repeat period (autocorrelation), which is not
    fooled by the secondary bump in each pulse the way peak counting is.
    `strength` (0..1) says how periodic the signal is. `acc` is an optional
    N x 3 array of acceleration aligned to the samples, used for motion
    cancellation. Anything that cannot be estimated is None.
    """
    red = np.asarray(red, dtype=float)
    ir = np.asarray(ir, dtype=float)
    n_base = max(int(fs * BASELINE_S), 2)
    if len(ir) < n_base + int(fs * 4):
        return None, None, 0.0, 0.0
    ir_dc = float(np.mean(ir[n_base:]))
    red_dc = float(np.mean(red[n_base:]))
    if ir_dc <= 0 or red_dc <= 0:
        return None, None, 0.0, 0.0

    recent = remove_baseline(ir, n_base)[-int(fs * 5):]
    pi = float(100.0 * (np.percentile(recent, 98) - np.percentile(recent, 2)) / ir_dc)

    ir_bp = bandpass(ir, fs, n_base)
    red_bp = bandpass(red, fs, n_base)
    sl = slice(n_base, len(ir) - int(fs * 0.6))      # drop warm-up and filter edge
    if acc is not None and len(acc) == len(ir):
        acc_bp = np.column_stack([bandpass(acc[:, k], fs, n_base) for k in range(3)])
        ir_bp = cancel_motion(ir_bp, acc_bp, sl)
        red_bp = cancel_motion(red_bp, acc_bp, sl)
    x, xr = ir_bp[sl], red_bp[sl]

    if pi < MIN_PI or x.std() <= 0:
        return None, None, pi, 0.0
    ac = np.correlate(x, x, mode="full")[len(x) - 1:]
    if ac[0] <= 0:
        return None, None, pi, 0.0
    ac = ac / ac[0]
    lo, hi = int(fs * 0.33), min(int(fs * 1.5), len(ac) - 2)   # 180 .. 40 bpm
    seg = ac[lo:hi]
    peaks = [i for i in range(1, len(seg) - 1) if seg[i] > seg[i - 1] and seg[i] >= seg[i + 1]]
    if not peaks:
        return None, None, pi, 0.0
    best = max(seg[i] for i in peaks)
    pick = next(i for i in peaks if seg[i] >= 0.85 * best)   # shortest strong repeat
    strength = float(seg[pick])
    lag = lo + pick
    y0, y1, y2 = ac[lag - 1], ac[lag], ac[lag + 1]
    denom = y0 - 2 * y1 + y2
    lag_f = lag + (0.5 * (y0 - y2) / denom if denom != 0 else 0.0)
    if strength < MIN_PERIODICITY:
        return None, None, pi, strength
    hr = float(60.0 * fs / lag_f)

    spo2 = None
    if xr.std() > 0:
        r = (xr.std() / red_dc) / (x.std() / ir_dc)
        spo2 = float(np.clip(110.0 - 25.0 * r, 70.0, 100.0))
    return hr, spo2, pi, strength


def _moving_between(acc_t, acc_xyz, a, b, g):
    i0, i1 = np.searchsorted(acc_t, [a, b])
    if i1 - i0 < 5:
        return False
    return float(acc_xyz[i0:i1].std(axis=0).max()) > g


def smooth_module(vit, acc, motion_g=None, keep=None):
    """SEN0344 mode. vit = [(t, hr, spo2), ...] as pushed by the board (about once a
    second; the module itself only updates every few seconds, so identical repeats are
    one update). acc = [(t, x, y, z), ...].

    Updates measured while the accelerometer saw movement are skipped; the output is
    the median of the last `keep` still updates.
    Returns (hr, spo2, n_used, n_updates); hr/spo2 are None if no still update exists."""
    motion_g = MOTION_G if motion_g is None else motion_g
    keep = SMOOTH_UPDATES if keep is None else keep
    good = [(t, hr, sp) for t, hr, sp in vit if hr > 0 and sp > 0]
    events = []                                   # [t_first, hr, spo2]
    for t, hr, sp in good:
        if events and events[-1][1] == hr and events[-1][2] == sp:
            continue                              # same module update, seen again
        events.append([t, hr, sp])
    if not events:
        return None, None, 0, 0
    if len(acc) > 5:
        aa = np.array(acc)
        acc_t, acc_xyz = aa[:, 0], aa[:, 1:4]
        still = [e for e in events
                 if not _moving_between(acc_t, acc_xyz, e[0] - MODULE_WINDOW_S, e[0], motion_g)]
    else:
        still = events
    recent = still[-keep:]
    if not recent:
        return None, None, 0, len(events)
    return (float(np.median([e[1] for e in recent])),
            float(np.median([e[2] for e in recent])),
            len(recent), len(events))


# --------------------------------------------------------------------------
#  Shared data store (filled by the Bluetooth / serial thread)
# --------------------------------------------------------------------------
class Recorder:
    def __init__(self):
        folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "recordings")
        os.makedirs(folder, exist_ok=True)
        self.base = os.path.join(folder, "biowearable_" + time.strftime("%Y%m%d_%H%M%S"))
        self._f = []
        def opener(suffix, header):
            f = open(f"{self.base}_{suffix}.csv", "w", newline="")
            self._f.append(f)
            w = csv.writer(f)
            w.writerow(header)
            return w
        self.ppg = opener("ppg", ["t_s", "red", "ir"])
        self.accel = opener("accel", ["t_s", "x_g", "y_g", "z_g"])
        self.vitals = opener("vitals", ["t_s", "hr_bpm", "spo2_pct", "perfusion_index_pct"])

    def close(self):
        for f in self._f:
            f.close()


class DataStore:
    def __init__(self):
        self.lock = threading.Lock()
        self.ppg = deque(maxlen=8000)     # (t_s, red, ir)
        self.accel = deque(maxlen=4000)   # (t_s, x_g, y_g, z_g)
        self.vitals = deque(maxlen=1000)  # (t_s, hr, spo2) reported by the SEN0344 module
        self.raw_ppg = None               # True = raw red/IR available, None = unknown
        self.ppg_hz = 100.0
        self.accel_hz = 50.0
        self.accel_ok = None              # None = unknown (serial mode)
        self.ppg_ok = None
        self.link = "starting..."
        self.mtu = None
        self.packets = 0
        self.bad = 0
        self.rec = None

    # ---- recording ----
    def start_recording(self):
        with self.lock:
            self.rec = Recorder()
            return self.rec.base

    def stop_recording(self):
        with self.lock:
            if self.rec:
                self.rec.close()
            self.rec = None

    def log_vitals(self, t, hr, spo2, pi):
        with self.lock:
            if self.rec:
                self.rec.vitals.writerow([f"{t:.3f}",
                                          "" if hr is None else f"{hr:.1f}",
                                          "" if spo2 is None else f"{spo2:.1f}",
                                          f"{pi:.3f}"])

    # ---- adding samples (call with lock NOT held) ----
    def _restart_check(self, dq, t):
        """Device clock went backwards -> the board restarted: drop old data."""
        if dq and t < dq[-1][0] - 2.0:
            self.ppg.clear()
            self.accel.clear()
            self.vitals.clear()

    def add_vitals(self, t, hr, spo2):
        with self.lock:
            self._restart_check(self.vitals, t)
            if self.vitals and t <= self.vitals[-1][0]:
                t = self.vitals[-1][0] + 0.001
            self.vitals.append((t, hr, spo2))
            if self.rec:
                self.rec.vitals.writerow([f"{t:.3f}", f"{hr:.0f}" if hr > 0 else "",
                                          f"{spo2:.0f}" if spo2 > 0 else "", ""])

    def add_ppg(self, t, red, ir):
        with self.lock:
            self._restart_check(self.ppg, t)
            if self.ppg and t <= self.ppg[-1][0]:         # keep time increasing
                t = self.ppg[-1][0] + 0.001
            self.ppg.append((t, red, ir))
            if self.rec:
                self.rec.ppg.writerow([f"{t:.3f}", red, ir])

    def add_accel(self, t, x, y, z):
        with self.lock:
            self._restart_check(self.accel, t)
            if self.accel and t <= self.accel[-1][0]:
                t = self.accel[-1][0] + 0.001
            self.accel.append((t, x, y, z))
            if self.rec:
                self.rec.accel.writerow([f"{t:.3f}", f"{x:.4f}", f"{y:.4f}", f"{z:.4f}"])

    # ---- Bluetooth packets (format documented in ble_stream.h) ----
    def handle_packet(self, d):
        try:
            self.packets += 1
            kind = d[0]
            if kind == 0 and len(d) >= 10:
                flags, ppg_hz, accel_hz, _t = struct.unpack_from("<BHHI", d, 1)
                self.accel_ok = bool(flags & 1)
                self.ppg_ok = bool(flags & 2)
                self.raw_ppg = bool(flags & 4)
                if ppg_hz:
                    self.ppg_hz = float(ppg_hz)
                if accel_hz:
                    self.accel_hz = float(accel_hz)
            elif kind == 1 and len(d) >= 6:
                n = d[1]
                t0 = struct.unpack_from("<I", d, 2)[0]
                if len(d) < 6 + 6 * n:
                    raise ValueError("short PPG packet")
                for i in range(n):
                    o = 6 + 6 * i
                    red = d[o] | d[o + 1] << 8 | d[o + 2] << 16
                    ir = d[o + 3] | d[o + 4] << 8 | d[o + 5] << 16
                    self.add_ppg((t0 + i * 1000.0 / self.ppg_hz) / 1000.0, red, ir)
            elif kind == 2 and len(d) >= 6:
                n = d[1]
                t0 = struct.unpack_from("<I", d, 2)[0]
                if len(d) < 6 + 6 * n:
                    raise ValueError("short accel packet")
                for i in range(n):
                    x, y, z = struct.unpack_from("<hhh", d, 6 + 6 * i)
                    self.add_accel((t0 + i * 1000.0 / self.accel_hz) / 1000.0,
                                   x / 1000.0, y / 1000.0, z / 1000.0)
            elif kind == 3 and len(d) >= 9:
                hr, spo2, t = struct.unpack_from("<HHI", d, 1)
                self.add_vitals(t / 1000.0, float(hr), float(spo2))
            else:
                self.bad += 1
        except Exception:
            self.bad += 1

    # ---- USB serial text lines (fallback) ----
    def handle_line(self, line):
        p = line.split(",")
        try:
            if p[0] == "A" and len(p) == 5:
                self.add_accel(int(p[1]) / 1000.0, *(int(v) / 1000.0 for v in p[2:5]))
            elif p[0] == "R" and len(p) == 4:
                self.add_ppg(int(p[1]) / 1000.0, int(p[2]), int(p[3]))
            elif p[0] == "P" and len(p) == 4:
                self.add_vitals(int(p[1]) / 1000.0, float(p[2]), float(p[3]))
            else:
                print(line)
        except ValueError:
            self.bad += 1


# --------------------------------------------------------------------------
#  Data sources
# --------------------------------------------------------------------------
class BleSource(threading.Thread):
    """Finds the board, connects, and feeds notifications into the store.
    Runs in its own thread so it does not clash with the Qt window."""

    def __init__(self, store):
        super().__init__(daemon=True)
        self.store = store
        self.running = True

    def run(self):
        asyncio.run(self._main())

    async def _main(self):
        try:
            from bleak import BleakScanner, BleakClient
        except ImportError:
            self.store.link = "ERROR: 'bleak' not installed. Run: py -m pip install bleak"
            return

        def match(dev, adv):
            name = adv.local_name or dev.name or ""
            uuids = [u.lower() for u in (adv.service_uuids or [])]
            return name == DEVICE_NAME or SERVICE_UUID in uuids

        while self.running:
            self.store.link = "Scanning for BioWearable..."
            try:
                dev = await BleakScanner.find_device_by_filter(match, timeout=8.0)
            except Exception as e:
                self.store.link = f"Bluetooth error: {e}"
                await asyncio.sleep(3)
                continue
            if dev is None:
                continue
            self.store.link = f"Connecting to {dev.address}..."
            try:
                async with BleakClient(dev) as client:
                    self.store.mtu = getattr(client, "mtu_size", None)
                    await client.start_notify(
                        CHAR_UUID, lambda _s, data: self.store.handle_packet(bytes(data)))
                    self.store.link = "Connected (Bluetooth LE)"
                    while self.running and client.is_connected:
                        await asyncio.sleep(0.2)
                self.store.link = "Disconnected - searching again..."
            except Exception as e:
                self.store.link = f"Connection lost ({e}) - retrying..."
            self.store.mtu = None
            await asyncio.sleep(1.0)


class SerialSource(threading.Thread):
    def __init__(self, store, port):
        super().__init__(daemon=True)
        self.store = store
        self.port = port
        self.running = True

    def run(self):
        try:
            import serial
            from serial.tools import list_ports
        except ImportError:
            self.store.link = "ERROR: 'pyserial' not installed. Run: py -m pip install pyserial"
            return
        port = self.port
        if port == "auto":
            ports = list(list_ports.comports())
            if not ports:
                self.store.link = "No serial ports found"
                return
            port = ports[0].device
            for p in ports:
                if any(k in f"{p.description} {p.manufacturer}".lower()
                       for k in ("espressif", "usb jtag", "usb serial", "cdc")):
                    port = p.device
                    break
        try:
            ser = serial.Serial()
            ser.port, ser.baudrate, ser.timeout = port, 115200, 0.2
            ser.dtr = False        # do not hold the board in reset
            ser.rts = False
            ser.open()
        except Exception as e:
            self.store.link = f"Cannot open {port}: {e}"
            return
        self.store.link = f"Connected (USB serial {port})"
        while self.running:
            try:
                raw = ser.readline()
            except Exception:
                self.store.link = f"Lost {port}"
                return
            line = raw.decode("utf-8", errors="ignore").strip()
            if line:
                self.store.handle_line(line)


# --------------------------------------------------------------------------
#  GUI
# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", nargs="?", const="auto", metavar="PORT",
                    help="use USB serial instead of Bluetooth (optional port, e.g. COM4)")
    args = ap.parse_args()

    import pyqtgraph as pg
    from pyqtgraph.Qt import QtCore, QtWidgets

    store = DataStore()
    source = SerialSource(store, args.serial) if args.serial else BleSource(store)
    source.start()

    app = QtWidgets.QApplication([])
    pg.setConfigOptions(antialias=False, background="w", foreground="k")

    win = QtWidgets.QWidget()
    win.setWindowTitle("BioWearable Monitor")
    win.resize(1250, 980)
    root = QtWidgets.QVBoxLayout(win)

    # ---- top bar ----
    top = QtWidgets.QHBoxLayout()
    lbl_link = QtWidgets.QLabel("Starting...")
    lbl_link.setStyleSheet("font-size:15px; font-weight:bold;")
    btn_pause = QtWidgets.QPushButton("Pause")
    btn_pause.setCheckable(True)
    btn_rec = QtWidgets.QPushButton("Record")
    btn_rec.setCheckable(True)
    chk_cancel = QtWidgets.QCheckBox("Motion cancel (beta)")
    chk_cancel.setChecked(True)
    chk_cancel.setToolTip("Uses the accelerometer to subtract movement from the pulse signal")
    for b in (btn_pause, btn_rec):
        b.setMinimumHeight(32)
        b.setMinimumWidth(120)
    top.addWidget(lbl_link, 1)
    top.addWidget(chk_cancel)
    top.addWidget(btn_pause)
    top.addWidget(btn_rec)
    root.addLayout(top)

    # ---- big readouts ----
    row = QtWidgets.QHBoxLayout()

    def big(title):
        box = QtWidgets.QVBoxLayout()
        t = QtWidgets.QLabel(title)
        t.setAlignment(QtCore.Qt.AlignCenter)
        t.setStyleSheet("font-size:13px; color:#555;")
        v = QtWidgets.QLabel("--")
        v.setAlignment(QtCore.Qt.AlignCenter)
        v.setStyleSheet("font-size:48px; font-weight:bold;")
        box.addWidget(t)
        box.addWidget(v)
        row.addLayout(box, 1)
        return v

    val_hr = big("HEART RATE (bpm, estimate)")
    val_sp = big("SpO2 (%, uncalibrated estimate)")
    val_q = big("SIGNAL")
    val_q.setStyleSheet("font-size:30px; font-weight:bold;")
    root.addLayout(row)

    # ---- plots ----
    def make_plot(g, r, c, title, span=WINDOW_S):
        p = g.addPlot(row=r, col=c, title=title)
        p.showGrid(x=True, y=True, alpha=0.3)
        p.setLabel("bottom", "seconds ago")
        p.setXRange(-span, 0)
        return p

    # (1) raw red/IR waveforms - only when a bare MAX30102 is connected
    glw_raw = pg.GraphicsLayoutWidget()
    root.addWidget(glw_raw, 2)
    p_red = make_plot(glw_raw, 0, 0, "Red - raw (counts)")
    p_red_ac = make_plot(glw_raw, 0, 1, "Red - pulse (AC, inverted)")
    p_ir = make_plot(glw_raw, 1, 0, "IR - raw (counts)")
    p_ir_ac = make_plot(glw_raw, 1, 1, "IR - pulse (AC, inverted)")
    red_pen = pg.mkPen((200, 0, 0), width=1.5)
    ir_pen = pg.mkPen((90, 0, 160), width=1.5)
    c_red = p_red.plot(pen=red_pen)
    c_red_ac = p_red_ac.plot(pen=red_pen)
    c_ir = p_ir.plot(pen=ir_pen)
    c_ir_ac = p_ir_ac.plot(pen=ir_pen)
    for p in (p_red, p_ir):    # dashed line = ADC full scale
        p.addItem(pg.InfiniteLine(pos=ADC_MAX, angle=0,
                                  pen=pg.mkPen("k", style=QtCore.Qt.DashLine)))

    # (2) HR / SpO2 trends - when the SEN0344 module is connected
    glw_vit = pg.GraphicsLayoutWidget()
    root.addWidget(glw_vit, 2)
    p_hr = make_plot(glw_vit, 0, 0, "Heart rate (bpm) - from the sensor module",
                     span=VITALS_WINDOW_S)
    p_hr.setYRange(40, 180)
    p_sp = make_plot(glw_vit, 0, 1, "SpO2 (%) - from the sensor module",
                     span=VITALS_WINDOW_S)
    p_sp.setYRange(80, 100)
    c_hr = p_hr.plot(pen=pg.mkPen((200, 0, 120), width=2), symbol="o", symbolSize=5,
                     connect="finite")
    c_sp = p_sp.plot(pen=pg.mkPen((0, 130, 160), width=2), symbol="o", symbolSize=5,
                     connect="finite")

    # (3) accelerometer - always
    glw_acc = pg.GraphicsLayoutWidget()
    root.addWidget(glw_acc, 1)
    p_acc = make_plot(glw_acc, 0, 0, "Accelerometer (g)")
    p_acc.addLegend()
    c_x = p_acc.plot(pen=pg.mkPen("r", width=1.5), name="X")
    c_y = p_acc.plot(pen=pg.mkPen("g", width=1.5), name="Y")
    c_z = p_acc.plot(pen=pg.mkPen("b", width=1.5), name="Z")

    lbl_status = QtWidgets.QLabel("")
    lbl_status.setWordWrap(True)
    lbl_status.setStyleSheet("font-size:13px;")
    root.addWidget(lbl_status)
    win.show()

    # ---- state used by the update loop ----
    note = {"rec": ""}
    hr_hist = deque(maxlen=5)
    spo2_hist = deque(maxlen=5)
    last_vitals = {"t": 0.0, "hr": None, "spo2": None, "pi": 0.0,
                   "strength": 0.0, "live": False, "good_t": 0.0,
                   "t_mod": 0.0, "sm": (None, None, 0, 0)}
    style_cache = {"c": None}

    def on_rec(checked):
        if checked:
            note["rec"] = f"Recording to {store.start_recording()}_*.csv"
            btn_rec.setText("Stop recording")
        else:
            store.stop_recording()
            note["rec"] = "Recording saved."
            btn_rec.setText("Record")

    btn_rec.toggled.connect(on_rec)

    def set_quality(text, color):
        val_q.setText(text)
        val_q.setStyleSheet(f"font-size:30px; font-weight:bold; color:{color};")

    def update():
        # ---- link status line ----
        link = store.link
        if store.mtu and "Connected" in link:
            link += f"  |  MTU {store.mtu}"
        if btn_pause.isChecked():
            link += "  |  PAUSED"
        lbl_link.setText(link)
        ok_link = link.startswith("Connected")
        lbl_link.setStyleSheet(
            f"font-size:15px; font-weight:bold; color:{'#0a7d2c' if ok_link else '#b36b00'};")
        if btn_pause.isChecked():
            return

        with store.lock:
            acc = list(store.accel)
            ppg = list(store.ppg)
            vit = list(store.vitals)
            ppg_hz = store.ppg_hz

        # raw red/IR available? (board says so, or raw samples are arriving)
        raw_mode = bool(store.raw_ppg) if store.raw_ppg is not None else bool(ppg)
        glw_raw.setVisible(raw_mode)
        chk_cancel.setVisible(raw_mode)
        glw_vit.setVisible(not raw_mode)

        warnings = []
        if store.ppg_ok is False:
            warnings.append("PPG sensor NOT FOUND - check its wiring")
        if store.accel_ok is False:
            warnings.append("Accelerometer NOT FOUND - check its wiring")

        now_dev = max([d[-1][0] for d in (acc, ppg, vit) if d], default=None)
        if now_dev is None:
            set_quality("NO DATA", "#b36b00")
            lbl_status.setText("   |   ".join(warnings + ["Waiting for data..."]))
            return

        # motion (from the accelerometer, last 2 s)
        moving = False
        recent_acc = [r for r in acc if r[0] >= now_dev - 2.0]
        if len(recent_acc) > 5:
            a = np.array(recent_acc)[:, 1:4]
            moving = float(a.std(axis=0).max()) > MOTION_G

        quality, qcolor = "NO DATA", "#b36b00"

        if raw_mode:
            # ---- raw red/IR waveforms; HR/SpO2 estimated here ----
            ppg = [r for r in ppg if r[0] >= now_dev - 14.0]
            if len(ppg) > 20:
                arr = np.array(ppg)
                t = arr[:, 0] - now_dev
                red, ir = arr[:, 1], arr[:, 2]
                span = arr[-1, 0] - arr[0, 0]
                fs = (len(arr) - 1) / span if span > 0 else ppg_hz
                n_base = max(int(fs * BASELINE_S), 2)
                red_ac = -remove_baseline(red, n_base)
                ir_ac = -remove_baseline(ir, n_base)
                vis = t >= -WINDOW_S
                c_red.setData(t[vis], red[vis])
                c_ir.setData(t[vis], ir[vis])
                c_red_ac.setData(t[vis], red_ac[vis])
                c_ir_ac.setData(t[vis], ir_ac[vis])

                finger = ir[-1] >= NO_FINGER_IR
                saturated = max(red[vis].max(), ir[vis].max()) >= ADC_MAX - 100
                cancelling = chk_cancel.isChecked() and len(acc) > 10

                # vitals once per second
                if time.time() - last_vitals["t"] >= 1.0:
                    last_vitals["t"] = time.time()
                    acc_al = None
                    if cancelling:
                        aa = np.array(acc)
                        acc_al = np.column_stack(
                            [np.interp(arr[:, 0], aa[:, 0], aa[:, k]) for k in (1, 2, 3)])
                    hr, spo2, pi, strength = estimate_vitals(red, ir, fs, acc_al)
                    last_vitals["pi"], last_vitals["strength"] = pi, strength
                    # while moving, only trust a reading if the motion was cancelled
                    # AND the pulse is very clear
                    if moving:
                        trusted = acc_al is not None and strength >= STRONG_PERIODICITY
                    else:
                        trusted = True
                    accept = bool(finger and not saturated and hr is not None and trusted)
                    last_vitals["live"] = accept
                    if accept:
                        hr_hist.append(hr)
                        if spo2 is not None:
                            spo2_hist.append(spo2)
                        last_vitals["good_t"] = time.time()
                    elif not finger:
                        hr_hist.clear()
                        spo2_hist.clear()
                    store.log_vitals(arr[-1, 0], hr if accept else None,
                                     spo2 if accept else None, pi)

                pi = last_vitals["pi"]
                live = last_vitals["live"]
                if not finger:
                    quality, qcolor = "NO FINGER", "#b00020"
                elif saturated:
                    quality, qcolor = "SATURATED", "#b00020"
                    warnings.append("ADC saturated - lower LED_RED_PA / LED_IR_PA")
                elif moving and live:
                    quality, qcolor = "MOTION (OK)", "#6a8f00"
                elif moving:
                    quality, qcolor = "MOTION", "#b36b00"
                elif pi < MIN_PI:
                    quality, qcolor = "WEAK", "#b36b00"
                    warnings.append("Weak pulse - press gently, or raise LED current")
                elif not live:
                    quality, qcolor = "SEARCHING", "#b36b00"
                else:
                    quality, qcolor = "GOOD", "#0a7d2c"
                warnings.append(f"PPG {fs:.0f} Hz")
                if finger:
                    warnings.append(f"PI {pi:.2f}%")
                    warnings.append(f"pulse confidence {last_vitals['strength']:.2f}")
                    if cancelling:
                        warnings.append("motion cancel on")
        else:
            # ---- SEN0344 module: it reports heart rate / SpO2 itself ----
            vit = [r for r in vit if r[0] >= now_dev - VITALS_WINDOW_S]
            if vit:
                tv = [r[0] - now_dev for r in vit]
                # invalid readings become gaps; but never hand the plot an all-gap series
                if any(r[1] > 0 for r in vit):
                    c_hr.setData(tv, [r[1] if r[1] > 0 else np.nan for r in vit])
                else:
                    c_hr.setData([], [])
                if any(r[2] > 0 for r in vit):
                    c_sp.setData(tv, [r[2] if r[2] > 0 else np.nan for r in vit])
                else:
                    c_sp.setData([], [])
                if time.time() - last_vitals["t_mod"] >= 1.0:
                    last_vitals["t_mod"] = time.time()
                    last_vitals["sm"] = smooth_module(vit, acc)
                _, hr_v, sp_v = vit[-1]
                if hr_v > 0 and sp_v > 0:
                    last_vitals["hr"], last_vitals["spo2"] = hr_v, sp_v
                    last_vitals["good_t"] = time.time()
                    last_vitals["live"] = not moving
                    if moving:
                        quality, qcolor = "MOTION", "#b36b00"
                    else:
                        quality, qcolor = "OK", "#0a7d2c"
                else:
                    last_vitals["live"] = False
                    quality, qcolor = "NO READING", "#b00020"
                    warnings.append("No valid reading yet - rest a fingertip on the sensor "
                                    "(the first reading takes a few seconds)")
            warnings.append("HR/SpO2 from the sensor module (no raw waveform)")
            if last_vitals["sm"][2]:
                warnings.append(f"big numbers = median of last {last_vitals['sm'][2]} "
                                f"still readings (moving ones skipped)")
        set_quality(quality, qcolor)

        if raw_mode:
            # keep the last good value on screen (grey when not live) instead of blanking
            fresh = time.time() - last_vitals["good_t"] < HOLD_S
            hr_v = float(np.median(hr_hist)) if (fresh and hr_hist) else None
            sp_v = float(np.median(spo2_hist)) if (fresh and spo2_hist) else None
            colour = "#000000" if last_vitals["live"] else "#9a9a9a"
        else:
            fresh = time.time() - last_vitals["good_t"] < HOLD_S
            sm_hr, sm_sp = last_vitals["sm"][0], last_vitals["sm"][1]
            hr_v = (sm_hr if sm_hr is not None else last_vitals["hr"]) if fresh else None
            sp_v = (sm_sp if sm_sp is not None else last_vitals["spo2"]) if fresh else None
            colour = "#000000" if (last_vitals["live"] and sm_hr is not None) else "#9a9a9a"
        val_hr.setText(f"{hr_v:.0f}" if hr_v else "--")
        val_sp.setText(f"{sp_v:.0f}" if sp_v else "--")
        if style_cache["c"] != colour:
            style_cache["c"] = colour
            for lbl in (val_hr, val_sp):
                lbl.setStyleSheet(f"font-size:48px; font-weight:bold; color:{colour};")

        # ---- Accelerometer ----
        acc = [r for r in acc if r[0] >= now_dev - WINDOW_S]
        if len(acc) > 1:
            ta = [r[0] - now_dev for r in acc]
            c_x.setData(ta, [r[1] for r in acc])
            c_y.setData(ta, [r[2] for r in acc])
            c_z.setData(ta, [r[3] for r in acc])
            span = acc[-1][0] - acc[0][0]
            if span > 0:
                warnings.append(f"Accel {(len(acc) - 1) / span:.0f} Hz")

        if store.bad:
            warnings.append(f"bad packets: {store.bad}")
        if note["rec"]:
            warnings.append(note["rec"])
        lbl_status.setText("   |   ".join(warnings))

    timer = QtCore.QTimer()
    timer.timeout.connect(update)
    timer.start(33)  # ~30 fps

    def cleanup():
        source.running = False
        store.stop_recording()

    app.aboutToQuit.connect(cleanup)
    code = app.exec_() if hasattr(app, "exec_") else app.exec()
    sys.exit(code)


if __name__ == "__main__":
    main()
