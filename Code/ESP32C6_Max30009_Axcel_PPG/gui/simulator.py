"""
simulator.py - a fake NeckBioZ device for testing the GUI with no hardware
(for example on the XIAO ESP32-C3 bench setup, or with nothing plugged in).

It produces the SAME binary packets as the firmware (it uses the builders in
protocol.py), answers the same text commands, and runs the same motion
detector and Use-mode scheduler, so everything downstream (decoder, CSV,
gap logging, plots, events) is exercised exactly as with the real device.

Simulated wearer (all values are made up for testing, NOT physiological data)
  - Sits upright for 60 s, then lies down and turns over every ~4 minutes
    (supine / left / right). Each turn is a 3 s burst of movement.
  - Breathes at ~15 breaths/min. Every ~2 minutes while lying down there is a
    20 s obstructive apnea (breathing amplitude drops to 5 %), followed by a
    ~4 % SpO2 dip about 15 s later (blood oxygen lags breathing).
  - 50 kHz neck impedance ~33 Ohm with a 0.2 Ohm breathing swing and a small
    cardiac ripple; resistance slowly falls while lying down to imitate a
    rostral fluid shift (fluid moving from the legs toward the neck).
  - The multi-frequency sweep follows a Cole model (a standard equivalent
    circuit of tissue: extracellular resistance in parallel with a cell
    membrane capacitance and intracellular resistance).
  - Movement adds electrode artifact to the impedance, as on a real neck.

Test buttons (Home tab, simulator only)
  "Simulate 5 s Bluetooth drop" - the link goes down for 5 s, then reconnects;
      the CSV must show one gap row.
  "Lose 3 packets"              - three packets are skipped while connected;
      the sequence-number check must log a gap.
"""
from __future__ import annotations

import math
import random
import time

import numpy as np
from PyQt5 import QtCore

import protocol as pr

# Device constants copied from the firmware (config.h / max30009.h)
FREQS_HZ = [5000.0, 49984.0, 99968.0, 199936.0]
SRS_HZ = [78.125, 195.25, 195.25, 195.25]
PRIMARY = 1
IPK_A = 0.5 / 5525.0
GAIN = 10.0
VREF = 1.0
PAYLOAD_MAX = 244          # typical negotiated ATT MTU (247) - 3

# Made-up but plausible calibration so the GUI's calibration maths is used
SIM_CAL = dict(i_off=0.30, q_off=-0.20, i_coef=0.985, q_coef=1.015, i_ph_deg=1.5, q_ph_deg=-1.0)

# Cole model of the neck between the sense electrodes (made-up values)
COLE = dict(r0=40.0, rinf=25.0, fc=60e3, alpha=0.7)


def cole_z(f_hz, scale=1.0):
    r0, rinf, fc, a = COLE["r0"] * scale, COLE["rinf"] * scale, COLE["fc"], COLE["alpha"]
    return rinf + (r0 - rinf) / (1 + (1j * f_hz / fc) ** a)


def ohm_to_counts(ohm):
    return ohm * 524288.0 * GAIN * (2 / math.pi) * IPK_A / VREF


def z_to_iq_counts(z: complex):
    """Invert processing.apply_calibration so the GUI recovers z exactly."""
    ip, qp = math.radians(SIM_CAL["i_ph_deg"]), math.radians(SIM_CAL["q_ph_deg"])
    a = np.array([[math.cos(ip), -math.sin(qp)], [math.sin(ip), math.cos(qp)]])
    i1, q1 = np.linalg.solve(a, [z.real, z.imag])
    i_ohm = i1 * SIM_CAL["i_coef"] + SIM_CAL["i_off"]
    q_ohm = q1 * SIM_CAL["q_coef"] + SIM_CAL["q_off"]
    return ohm_to_counts(i_ohm), ohm_to_counts(q_ohm)


class _Motion:
    """Same maths as firmware motion.h."""

    def __init__(self):
        self.init = False
        self.g = np.zeros(3)
        self.ms = 0.0
        self.rms = 0.0
        self.thr = 25.0
        self.active = False
        self.events = 0
        self.last_above_ms = 0

    def update(self, a, dt, now_ms):
        if not self.init:
            self.g = np.array(a, float)
            self.init = True
            self.last_above_ms = now_ms - 3600000
        ag = 1 - math.exp(-dt / 2.0)
        self.g += ag * (np.asarray(a) - self.g)
        d = np.asarray(a) - self.g
        ar = 1 - math.exp(-dt / 1.0)
        self.ms += ar * (float(d @ d) - self.ms)
        self.rms = math.sqrt(max(self.ms, 0))
        above = self.rms > self.thr
        if above:
            if not self.active:
                self.events += 1
            self.last_above_ms = now_ms
        self.active = above

    def quiet_s(self, now_ms):
        return (now_ms - self.last_above_ms) // 1000


