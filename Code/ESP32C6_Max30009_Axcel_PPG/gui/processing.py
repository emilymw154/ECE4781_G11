"""
processing.py - every signal-processing step used by the GUI, in one place.

Each function says WHAT it does, WHY it is done that way, and WHERE the method
comes from. Short (Author Year) citations refer to README.md, section
"References". Anything that is our own engineering choice rather than an
established method is marked "Design choice".

Contents
  1. BioZ conversion and calibration        counts_to_ohm, apply_calibration
  2. Generic filters                        butter_filter, uniform_resample
  3. Respiration                            respiration_signal, dominant_rate_bpm,
                                            accel_respiration
  4. Posture                                posture_from_gravity
  5. Motion                                 motion_rms (same algorithm as firmware)
  6. Motion-artifact cancellation           nlms_cancel
  7. Apnea / hypopnea / desaturation events detect_breathing_events, detect_desaturations
  8. Fluid indices                          nfv_ml, nfv_change_pct, ecw_fraction_index
  9. Raw PPG (only with a bare MAX30102)    ppg_hr_spo2
"""
from __future__ import annotations

import math

import numpy as np
from scipy import signal

# ============================================================================
# 1. BioZ conversion and calibration
# ============================================================================


def counts_to_ohm(counts, ipk_a: float, gain_vv: float, vref_v: float = 1.0):
    """MAX30009 ADC counts -> Ohm for a sine-wave current drive.

    Datasheet p. 38 (Analog Devices 2021):
        Z = ADC_COUNT x VREF / (2^19 x BIOZ_GAIN x 2/pi x I_MAG)
    2^19 is the positive full scale of the 20-bit ADC. The 2/pi factor appears
    because the chip demodulates the sine-wave signal with a square wave, which
    averages to 2/pi of the sine's peak (datasheet Figure 10).
    """
    return np.asarray(counts, dtype=float) * vref_v / (524288.0 * gain_vv * (2.0 / math.pi) * ipk_a)


def apply_calibration(i_ohm, q_ohm, cal):
    """Correct raw I/Q impedance with the per-frequency calibration.

    Exactly the datasheet's "apply the calibration coefficients" steps
    (p. 46-47):
      1. subtract offsets          I' = I - I_off,  Q' = Q - Q_off
      2. undo gain and phase       I_real = I'/I_coef cos(I_ph)   I_imag = I'/I_coef sin(I_ph)
                                   Q_real = Q'/Q_coef sin(Q_ph)   Q_imag = Q'/Q_coef cos(Q_ph)
      3. combine                   R = I_real - Q_real,  X = I_imag + Q_imag
    Returns (R, X, |Z|, phase_deg). R is resistance, X is reactance (the part
    caused by capacitance, e.g. cell membranes).
    If cal is None the raw values are returned unchanged (R = I, X = Q).
    """
    i_ohm = np.asarray(i_ohm, dtype=float)
    q_ohm = np.asarray(q_ohm, dtype=float)
    if cal is None or not cal.ok:
        r, x = i_ohm, q_ohm
    else:
        ip, qp = math.radians(cal.i_ph_deg), math.radians(cal.q_ph_deg)
        i1 = (i_ohm - cal.i_off) / cal.i_coef
        q1 = (q_ohm - cal.q_off) / cal.q_coef
        r = i1 * math.cos(ip) - q1 * math.sin(qp)
        x = i1 * math.sin(ip) + q1 * math.cos(qp)
    mag = np.hypot(r, x)
    ph = np.degrees(np.arctan2(x, r))
    return r, x, mag, ph


# ============================================================================
# 2. Generic filters
# ============================================================================


