"""
protocol.py - Bluetooth LE packet format, mirrored from the firmware's protocol.h.

Every packet starts with an 8-byte little-endian header:
    u8 type | u8 version | u16 seq | u32 t_ms
Batches then carry samples with a u16 millisecond offset from t_ms, so every
sample keeps its true device time even though it arrived in a batch.

If you change protocol.h in the firmware, change this file to match.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

SERVICE_UUID = "6e0a0001-7b3c-4f0e-9c1a-2b5d0c0ffee1"
DATA_UUID = "6e0a0002-7b3c-4f0e-9c1a-2b5d0c0ffee1"
CMD_UUID = "6e0a0003-7b3c-4f0e-9c1a-2b5d0c0ffee1"
DEVICE_NAME = "NeckBioZ"
PROTOCOL_VERSION = 1

PKT_STATUS, PKT_ACCEL, PKT_BIOZ, PKT_VITALS, PKT_PPGRAW = 0x01, 0x02, 0x03, 0x04, 0x05
PKT_SWEEP, PKT_CAL, PKT_LOG, PKT_INFO = 0x06, 0x07, 0x08, 0x09

HEADER = struct.Struct("<BBHI")
STATUS = struct.Struct("<BBHHHff9HBB")
ACCEL_S = struct.Struct("<Hhhh")
BIOZ_S = struct.Struct("<Hff")
PPG_S = struct.Struct("<HII")
VITALS = struct.Struct("<hh")
SWEEP = struct.Struct("<HBBfffH")
CAL = struct.Struct("<BB8f")
INFO_HEAD = struct.Struct("<8sBbBBfff")
INFO_FREQ = struct.Struct("<ff")

# Status flag bits (protocol.h StatusFlags)
ST_ACCEL_OK, ST_PPG_OK, ST_BIOZ_OK, ST_CAL_VALID = 1, 2, 4, 8
ST_ACCEL_TRIG, ST_BIOZ_RUNNING, ST_ELECTRODE_OFF, ST_PPG_RAW = 16, 32, 64, 128
ST_MOTION_NOW, ST_PPG_RUNNING, ST_CAL_RUNNING, ST_SWEEP_RUNNING = 256, 512, 1024, 2048
ST_EXT_CLOCK, ST_BIOZ_ENABLED = 4096, 8192   # BIOZ_ENABLED: user sent BIOZ ON (off at boot)

REC_NAMES = {0: "Demo", 1: "Idle", 2: "Scheduled", 3: "Triggered"}
MODE_NAMES = {0: "Demo", 1: "Use"}


@dataclass
class Header:
    type: int
    version: int
    seq: int
    t_ms: int


@dataclass
class Status:
    mode: int
    rec_state: int
    flags: int
    buffer_ms: int
    sample_hz_set: int
    accel_hz: float
    bioz_hz: float
    motion_thr_mg: int
    motion_rms_mg: int
    quiet_s: int
    next_rec_s: int
    use_period_min: int
    use_record_min: int
    use_quiet_min: int
    sweep_period_s: int
    motion_events: int
    bioz_freq_idx: int
    payload_max: int

    def flag(self, bit: int) -> bool:
        return bool(self.flags & bit)


@dataclass
class CalCoef:
    """Calibration coefficients for one frequency (MAX30009 datasheet p. 46-47)."""
    freq_idx: int
    ok: bool
    freq_hz: float
    rcal_ohm: float
    i_off: float
    q_off: float
    i_coef: float
    q_coef: float
    i_ph_deg: float
    q_ph_deg: float


@dataclass
class Info:
    fw: str
    part_id: int
    bist_err: int
    num_freqs: int
    primary_idx: int
    ipk_a: float
    gain_vv: float
    vref_v: float
    freqs_hz: list = field(default_factory=list)
    srs_hz: list = field(default_factory=list)


def parse(data: bytes):
    """Decode one notification. Returns (Header, kind, payload) or None.

    kind / payload:
      "status" Status
      "accel"  list of (t_ms, x_mg, y_mg, z_mg)
      "bioz"   (freq_idx, list of (t_ms, i_counts, q_counts))
      "vitals" (hr_bpm or None, spo2_pct or None)
      "ppgraw" list of (t_ms, red, ir)
      "sweep"  dict(sweep_id, freq_idx, last, freq_hz, i, q, n)
      "cal"    CalCoef
      "log"    str
      "info"   Info
    """
    if len(data) < HEADER.size:
        return None
    h = Header(*HEADER.unpack_from(data, 0))
    p = HEADER.size
    t = h.type
    try:
        if t == PKT_STATUS:
            return h, "status", Status(*STATUS.unpack_from(data, p))
        if t == PKT_ACCEL:
            n = data[p]
            p += 1
            out = []
            for k in range(n):
                dt, x, y, z = ACCEL_S.unpack_from(data, p + k * ACCEL_S.size)
                out.append((h.t_ms + dt, x, y, z))
            return h, "accel", out
        if t == PKT_BIOZ:
            n, fidx = data[p], data[p + 1]
            p += 2
            out = []
            for k in range(n):
                dt, i, q = BIOZ_S.unpack_from(data, p + k * BIOZ_S.size)
                out.append((h.t_ms + dt, i, q))
            return h, "bioz", (fidx, out)
        if t == PKT_PPGRAW:
            n = data[p]
            p += 1
            out = []
            for k in range(n):
                dt, red, ir = PPG_S.unpack_from(data, p + k * PPG_S.size)
                out.append((h.t_ms + dt, red, ir))
            return h, "ppgraw", out
        if t == PKT_VITALS:
            hr, spo2 = VITALS.unpack_from(data, p)
            return h, "vitals", (hr if hr > 0 else None, spo2 if spo2 > 0 else None)
        if t == PKT_SWEEP:
            sid, fidx, last, fhz, i, q, n = SWEEP.unpack_from(data, p)
            return h, "sweep", dict(sweep_id=sid, freq_idx=fidx, last=bool(last), freq_hz=fhz, i=i, q=q, n=n)
        if t == PKT_CAL:
            v = CAL.unpack_from(data, p)
            return h, "cal", CalCoef(v[0], bool(v[1]), *v[2:])
        if t == PKT_LOG:
            return h, "log", data[p:].decode("ascii", "replace")
        if t == PKT_INFO:
            fw, pid, berr, nf, prim, ipk, gain, vref = INFO_HEAD.unpack_from(data, p)
            p += INFO_HEAD.size
            info = Info(fw.split(b"\0")[0].decode(), pid, berr, nf, prim, ipk, gain, vref)
            for k in range(min(nf, 8)):
                f, sr = INFO_FREQ.unpack_from(data, p + k * INFO_FREQ.size)
                info.freqs_hz.append(f)
                info.srs_hz.append(sr)
            return h, "info", info
    except struct.error:
        return None
    return None


# ------------------------------------------------------------------ builders --
# Used by the simulator so that it produces exactly what the firmware sends.
def header(ptype: int, seq: int, t_ms: int) -> bytes:
    return HEADER.pack(ptype, PROTOCOL_VERSION, seq & 0xFFFF, t_ms & 0xFFFFFFFF)


def build_status(seq, t_ms, s: Status) -> bytes:
    return header(PKT_STATUS, seq, t_ms) + STATUS.pack(
        s.mode, s.rec_state, s.flags, s.buffer_ms, s.sample_hz_set, s.accel_hz, s.bioz_hz,
        s.motion_thr_mg, s.motion_rms_mg, s.quiet_s, s.next_rec_s, s.use_period_min,
        s.use_record_min, s.use_quiet_min, s.sweep_period_s, s.motion_events,
        s.bioz_freq_idx, s.payload_max)


def build_accel(seq, samples) -> bytes:
    t0 = samples[0][0]
    return header(PKT_ACCEL, seq, t0) + bytes([len(samples)]) + b"".join(
        ACCEL_S.pack(t - t0, x, y, z) for t, x, y, z in samples)


def build_bioz(seq, fidx, samples) -> bytes:
    t0 = samples[0][0]
    return header(PKT_BIOZ, seq, t0) + bytes([len(samples), fidx]) + b"".join(
        BIOZ_S.pack(t - t0, i, q) for t, i, q in samples)


def build_vitals(seq, t_ms, hr, spo2) -> bytes:
    return header(PKT_VITALS, seq, t_ms) + VITALS.pack(hr, spo2)


def build_sweep(seq, t_ms, sid, fidx, last, fhz, i, q, n) -> bytes:
    return header(PKT_SWEEP, seq, t_ms) + SWEEP.pack(sid, fidx, int(last), fhz, i, q, n)


def build_cal(seq, t_ms, c: CalCoef) -> bytes:
    return header(PKT_CAL, seq, t_ms) + CAL.pack(c.freq_idx, int(c.ok), c.freq_hz, c.rcal_ohm, c.i_off,
                                                 c.q_off, c.i_coef, c.q_coef, c.i_ph_deg, c.q_ph_deg)


def build_log(seq, t_ms, text: str) -> bytes:
    return header(PKT_LOG, seq, t_ms) + text.encode("ascii", "replace")


def build_info(seq, t_ms, info: Info) -> bytes:
    body = INFO_HEAD.pack(info.fw.encode()[:8].ljust(8, b"\0"), info.part_id, info.bist_err, info.num_freqs,
                          info.primary_idx, info.ipk_a, info.gain_vv, info.vref_v)
    freqs = b"".join(INFO_FREQ.pack(f, s) for f, s in zip(info.freqs_hz, info.srs_hz))
    freqs += INFO_FREQ.pack(0, 0) * (8 - len(info.freqs_hz))
    return header(PKT_INFO, seq, t_ms) + body + freqs
