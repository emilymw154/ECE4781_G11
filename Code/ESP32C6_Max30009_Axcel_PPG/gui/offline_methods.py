"""
offline_methods.py - numbered processing methods for the Offline tab.

Load a recording CSV, pick a channel, then run one method or a pipeline of
methods by number (for example "3, 7, 14" = remove spikes, then band-pass to
the breathing band, then detect apneas). Every channel is first put on an even
time grid (processing.uniform_resample), because every filter below assumes
evenly spaced samples. Gaps stay NaN and are bridged only inside a filter.

Each method lists WHY you would use it. "~time" in the GUI is measured on
YOUR computer when the tab opens (each method is timed on a test signal and
scaled to the number of samples in the loaded channel), so it is an estimate.

To add a method: write a function f(x, fs, ctx, **params) that returns a
Result, and add one Method(...) line to METHODS.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from datetime import datetime

import numpy as np
import pandas as pd
from scipy import signal

import processing as P

try:
    import pywt
    HAVE_PYWT = True
except ImportError:
    HAVE_PYWT = False


# --------------------------------------------------------------- loading ---
# name shown in the GUI -> (row_type, CSV column)
CHANNELS = {
    "BioZ R (Ohm)": ("bioz", "z_real_ohm"),
    "BioZ X (Ohm)": ("bioz", "z_imag_ohm"),
    "BioZ |Z| (Ohm)": ("bioz", "z_mag_ohm"),
    "BioZ phase (deg)": ("bioz", "z_phase_deg"),
    "BioZ I (counts)": ("bioz", "bioz_i_counts"),
    "BioZ Q (counts)": ("bioz", "bioz_q_counts"),
    "Accel X (mg)": ("accel", "ax_mg"),
    "Accel Y (mg)": ("accel", "ay_mg"),
    "Accel Z (mg)": ("accel", "az_mg"),
    "Heart rate (bpm)": ("vitals", "hr_bpm"),
    "SpO2 (%)": ("vitals", "spo2_pct"),
    "PPG red (counts)": ("ppgraw", "ppg_red"),
    "PPG IR (counts)": ("ppgraw", "ppg_ir"),
    "Motion RMS (mg)": ("computed", "motion_rms_mg"),
    "Breath rate (bpm)": ("computed", "breath_rate_bpm"),
    "Neck fluid change (%)": ("computed", "nfv_change_pct"),
    "ECW index": ("computed", "ecw_index"),
}


def local_to_unix(date: pd.Series, tod: pd.Series) -> pd.Series:
    """CSV date + time columns (local wall-clock time) -> Unix seconds, the
    inverse of datastore.date_time_str. Uses the PC's time zone rules, so a
    recording across a daylight-saving change still lines up."""
    dt = pd.to_datetime(date.astype(str) + " " + tod.astype(str), format="%Y-%m-%d %H:%M:%S.%f",
                        errors="coerce")
    naive = (dt - pd.Timestamp("1970-01-01")) / pd.Timedelta(seconds=1)   # local time read as if UTC
    out = pd.Series(np.nan, index=dt.index)
    ok = dt.notna()
    if ok.any():
        # UTC offset (s) for each row; usually one value, so do it per unique hour
        hours = dt[ok].dt.floor("h")
        off = {h: datetime(h.year, h.month, h.day, h.hour).astimezone().utcoffset().total_seconds()
               for h in hours.unique()}
        out[ok] = naive[ok] - hours.map(off)
    return out


class Recording:
    """A loaded CSV, split into channels of (time, value)."""

    def __init__(self, path: str):
        self.path = path
        from datastore import read_metadata
        self.meta, skip = read_metadata(path)      # "# key: value" lines at the top (newer recordings)
        df = pd.read_csv(path, low_memory=False, dtype={"date": str, "time": str}, skiprows=skip)
        if "unix_time" in df:           # recordings made before v1.0.3
            df["unix_time"] = pd.to_numeric(df["unix_time"], errors="coerce")
        else:
            df["unix_time"] = local_to_unix(df["date"], df["time"])
        self.df = df
        self.t0 = float(df["unix_time"].min())
        self.channels: dict[str, tuple[np.ndarray, np.ndarray]] = {}
        for name, (rt, col) in CHANNELS.items():
            sub = df[df["row_type"] == rt]
            if col not in sub or sub.empty:
                continue
            v = pd.to_numeric(sub[col], errors="coerce").to_numpy(float)
            t = sub["unix_time"].to_numpy(float)
            ok = np.isfinite(v) & np.isfinite(t)
            if ok.sum() >= 3:
                self.channels[name] = (t[ok], v[ok])
        # sweep points per frequency
        sw = df[df["row_type"] == "sweep"]
        for f in sorted(pd.to_numeric(sw.get("bioz_freq_hz", pd.Series(dtype=float)), errors="coerce").dropna().unique()):
            s = sw[pd.to_numeric(sw["bioz_freq_hz"], errors="coerce") == f]
            t = s["unix_time"].to_numpy(float)
            for lbl, col in (("R", "z_real_ohm"), ("X", "z_imag_ohm")):
                v = pd.to_numeric(s[col], errors="coerce").to_numpy(float)
                if np.isfinite(v).sum() >= 2:
                    self.channels[f"Sweep {lbl} {f / 1000:.0f} kHz (Ohm)"] = (t, v)
        # gaps, marks and accelerometer-triggered stretches for shading
        g = df[df["row_type"] == "gap"]
        self.gaps = []
        for _, r in g.iterrows():
            note = str(r.get("note", ""))
            dur = _parse_gap_s(note)
            self.gaps.append((r["unix_time"], r["unix_time"] + dur, note))
        m = df[df["row_type"] == "mark"]
        self.marks = list(zip(m["unix_time"].to_numpy(float), m["note"].astype(str)))
        self.triggered = _runs(df, "accel_triggered")

    def channel(self, name):
        return self.channels[name]


def _parse_gap_s(note: str) -> float:
    try:
        return float(note.split("gap ")[1].split(" s")[0])
    except Exception:
        return 0.0


def _runs(df, col):
    """Time ranges where a 0/1 column is 1."""
    if col not in df:
        return []
    d = df[["unix_time", col]].dropna()
    d = d[pd.to_numeric(d[col], errors="coerce").notna()]
    if d.empty:
        return []
    t = d["unix_time"].to_numpy(float)
    v = pd.to_numeric(d[col]).to_numpy(int)
    out, start = [], None
    for ti, vi in zip(t, v):
        if vi and start is None:
            start = ti
        elif not vi and start is not None:
            out.append((start, ti))
            start = None
    if start is not None:
        out.append((start, t[-1]))
    return out


# --------------------------------------------------------------- framework ---
@dataclass
class Param:
    key: str
    label: str
    default: float
    lo: float
    hi: float
    step: float = 1.0
    decimals: int = 2


@dataclass
class Result:
    y: np.ndarray | None = None                    # same grid as the input
    extra: dict = field(default_factory=dict)      # more curves on the same grid: name -> array
    spectrum: tuple | None = None                  # (f_hz, power) for spectral methods
    events: list = field(default_factory=list)     # (start_unix, end_unix, label)
    text: str = ""


@dataclass
class Method:
    num: int
    name: str
    why: str
    func: callable
    params: list = field(default_factory=list)
    est_s_per_sample: float = float("nan")

    def defaults(self):
        return {p.key: p.default for p in self.params}


class Ctx:
    """What a method can see besides its own input: the whole recording, on
    the same time grid as the input."""

    def __init__(self, rec: Recording | None, t: np.ndarray):
        self.rec, self.t = rec, t

    def other(self, name):
        if self.rec is None or name not in self.rec.channels:
            return None
        tt, vv = self.rec.channels[name]
        return np.interp(self.t, tt, vv, left=np.nan, right=np.nan)


def _n(s, fs):
    return max(1, int(round(s * fs)))


# ------------------------------------------------------------------ methods ---
def m_moving_average(x, fs, ctx, win_s):
    n = _n(win_s, fs)
    return Result(y=pd.Series(P.fill_nans(x)).rolling(n, center=True, min_periods=1).mean().to_numpy())


def m_median(x, fs, ctx, win_s):
    n = _n(win_s, fs) | 1
    return Result(y=pd.Series(P.fill_nans(x)).rolling(n, center=True, min_periods=1).median().to_numpy())


def m_hampel(x, fs, ctx, win_s, n_sigma):
    s = pd.Series(P.fill_nans(x))
    n = _n(win_s, fs) | 1
    med = s.rolling(n, center=True, min_periods=1).median()
    mad = (s - med).abs().rolling(n, center=True, min_periods=1).median() * 1.4826
    bad = (s - med).abs() > n_sigma * mad
    y = s.where(~bad, med).to_numpy()
    return Result(y=y, text=f"Replaced {int(bad.sum())} outlier samples ({100 * bad.mean():.2f} %)")


def m_detrend(x, fs, ctx, win_s):
    n = _n(win_s, fs) | 1
    base = pd.Series(P.fill_nans(x)).rolling(n, center=True, min_periods=1).median().to_numpy()
    return Result(y=P.fill_nans(x) - base, extra={"removed baseline": base})


def m_lowpass(x, fs, ctx, cut_hz, order):
    return Result(y=P.butter_filter(x, fs, high=cut_hz, order=int(order)))


def m_highpass(x, fs, ctx, cut_hz, order):
    return Result(y=P.butter_filter(x, fs, low=cut_hz, order=int(order)))


def m_band_resp(x, fs, ctx, low_hz, high_hz, order):
    y = P.butter_filter(x, fs, low_hz, high_hz, int(order))
    rate, q = P.dominant_rate_bpm(y, fs, band=(low_hz, high_hz))
    return Result(y=y, text=f"Dominant breathing rate {rate:.1f} breaths/min (peak/mean power {q:.1f})")


def m_band_card(x, fs, ctx, low_hz, high_hz, order):
    if fs < 2.2 * high_hz:
        return Result(y=None, text=f"Needs a sample rate above {2.2 * high_hz:.0f} Hz (this channel: {fs:.1f} Hz)")
    y = P.butter_filter(x, fs, low_hz, high_hz, int(order))
    rate, q = P.dominant_rate_bpm(y, fs, band=(low_hz, high_hz))
    return Result(y=y, text=f"Dominant cardiac rate {rate:.0f} beats/min (peak/mean power {q:.1f})")


def m_notch(x, fs, ctx, f0_hz, q):
    if fs <= 2 * f0_hz:
        return Result(y=None, text=f"Not applicable: {f0_hz:.0f} Hz is above half the sample rate ({fs / 2:.1f} Hz), "
                                   "so mains hum cannot appear in this channel at that frequency.")
    b, a = signal.iirnotch(f0_hz, q, fs)
    return Result(y=signal.filtfilt(b, a, P.fill_nans(x)))


def m_savgol(x, fs, ctx, win_s, polyorder):
    n = _n(win_s, fs) | 1
    po = int(min(polyorder, n - 1))
    return Result(y=signal.savgol_filter(P.fill_nans(x), n, po))


def m_wavelet_denoise(x, fs, ctx, level):
    if not HAVE_PYWT:
        return Result(text="PyWavelets is not installed (pip install PyWavelets)")
    xx = P.fill_nans(x)
    w = pywt.Wavelet("db4")
    lvl = int(min(level, pywt.dwt_max_level(len(xx), w.dec_len)))
    c = pywt.wavedec(xx, w, level=lvl)
    sigma = np.median(np.abs(c[-1])) / 0.6745               # noise level from the finest detail
    thr = sigma * np.sqrt(2 * np.log(len(xx)))               # universal threshold
    c = [c[0]] + [pywt.threshold(d, thr, mode="soft") for d in c[1:]]
    y = pywt.waverec(c, w)[: len(xx)]
    return Result(y=y, text=f"db4, {lvl} levels, threshold {thr:.4g}")


def m_wavelet_band(x, fs, ctx, low_hz, high_hz):
    if not HAVE_PYWT:
        return Result(text="PyWavelets is not installed (pip install PyWavelets)")
    xx = P.fill_nans(x)
    w = pywt.Wavelet("db4")
    lvl = pywt.dwt_max_level(len(xx), w.dec_len)
    c = pywt.wavedec(xx - np.mean(xx), w, level=lvl)
    keep = []
    # detail level j (1 = finest) covers roughly fs/2^(j+1) .. fs/2^j
    for k in range(len(c)):
        if k == 0:
            keep.append(np.zeros_like(c[0]))
            continue
        j = lvl - k + 1
        f_hi, f_lo = fs / 2 ** j, fs / 2 ** (j + 1)
        keep.append(c[k] if (f_hi > low_hz and f_lo < high_hz) else np.zeros_like(c[k]))
    y = pywt.waverec(keep, w)[: len(xx)]
    return Result(y=y, text="Kept detail levels overlapping the band (dyadic bands are approximate)")


def m_nlms(x, fs, ctx, order, mu):
    refs = [ctx.other(f"Accel {a} (mg)") for a in "XYZ"]
    if any(r is None for r in refs):
        return Result(text="Needs the accelerometer channels in the same recording")
    resp_band = lambda v: P.butter_filter(v, fs, *P.RESP_BAND_HZ)
    target = resp_band(x)
    refs = [P.butter_filter(r, fs, 0.05, min(5.0, 0.45 * fs)) for r in refs]
    y, est = P.nlms_cancel(target, refs, order=int(order), mu=mu)
    return Result(y=y, extra={"band-passed input": target, "estimated motion artifact": est},
                  text="Compare the band-passed input with the output: what disappeared was predictable from motion.")


def m_events(x, fs, ctx, apnea_drop_pct, hypopnea_drop_pct, min_dur_s):
    resp = P.butter_filter(x, fs, *P.RESP_BAND_HZ)
    st, sv = None, None
    if ctx.rec and "SpO2 (%)" in ctx.rec.channels:
        st, sv = ctx.rec.channels["SpO2 (%)"]
    ev = P.detect_breathing_events(ctx.t, resp, fs, st, sv, apnea_drop=apnea_drop_pct / 100,
                                   hypopnea_drop=hypopnea_drop_pct / 100, min_dur_s=min_dur_s)
    env = P.breathing_envelope(resp, fs)
    hours = (ctx.t[-1] - ctx.t[0]) / 3600 if len(ctx.t) else 0
    n_a = sum(e["kind"] == "apnea" for e in ev)
    n_h = sum(e["kind"] == "hypopnea" for e in ev)
    n_u = sum(e["kind"] == "hypopnea?" for e in ev)
    idx = (n_a + n_h) / hours if hours > 0 else float("nan")
    txt = (f"{n_a} apneas, {n_h} hypopneas (SpO2-confirmed), {n_u} unconfirmed, over {hours * 60:.1f} min. "
           f"Events per hour (apnea + confirmed hypopnea): {idx:.1f}. Screening indicator only, not an AHI.")
    return Result(y=resp, extra={"breath amplitude": env},
                  events=[(e["start"], e["end"], e["kind"]) for e in ev], text=txt)


def m_welch(x, fs, ctx, seg_s):
    xx = P.fill_nans(x)
    nper = int(min(len(xx), seg_s * fs))
    f, p = signal.welch(xx - xx.mean(), fs=fs, nperseg=nper, detrend="linear")
    k = np.argmax(p[1:]) + 1 if len(p) > 1 else 0
    return Result(spectrum=(f, p), text=f"Largest peak at {f[k]:.3f} Hz = {f[k] * 60:.1f} per minute")


def m_motion_rms(x, fs, ctx):
    refs = [ctx.other(f"Accel {a} (mg)") for a in "XYZ"]
    if any(r is None for r in refs):
        return Result(text="Needs the accelerometer channels in the same recording")
    return Result(y=P.motion_rms(*refs, fs), text="Same algorithm as the firmware (gravity 2 s, RMS 1 s)")


def m_nfv(x, fs, ctx, baseline_min):
    xx = P.fill_nans(x)
    n = _n(baseline_min * 60, fs)
    base = float(np.nanmedian(xx[:n]))
    smooth = pd.Series(xx).rolling(_n(10, fs), center=True, min_periods=1).median().to_numpy()
    return Result(y=P.nfv_change_pct(smooth, base),
                  text=f"Baseline resistance {base:.3f} Ohm (median of the first {baseline_min:g} min). "
                       "Use on a resistance channel (BioZ R).")


METHODS = [
    Method(1, "Moving average", "Smooths random noise; simplest filter. Blurs sharp changes.",
           m_moving_average, [Param("win_s", "Window (s)", 1.0, 0.02, 600, 0.1)]),
    Method(2, "Median filter", "Removes short spikes while keeping steps sharp (better than averaging for "
           "electrode pops).", m_median, [Param("win_s", "Window (s)", 1.0, 0.02, 600, 0.1)]),
    Method(3, "Hampel outlier filter", "Replaces only samples far from the local median (n x MAD, a robust "
           "spread measure); leaves good data untouched (Hampel 1974).", m_hampel,
           [Param("win_s", "Window (s)", 2.0, 0.1, 600, 0.1), Param("n_sigma", "Threshold (n sigma)", 3.0, 1, 10, 0.5)]),
    Method(4, "Remove slow drift (moving-median detrend)", "Subtracts a long rolling median so slow baseline "
           "changes (fluid shift, electrode settling) do not hide faster signals.", m_detrend,
           [Param("win_s", "Window (s)", 60.0, 1, 3600, 1)]),
    Method(5, "Butterworth low-pass", "Keeps slow content, removes fast noise. Zero-phase (no time shift).",
           m_lowpass, [Param("cut_hz", "Cut-off (Hz)", 1.0, 0.001, 100, 0.05, 3), Param("order", "Order", 2, 1, 8)]),
    Method(6, "Butterworth high-pass", "Removes baseline and slow drift. Zero-phase.", m_highpass,
           [Param("cut_hz", "Cut-off (Hz)", 0.05, 0.001, 100, 0.01, 3), Param("order", "Order", 2, 1, 8)]),
    Method(7, "Band-pass: breathing (0.1 - 0.7 Hz)", "Isolates breathing (6 - 42 breaths/min) from the "
           "impedance or the accelerometer, then reports the dominant rate.", m_band_resp,
           [Param("low_hz", "Low (Hz)", 0.1, 0.01, 5, 0.01, 3), Param("high_hz", "High (Hz)", 0.7, 0.05, 10, 0.05, 3),
            Param("order", "Order", 2, 1, 8)]),
    Method(8, "Band-pass: cardiac (0.7 - 3.5 Hz)", "Isolates the heartbeat (42 - 210 beats/min); useful on raw "
           "PPG or on the small cardiac ripple in the impedance.", m_band_card,
           [Param("low_hz", "Low (Hz)", 0.7, 0.1, 10, 0.05, 3), Param("high_hz", "High (Hz)", 3.5, 0.5, 20, 0.1, 3),
            Param("order", "Order", 2, 1, 8)]),
    Method(9, "Notch (mains 60 Hz)", "Removes power-line hum. Only meaningful when the channel is sampled above "
           "twice the notch frequency.", m_notch,
           [Param("f0_hz", "Frequency (Hz)", 60.0, 1, 500, 1), Param("q", "Quality factor", 30.0, 1, 100, 1)]),
    Method(10, "Savitzky-Golay smoothing", "Fits a small polynomial in a sliding window: smooths noise but keeps "
           "peak height and shape better than a moving average (Savitzky & Golay 1964).", m_savgol,
           [Param("win_s", "Window (s)", 1.0, 0.05, 120, 0.05), Param("polyorder", "Polynomial order", 3, 1, 6)]),
    Method(11, "Wavelet denoise (db4, soft threshold)", "Shrinks small wavelet coefficients (mostly noise) and "
           "keeps large ones (signal); handles non-stationary signals (Donoho & Johnstone 1994).",
           m_wavelet_denoise, [Param("level", "Levels", 6, 1, 12)]),
    Method(12, "Wavelet band extraction", "Rebuilds the signal from only the wavelet levels in a frequency band; "
           "an alternative to Butterworth for breathing that adapts better to sudden changes.", m_wavelet_band,
           [Param("low_hz", "Low (Hz)", 0.1, 0.001, 50, 0.01, 3), Param("high_hz", "High (Hz)", 0.7, 0.01, 100, 0.05, 3)]),
    Method(13, "NLMS motion cancellation (uses accelerometer)", "Adaptive filter learns how motion leaks into "
           "the impedance and subtracts it (Widrow & Hoff 1960; Haykin 2002). Run on BioZ R.", m_nlms,
           [Param("order", "Filter taps", 8, 1, 64), Param("mu", "Step size mu", 0.05, 0.001, 1, 0.005, 3)]),
    Method(14, "Breathing events (AASM-adapted)", "Finds apnea / hypopnea candidates from the breathing "
           "amplitude, confirming hypopneas with SpO2 (Berry et al. 2012). Run on BioZ R.", m_events,
           [Param("apnea_drop_pct", "Apnea drop (%)", 90, 50, 100, 1), Param("hypopnea_drop_pct", "Hypopnea drop (%)", 30, 10, 90, 1),
            Param("min_dur_s", "Minimum duration (s)", 20, 1, 120, 1)]),
    Method(15, "Welch spectrum", "Power at each frequency (Welch 1967). Shows breathing, heart and noise peaks.",
           m_welch, [Param("seg_s", "Segment (s)", 60, 2, 3600, 1)]),
    Method(16, "Motion RMS (recomputed from accelerometer)", "Same movement measure as the device, so you can "
           "try other thresholds offline.", m_motion_rms, []),
    Method(17, "Neck fluid change % (from resistance)", "Delta NFV % = ((R_baseline / R)^(2/3) - 1) x 100 "
           "(from NFV = (rho^2 L^5 C^2 / (4 pi R^2))^(1/3), Gavrilovic et al. 2015). Positive = more neck fluid.",
           m_nfv,
           [Param("baseline_min", "Baseline (min)", 1.0, 0.1, 120, 0.5)]),
]
BY_NUM = {m.num: m for m in METHODS}


def prepare(rec: Recording, name: str, fs: float | None = None):
    """Channel -> even grid. Returns (t, x, fs)."""
    t, v = rec.channel(name)
    return P.uniform_resample(t, v, fs)


def run_pipeline(nums, x, fs, ctx, params_by_num):
    """Run methods in order, feeding each output to the next.
    Returns (final Result, list of (num, Result, seconds))."""
    steps, cur, last = [], x, Result(y=x)
    for n in nums:
        m = BY_NUM[n]
        t0 = time.perf_counter()
        r = m.func(cur, fs, ctx, **params_by_num.get(n, m.defaults()))
        steps.append((n, r, time.perf_counter() - t0))
        last = r
        if r.y is not None:
            cur = r.y
        else:
            break
    return last, steps


def benchmark(n_samples=6000, fs=50.0):
    """Time every method on a synthetic signal; store seconds per sample."""
    t = np.arange(n_samples) / fs
    x = 30 + 0.2 * np.sin(2 * np.pi * 0.25 * t) + 0.02 * np.random.default_rng(0).standard_normal(n_samples)

    class FakeRec:
        channels = {f"Accel {a} (mg)": (t, 1000 * (a == "Y") + np.random.default_rng(1).standard_normal(n_samples))
                    for a in "XYZ"}
        channels["SpO2 (%)"] = (t[::200], 97 + 0 * t[::200])

    ctx = Ctx(FakeRec(), t)
    for m in METHODS:
        t0 = time.perf_counter()
        try:
            m.func(x, fs, ctx, **m.defaults())
        except Exception:
            pass
        m.est_s_per_sample = (time.perf_counter() - t0) / n_samples


def fmt_time(s):
    if not np.isfinite(s):
        return "?"
    if s < 0.1:
        return "<0.1 s"
    if s < 60:
        return f"~{s:.1f} s"
    return f"~{s / 60:.1f} min"