def butter_filter(x, fs: float, low: float | None = None, high: float | None = None, order: int = 2):
    """Zero-phase Butterworth filter (band-pass, low-pass or high-pass).

    Butterworth: maximally flat pass band, so amplitudes inside the band are
    not distorted. Applied forward and backward (scipy filtfilt), which
    cancels the phase delay, so breaths stay aligned in time with the other
    sensors. Second-order sections are used for numerical stability at the
    very low cut-offs used for breathing (0.1 Hz at 50 Hz sampling).
    NaN samples are linearly bridged before filtering.
    """
    x = np.asarray(x, dtype=float)
    if len(x) < 10 or fs <= 0:
        return x.copy()
    x = fill_nans(x)
    nyq = fs / 2.0
    if low and high:
        high = min(high, 0.95 * nyq)
        if low >= high:
            return x - np.mean(x)
        sos = signal.butter(order, [low / nyq, high / nyq], btype="bandpass", output="sos")
    elif high:
        sos = signal.butter(order, min(high, 0.95 * nyq) / nyq, btype="lowpass", output="sos")
    elif low:
        sos = signal.butter(order, low / nyq, btype="highpass", output="sos")
    else:
        return x.copy()
    padlen = min(len(x) - 1, 3 * (2 * len(sos) + 1) * 10)
    return signal.sosfiltfilt(sos, x, padlen=padlen)


def fill_nans(x):
    """Linear interpolation across NaN gaps (edges held constant)."""
    x = np.asarray(x, dtype=float).copy()
    bad = ~np.isfinite(x)
    if bad.all():
        return np.zeros_like(x)
    if bad.any():
        idx = np.arange(len(x))
        x[bad] = np.interp(idx[bad], idx[~bad], x[~bad])
    return x


def uniform_resample(t, x, fs: float | None = None, max_gap_s: float | None = None):
    """Put irregular samples onto an even time grid (needed before filtering).

    Bluetooth batching keeps the true sample times, but samples from
    different packets can be slightly uneven. Digital filters assume an even
    grid, so samples are linearly interpolated onto one. fs defaults to the
    median sample rate. Gaps longer than max_gap_s (default: 1 s, or 5 sample
    periods for slow channels such as SpO2) are filled with NaN, not invented.
    Returns (t_uniform, x_uniform, fs).
    """
    t = np.asarray(t, dtype=float)
    x = np.asarray(x, dtype=float)
    ok = np.isfinite(t) & np.isfinite(x)
    t, x = t[ok], x[ok]
    if len(t) < 3:
        return t, x, 0.0
    order = np.argsort(t)
    t, x = t[order], x[order]
    if fs is None:
        dt = np.median(np.diff(t))
        fs = 1.0 / dt if dt > 0 else 1.0
    tu = np.arange(t[0], t[-1], 1.0 / fs)
    xu = np.interp(tu, t, x)
    # mark grid points that fall inside a real gap (no data for > max_gap_s)
    if max_gap_s is None:
        max_gap_s = max(1.0, 5.0 / fs)
    gaps = np.where(np.diff(t) > max_gap_s)[0]
    for g in gaps:
        xu[(tu > t[g]) & (tu < t[g + 1])] = np.nan
    return tu, xu, fs


# ============================================================================
# 3. Respiration
# ============================================================================
RESP_BAND_HZ = (0.1, 0.7)  # 6 - 42 breaths per minute


def respiration_signal(z, fs: float):
    """Breathing waveform from the 50 kHz impedance magnitude.

    Breathing changes the geometry and air content of the neck/thorax, which
    modulates the measured impedance by a fraction of an Ohm on top of a much
    larger baseline. A 0.1 - 0.7 Hz band-pass removes the baseline (and slow
    fluid shifts) and the cardiac pulse (about 1 Hz and up).
    Design choice: the band matches the 6 - 42 breaths/min range; the project
    proposal used 0.1 - 0.4 Hz (6 - 24 breaths/min) for PPG-derived breathing,
    widened here so fast breathing after an apnea is not filtered away.
    """
    return butter_filter(z, fs, *RESP_BAND_HZ, order=2)