class _Scheduler:
    """Same state machine as firmware scheduler.h."""
    DEMO, IDLE, SCHED, TRIG = 0, 1, 2, 3

    def __init__(self):
        self.state = self.DEMO
        self.next_sched = 0
        self.sched_end = 0
        self.last_sweep = 0
        self.sweep_due = False

    def reset(self, cfg, now):
        if cfg["mode"] == 0:
            self._enter(self.DEMO, now)
            return
        self.next_sched = now
        self._enter(self.IDLE, now)

    def _enter(self, s, now):
        starting = (self.state == self.IDLE or s == self.DEMO) and s != self.IDLE
        self.state = s
        if starting:
            self.sweep_due = True
            self.last_sweep = now

    def update(self, cfg, motion, quiet_s, now):
        rec, per, qn = cfg["urec"] * 60000, cfg["uper"] * 60000, cfg["uquiet"] * 60
        if self.state == self.IDLE:
            if motion:
                self._enter(self.TRIG, now)
            elif now >= self.next_sched:
                self.sched_end = now + rec
                self.next_sched += per
                if now >= self.next_sched:
                    self.next_sched = now + per
                self._enter(self.SCHED, now)
        elif self.state == self.SCHED:
            if motion:
                self._enter(self.TRIG, now)
            elif now >= self.sched_end:
                self._enter(self.IDLE, now)
        elif self.state == self.TRIG:
            if not motion and quiet_s >= qn:
                self._enter(self.SCHED if now < self.sched_end else self.IDLE, now)
        if self.state != self.IDLE and cfg["swp"] > 0 and now - self.last_sweep >= cfg["swp"] * 1000:
            self.sweep_due = True
            self.last_sweep = now

    def want_sweep(self):
        w, self.sweep_due = self.sweep_due, False
        return w

    def next_rec_s(self, now):
        return 0 if self.state != self.IDLE else max(0, min(65535, (self.next_sched - now) // 1000))


class Simulator(QtCore.QObject):
    packet = QtCore.pyqtSignal(bytes, float)
    connected = QtCore.pyqtSignal(str)
    disconnected = QtCore.pyqtSignal()
    state = QtCore.pyqtSignal(str)

    TICK_MS = 20

    def __init__(self, parent=None, seed=1):
        super().__init__(parent)
        self.rng = random.Random(seed)
        self.timer = QtCore.QTimer(self)
        self.timer.setTimerType(QtCore.Qt.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        self.cfg = dict(mode=0, buf=500, rate=50, thr=25, uper=30, urec=5, uquiet=2, swp=60)
        self._running = False
        self._link_up = False
        self._drop_until = 0.0
        self._skip_packets = 0
        self.seq = 0
        self.t0 = time.monotonic()

    # ----------------------------------------------------- same API as BLE --
    @property
    def is_connected(self):
        return self._link_up

    def start_link(self):
        if self._running:
            return
        self._running = True
        self.t0 = time.monotonic()
        self._boot()
        self.timer.start(self.TICK_MS)
        self.state.emit("Simulator running")
        self._connect()

    def stop_link(self):
        if not self._running:
            return
        self._running = False
        self.timer.stop()
        if self._link_up:
            self._link_up = False
            self.disconnected.emit()
        self.state.emit("Simulator stopped")

    def shutdown(self):
        self.stop_link()

    def send(self, text: str):
        QtCore.QTimer.singleShot(30, lambda: self._command(text))   # BLE write latency

    # --------------------------------------------------------- test hooks --
    def simulate_drop(self, seconds=5.0):
        if not self._link_up:
            return
        self._link_up = False
        self._drop_until = time.monotonic() + seconds
        self.disconnected.emit()
        self.state.emit(f"Simulated Bluetooth drop ({seconds:.0f} s)")

    def lose_packets(self, n=3):
        self._skip_packets += n

    # ------------------------------------------------------------- device --
    def now_ms(self):
        return int((time.monotonic() - self.t0) * 1000)

    def _boot(self):
        now = self.now_ms()
        self.motion = _Motion()
        self.motion.thr = self.cfg["thr"]
        self.sched = _Scheduler()
        self.sched.reset(self.cfg, now)
        self.next_accel = now
        self.next_bioz = now
        self.last_status = now
        self.last_vitals = now
        self.next_vitals_update = now
        self.hr, self.spo2 = 62, 97
        self.q_accel, self.q_bioz = [], []
        self.last_flush = now
        self.sweep = None          # running sweep: dict(id, idx, next_ms)
        self.sweep_id = 0
        self.cal_done_ms = None
        self.bioz_on = False       # like the firmware: BioZ off until BIOZ ON
        self.last_motion_burst = -1e9
        self.posture = np.array([0.0, 1000.0, 0.0])
        self.target_posture = self.posture.copy()
        self.next_turn = now + 60000
        self.burst_until = 0
        self.breath_phase = 0.0
        self.apnea_until = 0
        self.next_apnea = now + 90000
        self.lying_since = None
        self.artifact = 0.0

    def _connect(self):
        self._link_up = True
        self.connected.emit("SIM:00:00:00")
        self.state.emit("Simulator connected")
        QtCore.QTimer.singleShot(300, lambda: self._command("HELLO"))

    def _emit(self, data: bytes):
        self.seq = (self.seq + 1) & 0xFFFF
        if not self._link_up:
            return                 # firmware drops data while nobody is connected
        if self._skip_packets > 0:
            self._skip_packets -= 1
            return
        self.packet.emit(data, time.time())

    def _log(self, text):
        self._emit(pr.build_log(self.seq + 1, self.now_ms(), text))

    def _command(self, line: str):
        line = line.strip().upper()
        if not line or not self._running:
            return
        cmd, _, arg = line.partition(" ")
        try:
            v = int(float(arg)) if arg else 0
        except ValueError:
            v = 0
        clamp = lambda x, lo, hi: max(lo, min(hi, x))
        now = self.now_ms()
        if cmd == "HELLO":
            self._send_info()
            for k in range(len(FREQS_HZ)):
                self._send_cal(k)
            return
        if cmd == "MODE":
            m = 1 if arg in ("USE", "1") else 0
            changed = m != self.cfg["mode"]
            self.cfg["mode"] = m
            if changed:
                self.sched.reset(self.cfg, now)
            self._log(f"Mode {'USE' if m else 'DEMO'}")
        elif cmd == "BUF":
            self.cfg["buf"] = clamp(v, 50, 10000)
        elif cmd == "RATE":
            self.cfg["rate"] = clamp(v, 1, 200)
        elif cmd == "THR":
            self.cfg["thr"] = clamp(v, 1, 2000)
            self.motion.thr = self.cfg["thr"]
        elif cmd == "UPER":
            self.cfg["uper"] = clamp(v, 1, 600)
        elif cmd == "UREC":
            self.cfg["urec"] = clamp(v, 1, 600)
        elif cmd == "UQUIET":
            self.cfg["uquiet"] = clamp(v, 0, 60)
        elif cmd == "SWP":
            self.cfg["swp"] = clamp(v, 0, 3600)
        elif cmd == "CAL":
            self.cal_done_ms = now + 8000
            self._log("BioZ: calibration started (simulated, 8 s)")
            return
        elif cmd == "SWEEP":
            self.sched.sweep_due = True
            return
        elif cmd == "BIOZ":
            on = arg in ("ON", "1")
            if on and self.cal_done_ms is not None:
                self._log("BioZ: wait for the calibration to finish, then turn BioZ on")
            else:
                self.bioz_on = on
                self._log("BioZ ON: drive current on" if on else "BioZ OFF: drive current off")
            self._send_status()
            return
        elif cmd == "STATUS":
            self._send_status()
            return
        else:
            self._log(f"Unknown command: {line}")
            return
        self._log(f"OK {line}")
        self._send_status()

    # ---------------------------------------------------------- packets ---
    def _send_info(self):
        info = pr.Info(fw="1.0.0sim", part_id=0x42, bist_err=3, num_freqs=len(FREQS_HZ), primary_idx=PRIMARY,
                       ipk_a=IPK_A, gain_vv=GAIN, vref_v=VREF, freqs_hz=FREQS_HZ, srs_hz=SRS_HZ)
        self._emit(pr.build_info(self.seq + 1, self.now_ms(), info))

    def _send_cal(self, k, ok=True):
        c = pr.CalCoef(freq_idx=k, ok=ok, freq_hz=FREQS_HZ[k], rcal_ohm=600 * (1 + 3 / 512), **SIM_CAL)
        self._emit(pr.build_cal(self.seq + 1, self.now_ms(), c))

    def _bioz_hz(self):
        n = max(1, round(SRS_HZ[PRIMARY] / max(self.cfg["rate"], 0.1)))
        return SRS_HZ[PRIMARY] / n

    def _flags(self, now):
        f = pr.ST_ACCEL_OK | pr.ST_PPG_OK | pr.ST_BIOZ_OK | pr.ST_CAL_VALID | pr.ST_EXT_CLOCK
        rec = self.sched.state != _Scheduler.IDLE
        if self.sched.state == _Scheduler.TRIG:
            f |= pr.ST_ACCEL_TRIG
        if rec and self.bioz_on and self.sweep is None:
            f |= pr.ST_BIOZ_RUNNING
        if self.bioz_on:
            f |= pr.ST_BIOZ_ENABLED
        if rec:
            f |= pr.ST_PPG_RUNNING
        if self.motion.active:
            f |= pr.ST_MOTION_NOW
        if self.sweep is not None:
            f |= pr.ST_SWEEP_RUNNING
        if self.cal_done_ms is not None and now < self.cal_done_ms:
            f |= pr.ST_CAL_RUNNING
        return f

    def _send_status(self):
        now = self.now_ms()
        c = self.cfg
        s = pr.Status(mode=c["mode"], rec_state=self.sched.state, flags=self._flags(now), buffer_ms=c["buf"],
                      sample_hz_set=c["rate"], accel_hz=float(c["rate"]), bioz_hz=self._bioz_hz(),
                      motion_thr_mg=c["thr"], motion_rms_mg=int(min(self.motion.rms, 65535)),
                      quiet_s=int(min(self.motion.quiet_s(now), 65535)), next_rec_s=self.sched.next_rec_s(now),
                      use_period_min=c["uper"], use_record_min=c["urec"], use_quiet_min=c["uquiet"],
                      sweep_period_s=c["swp"], motion_events=self.motion.events & 0xFFFF,
                      bioz_freq_idx=PRIMARY if (self.sched.state != _Scheduler.IDLE and self.bioz_on
                                                and self.sweep is None) else 0xFF,
                      payload_max=PAYLOAD_MAX)
        self._emit(pr.build_status(self.seq + 1, now, s))

    def _flush(self):
        """Send queued samples in MTU-sized batches (same as BleLink::service)."""
        n_a = (PAYLOAD_MAX - 9) // pr.ACCEL_S.size
        while self.q_accel:
            chunk, self.q_accel = self.q_accel[:n_a], self.q_accel[n_a:]
            self._emit(pr.build_accel(self.seq + 1, chunk))
        n_b = (PAYLOAD_MAX - 10) // pr.BIOZ_S.size
        while self.q_bioz:
            chunk, self.q_bioz = self.q_bioz[:n_b], self.q_bioz[n_b:]
            self._emit(pr.build_bioz(self.seq + 1, PRIMARY, chunk))

    # --------------------------------------------------------- the body ---
    def _lying(self):
        return self.lying_since is not None

    def _body(self, t_ms):
        """Advance the simulated wearer to time t_ms."""
        if t_ms >= self.next_turn:
            choices = [np.array([0.0, 0.0, 1000.0]), np.array([1000.0, 0.0, 0.0]), np.array([-1000.0, 0.0, 0.0])]
            self.target_posture = self.rng.choice([c for c in choices if not np.allclose(c, self.posture)])
            self.burst_until = t_ms + 3000
            self.next_turn = t_ms + self.rng.uniform(200, 280) * 1000
            if self.lying_since is None:
                self.lying_since = t_ms
        if t_ms < self.burst_until:
            k = 1 - (self.burst_until - t_ms) / 3000
            self.posture = (1 - k) * self.posture + k * self.target_posture
        if self._lying() and t_ms >= self.next_apnea and t_ms > self.burst_until + 20000:
            self.apnea_until = t_ms + 20000
            self.next_apnea = t_ms + self.rng.uniform(100, 140) * 1000
            self.spo2_dip_at = t_ms + 15000

    def _breath_amp(self, t_ms):
        return 0.05 if t_ms < self.apnea_until else 1.0

    def _accel_sample(self, t_ms, dt):
        self.breath_phase += 2 * math.pi * 0.25 * dt
        amp = self._breath_amp(t_ms)
        a = self.posture.copy()
        a[1] += 6.0 * amp * math.sin(self.breath_phase)          # neck tilt with each breath
        a[2] += 4.0 * amp * math.sin(self.breath_phase + 0.6)
        a += np.array([self.rng.gauss(0, 2.5) for _ in range(3)])  # sensor noise
        if t_ms < self.burst_until:
            a += np.array([self.rng.gauss(0, 220) for _ in range(3)])
        return a

    def _z_primary(self, t_ms):
        amp = self._breath_amp(t_ms)
        scale = 1.0
        if self._lying():
            mins = (t_ms - self.lying_since) / 60000
            scale = 1.0 - 0.03 * (1 - math.exp(-mins / 20))      # up to -3 % over ~an hour
        z = cole_z(FREQS_HZ[PRIMARY], scale)
        r = z.real + 0.2 * amp * math.sin(self.breath_phase) + 0.02 * math.sin(2 * math.pi * 1.05 * t_ms / 1000)
        x = z.imag + 0.03 * amp * math.sin(self.breath_phase - 0.4)
        if t_ms < self.burst_until:
            self.artifact += self.rng.gauss(0, 0.6)
        self.artifact *= 0.995                                     # electrode settles back
        r += self.artifact + self.rng.gauss(0, 0.015)
        x += 0.3 * self.artifact + self.rng.gauss(0, 0.015)
        return complex(r, x)

    def _tick(self):
        if not self._running:
            return
        if not self._link_up and self._drop_until and time.monotonic() >= self._drop_until:
            self._drop_until = 0.0
            self._connect()
        now = self.now_ms()
        c = self.cfg
        rec = self.sched.state != _Scheduler.IDLE

        # Accelerometer at the requested rate (always on, like the firmware)
        per = 1000.0 / c["rate"]
        while self.next_accel <= now:
            t = int(self.next_accel)
            self._body(t)
            a = self._accel_sample(t, per / 1000)
            self.motion.update(a, per / 1000, t)
            self.q_accel.append((t, int(a[0]), int(a[1]), int(a[2])))
            self.next_accel += per

        self.sched.update(c, self.motion.active, self.motion.quiet_s(now), now)
        if rec and self.sched.want_sweep() and self.sweep is None:
            self.sweep_id += 1
            self.sweep = dict(id=self.sweep_id, idx=0, next_ms=now + 2200)
            self._log(f"BioZ: sweep {self.sweep_id} started")

        # BioZ: streaming at the primary frequency, paused during a sweep
        bper = 1000.0 / self._bioz_hz()
        if rec and self.bioz_on and self.sweep is None:
            while self.next_bioz <= now:
                t = int(self.next_bioz)
                ic, qc = z_to_iq_counts(self._z_primary(t))
                self.q_bioz.append((t, float(ic), float(qc)))
                self.next_bioz += bper
        else:
            self.next_bioz = now
        if self.sweep is not None and now >= self.sweep["next_ms"]:
            k = self.sweep["idx"]
            scale = 1.0 if not self._lying() else 1.0 - 0.03 * (1 - math.exp(-(now - self.lying_since) / 1.2e6))
            z = cole_z(FREQS_HZ[k], scale) + complex(self.rng.gauss(0, 0.01), self.rng.gauss(0, 0.01))
            ic, qc = z_to_iq_counts(z)
            last = k == len(FREQS_HZ) - 1
            n = int(SRS_HZ[k] * 1.5)
            self._emit(pr.build_sweep(self.seq + 1, now, self.sweep["id"], k, last, FREQS_HZ[k], ic, qc, n))
            self.sweep["idx"] += 1
            self.sweep["next_ms"] = now + 2200
            if last:
                self.sweep = None

        # PPG vitals: SEN0344 gives new numbers every ~4 s; send only changes
        if rec and now >= self.next_vitals_update:
            self.next_vitals_update = now + 4000
            dip = getattr(self, "spo2_dip_at", None)
            spo2 = 97 + self.rng.choice([0, 0, 1, -1])
            if dip is not None and dip <= now < dip + 25000:
                spo2 -= 4
            hr = int(62 + 4 * math.sin(now / 60000) + self.rng.gauss(0, 1.5))
            if dip is not None and dip + 25000 <= now < dip + 35000:
                hr += 8                     # heart rate rise after an apnea (arousal)
            if (hr, spo2) != (self.hr, self.spo2):
                self.hr, self.spo2 = hr, spo2
                self._emit(pr.build_vitals(self.seq + 1, now, hr, spo2))

        if self.cal_done_ms is not None and now >= self.cal_done_ms:
            self.cal_done_ms = None
            for k in range(len(FREQS_HZ)):
                self._send_cal(k)
            self._log("BioZ: calibration done (simulated)")

        if now - self.last_flush >= c["buf"]:
            self.last_flush = now
            self._flush()
        if now - self.last_status >= 1000:
            self.last_status = now
            self._send_status()