def dominant_rate_bpm(x, fs: float, band=RESP_BAND_HZ):
    """Rate (per minute) of the strongest rhythm inside `band`, by Welch's method.

    Welch's method (Welch 1967) averages the spectra of overlapping windows,
    which gives a much steadier spectrum than one FFT of a noisy signal.
    Returns (rate_per_min, peak_quality). Quality = peak power / mean power in
    the band; values below about 3 mean "no clear rhythm".
    """
    x = fill_nans(np.asarray(x, dtype=float))
    if len(x) < fs * 8 or fs <= 0:
        return float("nan"), 0.0
    nper = int(min(len(x), fs * 20))
    f, p = signal.welch(x - np.mean(x), fs=fs, nperseg=nper, noverlap=nper // 2, detrend="linear")
    m = (f >= band[0]) & (f <= band[1])
    if not m.any() or p[m].sum() <= 0:
        return float("nan"), 0.0
    k = np.argmax(p[m])
    return float(f[m][k] * 60.0), float(p[m][k] / (np.mean(p[m]) + 1e-12))


def accel_respiration(ax, ay, az, fs: float):
    """Breathing waveform from the accelerometer (used when BioZ is off).

    Each breath slightly tilts the neck, so gravity shifts between axes.
    Each axis is band-passed to the breathing band, then principal component
    analysis (PCA: finds the direction of largest variation) combines the
    three axes into one signal, so the result does not depend on how the
    sensor is rotated on the neck. Motion artifacts dominate during movement,
    so this is only meaningful while the wearer is still.
    """
    m = np.vstack([butter_filter(a, fs, *RESP_BAND_HZ) for a in (ax, ay, az)])
    if m.shape[1] < 3:
        return np.zeros(m.shape[1])
    m = m - m.mean(axis=1, keepdims=True)
    _, _, vt = np.linalg.svd(m.T, full_matrices=False)
    return m.T @ vt[0]


# ============================================================================
# 4. Posture
# ============================================================================
# Axis convention for the device on the front of the neck. CHANGE THESE if the
# board is mounted differently (see README "Posture axes"):
#   BODY_UP_AXIS : the axis that points toward the head when standing
#   FRONT_AXIS   : the axis that points out of the front of the neck
#   LEFT_AXIS    : the axis that points toward the wearer's left
# Each is (axis index 0=x 1=y 2=z, sign +1 or -1).
# Re-oriented board mapping inferred from the user's physical checks:
# upright was classified as Left side, right-side as Upright, left-side as
# Prone, upside-down as Right side, while Supine was already correct.
# This corresponds to -X toward the head, +Z out of the front of the neck,
# and +Y toward the wearer's left. Verify with the live X/Y/Z gravity traces.
BODY_UP_AXIS = (0, -1)
FRONT_AXIS = (2, +1)
LEFT_AXIS = (1, +1)


def posture_from_gravity(gx, gy, gz):
    """Classify posture from the slow (gravity) part of the acceleration.

    At rest an accelerometer reads +1 g along whichever axis points UP.
      body-up axis near +1 g             -> Upright (standing / sitting)
      otherwise the person is lying; the axis closest to vertical gives:
      front axis up                      -> Supine (on the back)
      front axis down                    -> Prone (on the stomach)
      left axis up  (lying on right)     -> Right side
      left axis down (lying on left)     -> Left side
    Supine sleep is clinically relevant because OSA is often worse on the back
    (positional OSA).
    Returns (posture_label, tilt_deg) where tilt is the angle of the body axis
    from vertical (0 = upright, 90 = lying flat).
    """
    g = np.array([gx, gy, gz], dtype=float)
    n = np.linalg.norm(g)
    if not np.isfinite(n) or n < 1e-6:
        return "Unknown", float("nan")
    g = g / n
    up = BODY_UP_AXIS[1] * g[BODY_UP_AXIS[0]]
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, up))))
    if tilt < 45:
        return "Upright", tilt
    if up < -0.7:
        return "Inverted", tilt  # head-down; not a normal sleep-position class
    front = FRONT_AXIS[1] * g[FRONT_AXIS[0]]
    left = LEFT_AXIS[1] * g[LEFT_AXIS[0]]
    if abs(front) >= abs(left):
        return ("Supine" if front > 0 else "Prone"), tilt
    return ("Right side" if left > 0 else "Left side"), tilt


# ============================================================================
# 5. Motion (identical to firmware motion.h so the GUI can recompute offline)
# ============================================================================


def motion_rms(ax, ay, az, fs: float, gravity_tau_s=2.0, rms_tau_s=1.0):
    """Running RMS of the dynamic acceleration, in the same units as the input.

    A first-order low-pass (time constant 2 s) tracks gravity; subtracting it
    leaves movement; an exponential moving average of the squared movement
    (time constant 1 s) gives the RMS. Same maths as the firmware, so values
    match the motion threshold set on the Home tab.
    """
    a = np.vstack([fill_nans(ax), fill_nans(ay), fill_nans(az)]).astype(float)
    if a.shape[1] == 0:
        return np.array([])
    dt = 1.0 / fs
    ag, ar = 1 - math.exp(-dt / gravity_tau_s), 1 - math.exp(-dt / rms_tau_s)
    g = signal.lfilter([ag], [1, -(1 - ag)], a, axis=1, zi=a[:, :1] * (1 - ag))[0]
    d2 = ((a - g) ** 2).sum(axis=0)
    ms = signal.lfilter([ar], [1, -(1 - ar)], d2, zi=[0.0])[0]
    return np.sqrt(np.maximum(ms, 0))


# ============================================================================
# 6. Motion-artifact cancellation
# ============================================================================


def nlms_cancel(target, refs, order: int = 8, mu: float = 0.05):
    """Remove the part of `target` that is predictable from the accelerometer.

    Normalized least-mean-squares (NLMS) adaptive filter (Widrow & Hoff 1960;
    Haykin 2002). The accelerometer axes are the "reference": movement shows up
    in them AND in the impedance (electrodes shift, tissue deforms). The filter
    continuously learns how much of each reference (and its recent history,
    `order` taps) leaks into the target and subtracts that estimate. What is
    left is the part not explained by motion, which is ideally breathing.
    mu (0 - 1) sets how fast it adapts: larger tracks faster, but also starts
    removing breathing itself if breathing moves the sensor.
    Limitation: if breathing itself moves the accelerometer (it does, slightly),
    some true breathing is removed too. Compare raw vs compensated plots.
    Returns (cleaned, estimated_artifact).
    """
    y = fill_nans(np.asarray(target, dtype=float))
    R = np.vstack([fill_nans(np.asarray(r, dtype=float)) for r in refs])
    R = (R - R.mean(axis=1, keepdims=True)) / (R.std(axis=1, keepdims=True) + 1e-9)
    n_ref, n = R.shape
    L = n_ref * order
    w = np.zeros(L)
    est = np.zeros(n)
    buf = np.zeros((n_ref, order))
    ym = y - np.mean(y)
    for k in range(n):
        buf = np.roll(buf, 1, axis=1)
        buf[:, 0] = R[:, k]
        u = buf.ravel()
        est[k] = w @ u
        e = ym[k] - est[k]
        w += mu * e * u / (u @ u + 1e-6)
    return ym - est + np.mean(y), est


# ============================================================================
# 7. Breathing events
# ============================================================================


def breathing_envelope(resp, fs: float, win_s: float = 6.0):
    """Breath amplitude over time: sqrt(2) x moving RMS over ~one breath cycle.

    For a sine wave sqrt(2) x RMS equals the peak amplitude, so this tracks
    how deep each breath is while ignoring the in/out shape.
    """
    resp = fill_nans(resp)
    n = max(1, int(win_s * fs))
    ms = np.convolve(resp ** 2, np.ones(n) / n, mode="same")
    return np.sqrt(2 * np.maximum(ms, 0))


def detect_breathing_events(t, resp, fs: float, spo2_t=None, spo2=None, baseline_s=120.0,
                            apnea_drop=0.9, hypopnea_drop=0.3, min_dur_s=20.0, desat_pct=3.0):
    """Apnea / hypopnea candidates from a breathing signal.

    Rules adapted from the AASM scoring manual (Berry et al. 2012):
      apnea     : breathing amplitude falls by >= 90 % of baseline for >= 20 s
      hypopnea  : amplitude falls by >= 30 % for >= 20 s AND SpO2 drops >= 3 %
                  (if no SpO2 is available, hypopneas are reported as
                  "unconfirmed")
    Minimum duration: AASM uses 10 s. This project uses 20 s (min_dur_s) so a
    BioZ sweep, which pauses the 50 kHz stream for about 9.5 s, cannot by itself
    look like an event. Apnea and hypopnea share this value.
    Baseline = rolling median of the envelope over the preceding 2 minutes.
    IMPORTANT LIMITATION: the AASM rules are defined for airflow and
    respiratory-effort sensors. Neck impedance is a proxy that has not been
    validated against polysomnography here, so the count is a screening
    indicator, not a diagnosis.
    Returns a list of dicts: start, end, kind ("apnea"/"hypopnea"/"hypopnea?"),
    depth (fractional drop).
    """
    t = np.asarray(t, dtype=float)
    env = breathing_envelope(resp, fs)
    n_base = max(3, int(baseline_s * fs))
    # rolling median on a decimated copy (fast), then back to full rate
    step = max(1, int(fs))
    env_d = env[::step]
    k = max(3, n_base // step) | 1
    base_d = np.array([np.median(env_d[max(0, i - k):i + 1]) for i in range(len(env_d))])
    base = np.interp(np.arange(len(env)), np.arange(len(env_d)) * step, base_d)
    ratio = env / (base + 1e-12)

    events = []
    for kind, thr in (("apnea", 1 - apnea_drop), ("hypopnea", 1 - hypopnea_drop)):
        below = ratio < thr
        edges = np.diff(below.astype(int), prepend=0, append=0)
        starts, ends = np.where(edges == 1)[0], np.where(edges == -1)[0]
        for s, e in zip(starts, ends):
            if e - s < min_dur_s * fs:
                continue
            ev = dict(start=t[s], end=t[min(e, len(t) - 1)], kind=kind, depth=float(1 - ratio[s:e].mean()))
            if kind == "hypopnea":
                if any(a["kind"] == "apnea" and a["start"] < ev["end"] and a["end"] > ev["start"] for a in events):
                    continue  # already counted as an apnea
                ev["kind"] = _confirm_hypopnea(ev, spo2_t, spo2, desat_pct)
            events.append(ev)
    events.sort(key=lambda d: d["start"])
    return events


def _confirm_hypopnea(ev, spo2_t, spo2, desat_pct):
    if spo2_t is None or spo2 is None or len(spo2) < 2:
        return "hypopnea?"
    spo2_t, spo2 = np.asarray(spo2_t, float), np.asarray(spo2, float)
    pre = spo2[(spo2_t > ev["start"] - 120) & (spo2_t < ev["start"])]
    post = spo2[(spo2_t >= ev["start"]) & (spo2_t < ev["end"] + 30)]  # desaturation lags the event
    if len(pre) == 0 or len(post) == 0:
        return "hypopnea?"
    return "hypopnea" if np.nanmax(pre) - np.nanmin(post) >= desat_pct else "hypopnea?"


def detect_desaturations(t, spo2, drop_pct=3.0, min_dur_s=10.0, baseline_s=120.0):
    """Oxygen desaturation events: SpO2 >= 3 % below the 2-minute running
    maximum for >= 10 s (the 3 % criterion of Berry et al. 2012).
    The SEN0344 reports a new SpO2 only every ~4 s, so timing is coarse."""
    t, spo2 = np.asarray(t, float), np.asarray(spo2, float)
    out, in_ev, s0 = [], False, 0.0
    for k in range(len(t)):
        base = np.nanmax(spo2[(t > t[k] - baseline_s) & (t <= t[k])])
        low = spo2[k] <= base - drop_pct
        if low and not in_ev:
            in_ev, s0 = True, t[k]
        elif not low and in_ev:
            in_ev = False
            if t[k] - s0 >= min_dur_s:
                out.append(dict(start=s0, end=t[k], kind="desaturation"))
    return out


# ============================================================================
# 8. Fluid indices
# ============================================================================


RHO_ECF_OHM_CM = 47.0   # extracellular fluid resistivity, Gavrilovic et al. 2015 (Eq. 1)


def nfv_ml(r_ohm, neck_len_cm, neck_circ_cm, rho_ohm_cm: float = RHO_ECF_OHM_CM):
    """Neck fluid volume (mainly extracellular) in mL, Gavrilovic et al. 2015, Eq. 1:

        NFV = ( rho^2 L^5 C^2 / (4 pi R^2) )^(1/3)

    R   : neck resistance at 50 kHz (mainly extracellular fluid at this frequency)
    L   : neck length = distance between the two VOLTAGE electrodes (cm)
    C   : neck circumference above the cricothyroid cartilage (cm)
    rho : extracellular-fluid resistivity, 47 Ohm cm (value used in the paper)
    Units: (Ohm^2 cm^2 * cm^5 * cm^2 / Ohm^2)^(1/3) = cm^3 = mL.
    The paper uses this instead of the long-cylinder model (V = rho L^2 / R)
    because the neck is not much longer than it is wide.
    Returns NaN when L or C is not set (<= 0).
    """
    r = np.asarray(r_ohm, float)
    if not neck_len_cm or not neck_circ_cm or neck_len_cm <= 0 or neck_circ_cm <= 0:
        return np.full(r.shape, np.nan) if r.shape else float("nan")
    return np.cbrt((rho_ohm_cm ** 2) * neck_len_cm ** 5 * neck_circ_cm ** 2 / (4.0 * math.pi * r ** 2))


def nfv_change_pct(r_now, r_baseline):
    """Percent change in NFV from the first-minute baseline, using Eq. 1.

    With the same electrodes (L) and the same circumference (C), Eq. 1 gives
    NFV proportional to R^(-2/3), so
        change (%) = ( (R_baseline / R_now)^(2/3) - 1 ) x 100
    L, C and rho cancel, so this works even before neck size is entered.
    Positive = more fluid in the neck (lower resistance).
    """
    return (np.power(np.asarray(r_baseline, float) / np.asarray(r_now, float), 2.0 / 3.0) - 1.0) * 100.0


def ecw_fraction_index(r_low, r_high):
    """Extracellular share of fluid from a low- and a high-frequency resistance.

    At low frequency, cell membranes block current, so it flows only through
    extracellular water (ECW): R_low ~ R_E. At high frequency current also
    passes through cells, so R_high ~ R_E in parallel with R_I (intracellular,
    ICW). With volume proportional to 1/R for each compartment,
        ECW / (ECW + ICW) = (1/R_E) / (1/R_E + 1/R_I) = R_high / R_low.
    (Cole & Cole 1941 model; Kyle et al. 2004.) Rising values = fluid shifting
    toward the extracellular space, which is what rostral fluid shift into the
    neck would look like (White & Bradley 2013).
    Limitation: 5 kHz is not truly "zero frequency" and 200 kHz is not
    "infinite", and the compartments have different resistivities, so this is
    an index for tracking change, not an absolute volume ratio.
    """
    return np.asarray(r_high, float) / np.asarray(r_low, float)


# ============================================================================
# 9. Raw PPG (only with a bare MAX30102, USE_MAX30102_RAW in firmware)
# ============================================================================


SPO2_A_DEFAULT = 110.0   # textbook intercept of SpO2 = A - B R (uncalibrated)
SPO2_B = 25.0            # textbook slope; kept fixed by the one-point offset calibration

# Every SpO2 curve in the GUI is   SpO2 = A - B R + C R^2   (C = 0 for a line).
# Maxim's MAX30102 reference firmware (RD117 algorithm.h, also shipped in the
# SparkFun MAX3010x library as spo2_algorithm.h) states its lookup table "is
# approximated as -45.060*ratioAverage*ratioAverage + 30.354*ratioAverage + 94.845",
# i.e. A = 94.845, B = -30.354, C = -45.060.
MAXIM_RD117 = (94.845, -30.354, -45.060)


def spo2_curve(r, a: float, b: float, c: float = 0.0):
    """SpO2 = a - b R + c R^2, unclipped.

    A quadratic turns back on itself past its vertex R_v = b / (2 c) (where
    dSpO2/dR = 0). For the Maxim curve R_v = 0.337: below it SpO2 would FALL as
    R falls, which is not physiological, so R is held at R_v there (the curve
    is flat at its peak, 99.96 %). Lines (c = 0) are unchanged."""
    r = np.asarray(r, float)
    if c:
        rv = b / (2.0 * c)
        if rv > 0:
            r = np.maximum(r, rv) if c < 0 else np.minimum(r, rv)
    out = a - b * r + c * r * r
    return float(out) if out.ndim == 0 else out


def spo2_offset_calibration(ratios, finger_spo2):
    """One-point (offset) SpO2 calibration for SpO2 = A - B R with B = 25 fixed.

        A = median( SpO2_finger + B R )    over every paired reading

    Kept for older notes; the GUI now uses spo2_offset_fit (any base curve)."""
    r = np.asarray(ratios, float)
    s = np.asarray(finger_spo2, float)
    ok = np.isfinite(r) & np.isfinite(s)
    return float(np.median(s[ok] + SPO2_B * r[ok])) if ok.any() else float("nan")


# ---- "Run calibration" (Home): quality-checked windows, offset-only fit ----
CAL_WIN_S = 10.0          # same 10 s window the live SpO2 uses
CAL_STEP_S = 2.0
CAL_MIN_PI_PCT = 0.02     # perfusion index floor: std of IR pulse / IR mean, in %. The
                          # no-pulse noise floor in the 2026-12-01 neck recordings was
                          # ~0.005-0.01 %, so 0.02 % is about 2-4x noise
CAL_MAX_PI_PCT = 5.0      # larger "pulses" are movement or contact changes, not blood
CAL_MIN_CORR = 0.8        # red and IR pulses must move together (same heartbeat)
CAL_MIN_Q = 3.0           # heartbeat peak must stand out of the spectrum (dominant_rate_bpm)
CAL_MIN_DC = 5000         # IR counts: below this the sensor is not on skin
CAL_MAX_DC = 250000       # 18-bit ADC full scale is 262143: near it = saturated
CAL_MOTION_MG = 100       # movement RMS (gravity removed) allowed during a window
CAL_MIN_GOOD = 10         # good windows needed out of ~26 in 60 s


def ppg_window_quality(red, ir, fs: float):
    """R and the signal-quality numbers for one window of raw red/IR light."""
    red, ir = fill_nans(red), fill_nans(ir)
    nan = float("nan")
    out = dict(r=nan, pi=nan, corr=nan, q=0.0, hr=nan, dc=nan)
    if len(ir) < fs * 8:
        return out
    ira, rea = butter_filter(ir, fs, 0.7, 3.5), butter_filter(red, fs, 0.7, 3.5)
    dc_ir, dc_red = float(np.mean(ir)), float(np.mean(red))
    out["dc"] = dc_ir
    if dc_ir <= 0 or dc_red <= 0 or np.std(ira) == 0 or np.std(rea) == 0:
        return out
    hr, q = dominant_rate_bpm(ira, fs, band=(0.7, 3.5))
    out.update(r=float((np.std(rea) / dc_red) / (np.std(ira) / dc_ir)),
               pi=float(100 * np.std(ira) / dc_ir),
               corr=float(np.corrcoef(rea, ira)[0, 1]), q=float(q), hr=float(hr))
    return out


def ppg_window_reject_reason(w: dict, motion_mg: float = float("nan")):
    """'' if the window is usable for calibration, else a short reason."""
    if np.isfinite(motion_mg) and motion_mg > CAL_MOTION_MG:
        return "motion"
    if not np.isfinite(w["dc"]) or w["dc"] < CAL_MIN_DC:
        return "no skin contact"
    if w["dc"] > CAL_MAX_DC:
        return "saturated"
    if not np.isfinite(w["pi"]) or w["pi"] < CAL_MIN_PI_PCT:
        return "low perfusion"
    if w["pi"] > CAL_MAX_PI_PCT:
        return "motion"
    if not (w["q"] >= CAL_MIN_Q and 40 <= w["hr"] <= 180):
        return "no clear heartbeat"
    if not w["corr"] >= CAL_MIN_CORR:
        return "red/IR disagree"
    return ""


def spo2_offset_fit(ratios, ref_spo2: float, a: float, b: float, c: float = 0.0):
    """Offset-only fit: keep the base curve's shape (b, c) and move it up or
    down so the MEAN SpO2 over the good windows equals the reference:

        A_new = A + ( ref - mean_i SpO2_base(R_i) )

    Windows whose R is more than 3 scaled MADs (median absolute deviation,
    a spread measure that ignores outliers) from the median are dropped first.
    Returns (A_new, kept_ratios, offset)."""
    r = np.asarray(ratios, float)
    r = r[np.isfinite(r)]
    if not len(r):
        return float("nan"), r, float("nan")
    med = np.median(r)
    mad = 1.4826 * np.median(np.abs(r - med))
    if mad > 0:
        r = r[np.abs(r - med) <= 3 * mad]
    d = float(ref_spo2 - np.mean(spo2_curve(r, a, b, c)))
    return a + d, r, d


def ppg_hr_spo2(red, ir, fs: float, spo2_a: float = SPO2_A_DEFAULT, spo2_b: float = SPO2_B,
                return_ratio: bool = False, spo2_c: float = 0.0):
    """Heart rate and SpO2 from raw red/IR light.

    Heart rate: band-pass 0.7 - 3.5 Hz (42 - 210 beats/min, close to the
    proposal's 0.7 - 5 Hz), then the dominant rhythm by Welch's method.
    SpO2: "ratio of ratios" R = (AC_red / DC_red) / (AC_ir / DC_ir), where AC is
    the pulsing part and DC the steady part of each light (Webster 1997). The
    conversion is spo2_curve (default: straight line 110 - 25 R, a commonly
    used empirical approximation); it is NOT calibrated for this sensor or for the neck (the
    proposal notes 11.7 % error for uncalibrated neck sensors), so treat SpO2
    from raw PPG as a trend only.
    """
    red, ir = fill_nans(red), fill_nans(ir)
    if len(ir) < fs * 8:
        return (float("nan"),) * (3 if return_ratio else 2)
    ir_ac = butter_filter(ir, fs, 0.7, 3.5)
    red_ac = butter_filter(red, fs, 0.7, 3.5)
    hr, q = dominant_rate_bpm(ir_ac, fs, band=(0.7, 3.5))
    r = (np.std(red_ac) / np.mean(red)) / (np.std(ir_ac) / np.mean(ir) + 1e-12)
    spo2 = float(np.clip(spo2_curve(r, spo2_a, spo2_b, spo2_c), 0, 100))
    hr = hr if q > 2 else float("nan")
    return (hr, spo2, float(r)) if return_ratio else (hr, spo2)
