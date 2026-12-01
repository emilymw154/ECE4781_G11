"""
equations.py - the maths behind every calculated plot, in one place.

EQ holds one entry per calculation, written the way the code computes it
(file and function named in "src"). The same entries feed:
  * EqPanel  - the small scrollable column of formulas beside each plot
  * MathTab  - the "Math" tab: every calculation with its variables,
               constants and a one-line reason

Formulas are written in LaTeX and drawn with matplotlib's built-in "mathtext"
renderer (no LaTeX installation needed). If matplotlib is missing, the raw
LaTeX text is shown instead so the GUI still runs.

If you change a calculation in processing.py / datastore.py, update its entry
here so the GUI keeps showing what is really used.
"""
from __future__ import annotations

import io

from PyQt5 import QtCore, QtGui, QtWidgets

try:
    from matplotlib import mathtext as _mt
    from matplotlib.font_manager import FontProperties as _FP
    _HAVE_MPL = True
except Exception:          # matplotlib not installed: fall back to plain text
    _HAVE_MPL = False

# ---------------------------------------------------------------------------
# Registry. Each entry:
#   title  short name
#   eqs    list of LaTeX strings (mathtext subset: no \operatorname, \tfrac)
#   vars   list of (LaTeX symbol, meaning, value/units)
#   why    one or two short sentences
#   src    where the code lives
#   used   which plots use it
# ---------------------------------------------------------------------------
EQ: dict[str, dict] = {
    "adc_to_ohm": dict(
        title="BioZ: ADC counts to Ohm",
        eqs=[r"Z_{raw}=\frac{N\,V_{ref}}{2^{19}\,G\,\frac{2}{\pi}\,I_{pk}}"],
        vars=[(r"N", "ADC count from the MAX30009 (I or Q channel)", "20-bit signed"),
              (r"V_{ref}", "ADC reference voltage", "1.0 V"),
              (r"2^{19}", "positive full scale of the 20-bit ADC", "524 288"),
              (r"G", "BioZ amplifier gain", "V/V, sent by the device"),
              (r"I_{pk}", "peak drive current", "A, sent by the device"),
              (r"2/\pi", "square-wave demodulation of a sine averages to 2/pi of its peak", "0.637")],
        why="Turns the chip's raw digital reading into Ohms (MAX30009 datasheet p. 38).",
        src="processing.py: counts_to_ohm", used="Computed R, X, sweep; Compensated; Home trend"),
    "calibration": dict(
        title="BioZ: calibration to R and X",
        eqs=[r"I'=\frac{I-I_{off}}{I_{coef}},\quad Q'=\frac{Q-Q_{off}}{Q_{coef}}",
             r"R=I'\cos\phi_I-Q'\sin\phi_Q",
             r"X=I'\sin\phi_I+Q'\cos\phi_Q"],
        vars=[(r"I,\ Q", "in-phase and 90-degree (quadrature) parts, in Ohm", "from Z_raw"),
              (r"I_{off},\ Q_{off}", "offset measured with the on-chip reference", "Ohm"),
              (r"I_{coef},\ Q_{coef}", "gain correction from the reference resistor", "unitless"),
              (r"\phi_I,\ \phi_Q", "phase error of each channel", "degrees"),
              (r"R", "resistance: resists current (fluid, tissue)", "Ohm"),
              (r"X", "reactance: from capacitance (cell membranes)", "Ohm")],
        why="Removes the analog front end's gain, offset and phase errors, per frequency "
            "(datasheet pp. 46-47). Without calibration R = I and X = Q.",
        src="processing.py: apply_calibration", used="Computed R, X, sweep, Nyquist"),
    "zmag": dict(
        title="Impedance magnitude and phase",
        eqs=[r"|Z|=\sqrt{R^2+X^2}", r"\theta=\mathrm{atan2}(X,\,R)"],
        vars=[(r"|Z|", "size of the impedance", "Ohm"),
              (r"\theta", "phase angle; more negative = more capacitive (more cells)", "degrees")],
        why="Standard polar form of R and X; |Z| at 50 kHz is the Home tile.",
        src="processing.py: apply_calibration", used="Sweep table, Nyquist, Home |Z|"),
    "resample": dict(
        title="Even time grid",
        eqs=[r"f_s=\frac{1}{\mathrm{median}(\Delta t)},\quad t_k=t_0+\frac{k}{f_s}",
             r"x(t_k)=\mathrm{lin.\ interp.};\ \ \Delta t>1\,s\ \Rightarrow\ \mathrm{NaN}"],
        vars=[(r"f_s", "sample rate of the grid", "Hz"),
              (r"\Delta t", "time between received samples", "s")],
        why="Digital filters need evenly spaced samples; Bluetooth batches are slightly uneven. "
            "Real gaps are left empty, not invented.",
        src="processing.py: uniform_resample", used="Breathing rate, Compensated 1 and 5"),
    "resp_bp": dict(
        title="Breathing band-pass",
        eqs=[r"r(t)=\mathrm{BP}_{0.1-0.7\,Hz}\{R(t)\}",
             r"\mathrm{Butterworth},\ n=2,\ \mathrm{forward+backward}"],
        vars=[(r"R(t)", "resistance at the primary frequency (50 kHz)", "Ohm"),
              (r"0.1-0.7\,Hz", "pass band = 6 to 42 breaths/min", "Hz"),
              (r"n", "filter order", "2")],
        why="Keeps breathing; removes the slow baseline and fluid drift (below 0.1 Hz) and the "
            "heartbeat (about 1 Hz and up). Forward+backward filtering adds no time delay.",
        src="processing.py: respiration_signal, butter_filter", used="Breathing rate, Compensated 1 and 5"),
    "welch_rate": dict(
        title="Breathing rate (Welch spectrum)",
        eqs=[r"P(f)=\frac{1}{K}\sum_{k=1}^{K}|\mathrm{FFT}\{w\,x_k\}|^2",
             r"f^*=\arg\max_{0.1\leq f\leq 0.7}P(f),\quad \mathrm{rate}=60\,f^*",
             r"Q=\frac{P(f^*)}{\overline{P}_{band}}\geq 3"],
        vars=[(r"x_k", "k-th 20 s segment of the last 30 s (50 % overlap)", ""),
              (r"w", "Hann window (tapers segment edges)", ""),
              (r"K", "number of segments averaged", ""),
              (r"f^*", "strongest frequency in the band", "Hz"),
              (r"Q", "peak quality; below 3 = no clear rhythm, rate not shown", "3")],
        why="Averaging overlapping spectra (Welch 1967) gives a steady peak from a noisy signal. "
            "BioZ is used first; the accelerometer only if BioZ has no clear rhythm.",
        src="processing.py: dominant_rate_bpm; datastore.py: compute", used="Computed breathing rate, Home tile"),
    "accel_resp": dict(
        title="Breathing from the accelerometer (fallback)",
        eqs=[r"\mathbf{a}_{bp}=\mathrm{BP}_{0.1-0.7\,Hz}\{a_x,a_y,a_z\}",
             r"r(t)=\mathbf{v}_1^{T}\,\mathbf{a}_{bp}(t)"],
        vars=[(r"\mathbf{v}_1", "first principal component (direction of largest variation)", ""),
              (r"\mathbf{a}_{bp}", "band-passed x, y, z acceleration", "mg")],
        why="Each breath tilts the neck slightly. PCA makes the result independent of how the board "
            "is rotated. Only used while not moving.",
        src="processing.py: accel_respiration", used="Breathing rate when BioZ is off"),
    "posture": dict(
        title="Sleep position from gravity",
        eqs=[r"\hat{\mathbf{g}}=\frac{\bar{\mathbf{g}}}{\|\bar{\mathbf{g}}\|},\quad u=-\hat{g}_x,\quad "
             r"\mathrm{tilt}=\arccos(u)",
             r"\mathrm{tilt}<45^\circ\Rightarrow\mathrm{Upright};\ \ u<-0.7\Rightarrow\mathrm{Inverted}",
             r"f=\hat{g}_z,\ \ell=\hat{g}_y:\ |f|\geq|\ell|\Rightarrow\mathrm{Supine}(f>0)/\mathrm{Prone}",
             r"\mathrm{else}\ \mathrm{Right\ side}(\ell>0)/\mathrm{Left\ side}"],
        vars=[(r"\bar{\mathbf{g}}", "mean acceleration over the last 2 s (= gravity when still)", "mg"),
              (r"-x", "axis toward the head (board mounting)", ""),
              (r"+z", "axis out of the front of the neck", ""),
              (r"+y", "axis toward the wearer's left", ""),
              (r"\mathrm{tilt}", "angle of the body from vertical", "degrees")],
        why="At rest the accelerometer reads +1 g on whichever axis points up, so the axis closest "
            "to vertical gives the position. Supine matters: apnea is often worse on the back.",
        src="processing.py: posture_from_gravity", used="Computed sleep position, Home tile"),
    "motion": dict(
        title="Motion RMS (firmware and GUI)",
        eqs=[r"\alpha=1-e^{-\Delta t/\tau}",
             r"\mathbf{g}_k=\mathbf{g}_{k-1}+\alpha_g(\mathbf{a}_k-\mathbf{g}_{k-1})",
             r"m_k=m_{k-1}+\alpha_r\left(\|\mathbf{a}_k-\mathbf{g}_k\|^2-m_{k-1}\right)",
             r"\mathrm{RMS}=\sqrt{m_k},\quad \mathrm{moving}\Leftrightarrow\mathrm{RMS}>T"],
        vars=[(r"\tau_g", "gravity-tracking time constant", "2 s"),
              (r"\tau_r", "RMS averaging time constant", "1 s"),
              (r"\mathbf{a}_k", "acceleration sample", "mg"),
              (r"T", "motion threshold set on the Home tab", "mg (default 25)")],
        why="Subtracting slow gravity leaves movement; its smoothed power is the RMS. "
            "Computed on the device (motion.h); the GUI uses the same maths.",
        src="firmware motion.h; processing.py: motion_rms", used="Raw motion, Home motion, motion gating"),
    "trend": dict(
        title="Impedance trend (10 s medians, movement excluded)",
        eqs=[r"\tilde{R}=\mathrm{median}\{R_i:\ \mathrm{still}_i\}\ \ \mathrm{every}\ 10\,s"],
        vars=[(r"R_i", "resistance samples in the last 10 s", "Ohm"),
              (r"\mathrm{still}_i", "device motion flag off (if under 6 still samples, all are used)", "")],
        why="A median ignores spikes, and leaving out movement removes electrode-shift artifacts, "
            "so slow fluid changes are visible.",
        src="datastore.py: compute", used="Home trend, Compensated 2"),
    "nfv": dict(
        title="Neck fluid volume, extracellular (Gavrilovic et al. 2015)",
        eqs=[r"\mathrm{NFV}=\left(\frac{\rho^2 L^5 C^2}{4\pi R^2}\right)^{1/3}",
             r"\Delta\mathrm{NFV}\,\%=\left[\left(\frac{R_{base}}{R_{now}}\right)^{2/3}-1\right]\times 100"],
        vars=[(r"R", "neck resistance at 50 kHz (10 s still median); mostly extracellular fluid", "Ohm"),
              (r"\rho", "extracellular-fluid resistivity used by the paper", "47 Ohm cm"),
              (r"L", "neck length: distance between the two voltage electrodes (Home tab)", "cm"),
              (r"C", "neck circumference above the cricothyroid cartilage (Home tab)", "cm"),
              (r"\mathrm{NFV}", "neck fluid volume; cm^3 = mL", "mL"),
              (r"R_{base}", "median of the first six 10 s trend points (first minute)", "Ohm")],
        why="Eq. 1 of Gavrilovic, Popovic & Yadollahi (EMBC 2015): a model using both neck length and "
            "circumference, because the neck is too short for the long-cylinder model. At 50 kHz the "
            "current mainly measures extracellular water. With L and C fixed, NFV is proportional to "
            "R^(-2/3), so the % change needs no neck size.",
        src="processing.py: nfv_ml, nfv_change_pct", used="Home NFV tile, Compensated 4, CSV nfv_ml"),
    "ecw": dict(
        title="ECW index (extracellular water share)",
        eqs=[r"\mathrm{ECW}=\frac{R_{high}}{R_{low}}=\frac{R_{200\,kHz}}{R_{5\,kHz}}"],
        vars=[(r"R_{low}", "5 kHz: current flows only outside cells, about R_E", "Ohm"),
              (r"R_{high}", "200 kHz: current also crosses cells, about R_E parallel R_I", "Ohm")],
        why="Cole model: ECW/(ECW+ICW) = R_high/R_low. Rising = fluid shifting outside cells. "
            "An index for change, not an absolute ratio.",
        src="processing.py: ecw_fraction_index", used="Computed ECW, Compensated 4, Home tile"),
    "ppg_hr": dict(
        title="Heart rate from raw PPG",
        eqs=[r"\mathrm{IR}_{AC}=\mathrm{BP}_{0.7-3.5\,Hz}\{\mathrm{IR}\}",
             r"\mathrm{HR}=60\,f^*,\quad f^*=\arg\max P_{Welch}(f),\ \ Q>2"],
        vars=[(r"\mathrm{IR}", "infrared light counts, last 10 s at 100 Hz", "ADC counts"),
              (r"0.7-3.5\,Hz", "42 to 210 beats/min", "Hz"),
              (r"Q", "peak quality; HR hidden if 2 or below", "2")],
        why="The pulse is the strongest rhythm in the infrared light after removing drift and noise.",
        src="processing.py: ppg_hr_spo2", used="Raw PPG estimates, Compensated 3, Calibration"),
    "spo2": dict(
        title="SpO2 from raw PPG (ratio of ratios), calibrated or not",
        eqs=[r"R=\frac{\sigma(\mathrm{red}_{AC})/\mu(\mathrm{red})}{\sigma(\mathrm{IR}_{AC})/\mu(\mathrm{IR})}",
             r"\mathrm{SpO_2}=\mathrm{clip}(A-B\,R,\ 0,\ 100)",
             r"\mathrm{new\ calibration:}\ B=25,\ A=\mathrm{median}_i\left(\mathrm{SpO_2^{finger}}_i+25R_i\right)"],
        vars=[(r"\sigma(\cdot_{AC})", "size of the pulsing part (std after 0.7-3.5 Hz band-pass)", "counts"),
              (r"\mu(\cdot)", "steady part (mean light level)", "counts"),
              (r"A,\ B", "line chosen in the Home SpO2 dropdown; uncalibrated = 110, 25", ""),
              (r"n", "paired finger-oximeter readings used (1 is enough)", ""),
              (r"\mathrm{RMSE}", "fit error vs finger oximeter, shown under the dropdown", "%")],
        why="Oxygenated blood absorbs red and infrared differently, so the pulse ratio tracks SpO2 "
            "(Webster 1997). A calibration keeps the slope 25 and fits A to finger readings, removing this "
            "placement's constant bias; the slope stays uncalibrated. It reads 100 whenever R < (A-100)/25, so "
            "recalibrate after moving the sensor. The Calibration tab always shows raw.",
        src="processing.py: ppg_hr_spo2, spo2_offset_calibration; spo2_cal.py; tab_calibration.py",
        used="Home tile, Raw PPG estimates, Compensated 3/5, events"),
    "nlms": dict(
        title="Motion-artifact cancellation (NLMS)",
        eqs=[r"\hat{y}_k=\mathbf{w}^{T}\mathbf{u}_k,\quad e_k=y_k-\hat{y}_k",
             r"\mathbf{w}\leftarrow\mathbf{w}+\mu\,\frac{e_k\,\mathbf{u}_k}{\mathbf{u}_k^{T}\mathbf{u}_k+\epsilon}"],
        vars=[(r"y_k", "breathing signal r(t) before cancellation", "Ohm"),
              (r"\mathbf{u}_k", "last 8 samples of each accel axis (z-scored, 0.05-5 Hz)", "24 values"),
              (r"\mathbf{w}", "learned weights: how much motion leaks into the impedance", ""),
              (r"\mu", "adaptation speed", "0.05"),
              (r"\epsilon", "avoids divide-by-zero", "1e-6"),
              (r"e_k", "plotted result: impedance not explained by motion", "Ohm")],
        why="Movement shows up in both the accelerometer and the impedance; the filter learns and "
            "subtracts that shared part (Widrow & Hoff 1960). May also remove a little true breathing.",
        src="processing.py: nlms_cancel", used="Compensated 1"),
    "envelope": dict(
        title="Breath amplitude envelope",
        eqs=[r"A(t)=\sqrt{2\cdot\frac{1}{N}\sum_{i\in\mathrm{win}}r_i^2},\quad N=6\,s\cdot f_s"],
        vars=[(r"r_i", "band-passed breathing signal", "Ohm"),
              (r"\sqrt{2}\,\mathrm{RMS}", "equals the peak of a sine wave", "")],
        why="Tracks how deep each breath is, ignoring the in/out shape.",
        src="processing.py: breathing_envelope", used="Compensated 5"),
    "events": dict(
        title="Apnea / hypopnea candidates",
        eqs=[r"\rho(t)=\frac{A(t)}{\mathrm{median}_{120\,s}(A)}",
             r"\mathrm{Apnea}:\ \rho<0.1\ \mathrm{for}\geq 10\,s",
             r"\mathrm{Hypopnea}:\ \rho<0.7\ \mathrm{for}\geq 10\,s\ \wedge\ \Delta\mathrm{SpO_2}\geq 3\%",
             r"\Delta\mathrm{SpO_2}=\max(\mathrm{SpO_2^{pre\,120\,s}})-\min(\mathrm{SpO_2^{event+30\,s}})"],
        vars=[(r"\rho", "breath amplitude relative to the last 2 min", ""),
              (r"0.1,\ 0.7", "90 % and 30 % amplitude drop (AASM)", ""),
              (r"\mathrm{hypopnea?}", "amplitude rule met but no SpO2 to confirm", "")],
        why="Rules adapted from the AASM manual (Berry et al. 2012) for airflow; neck impedance is "
            "an unvalidated proxy, so this is screening only.",
        src="processing.py: detect_breathing_events", used="Compensated 5, Home events tile"),
    "desat": dict(
        title="Oxygen desaturation",
        eqs=[r"\mathrm{SpO_2}(t)\leq\max_{120\,s}\mathrm{SpO_2}-3\ \ \mathrm{for}\geq 10\,s"],
        vars=[(r"\max_{120\,s}", "highest SpO2 in the previous 2 minutes (baseline)", "%"),
              (r"3", "AASM 3 % criterion", "%")],
        why="A 3 % drop from recent baseline marks a desaturation. A running maximum is a strict "
            "baseline, so it flags drops readily.",
        src="processing.py: detect_desaturations", used="Compensated 5"),
    "motion_gate": dict(
        title="Motion gating (grey points / yellow bands)",
        eqs=[r"\mathrm{moving}(t)=\exists\,t':\ |t-t'|\leq 3\,s\ \wedge\ \mathrm{RMS}(t')>T"],
        vars=[(r"T", "motion threshold from the Home tab", "mg")],
        why="Readings taken while moving are unreliable, so they are greyed out or shaded.",
        src="tab_compensated.py: _moving_at", used="Compensated 1, 3"),
}

# Plot -> equations shown beside it (keys into EQ, in display order).
PLOT_EQS = {
    "computed_r": ["adc_to_ohm", "calibration"],
    "computed_x": ["calibration"],
    "computed_br": ["resp_bp", "welch_rate", "accel_resp"],
    "computed_posture": ["posture"],
    "computed_sweep": ["adc_to_ohm", "calibration"],
    "computed_nyquist": ["zmag"],
    "computed_ecw": ["ecw"],
    "home_trend": ["trend"],
    "home_motion": ["motion"],
    "raw_vitals": ["ppg_hr", "spo2"],
    "raw_motion": ["motion"],
    "comp_resp": ["resample", "resp_bp", "nlms", "motion_gate"],
    "comp_posture": ["trend", "posture"],
    "comp_hr": ["ppg_hr", "motion_gate"],
    "comp_spo2": ["spo2"],
    "comp_nfv": ["nfv"],
    "comp_ecw": ["ecw"],
    "comp_events": ["envelope", "events"],
    "comp_desat": ["desat"],
    "cal_ppg": ["ppg_hr", "spo2"],
}

# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------
_cache: dict[tuple, QtGui.QPixmap] = {}


def render(latex: str, pt: float = 10.0, color: str = "#222222") -> QtGui.QPixmap | None:
    """LaTeX (mathtext subset) -> crisp QPixmap, cached. None if unavailable."""
    if not _HAVE_MPL:
        return None
    app = QtWidgets.QApplication.instance()
    dpr = app.devicePixelRatio() if app else 1.0
    key = (latex, pt, color, dpr)
    if key in _cache:
        return _cache[key]
    buf = io.BytesIO()
    try:
        # \dfrac keeps fractions full size (mathtext shrinks plain \frac a lot)
        tex = latex.replace(r"\frac", r"\dfrac")
        _mt.math_to_image(f"${tex}$", buf, prop=_FP(size=pt), dpi=int(100 * dpr), format="png", color=color)
    except Exception:
        return None
    pm = QtGui.QPixmap()
    pm.loadFromData(buf.getvalue(), "PNG")
    pm.setDevicePixelRatio(dpr)
    _cache[key] = pm
    return pm


def math_label(latex: str, pt: float = 10.0) -> QtWidgets.QLabel:
    lab = QtWidgets.QLabel()
    pm = render(latex, pt)
    if pm is not None:
        lab.setPixmap(pm)
    else:
        lab.setText(latex)
        lab.setStyleSheet("font-family: monospace;")
    lab.setToolTip(latex)
    return lab


def _small(text, color="#555", italic=False, bold=False, pt=8):
    lab = QtWidgets.QLabel(text)
    lab.setWordWrap(True)
    style = f"color:{color}; font-size:{pt}pt;"
    if italic:
        style += "font-style:italic;"
    if bold:
        style += "font-weight:bold;"
    lab.setStyleSheet(style)
    return lab


# ---------------------------------------------------------------------------
# Panel beside a plot
# ---------------------------------------------------------------------------
_panels: list["EqPanel"] = []
_visible = True


class EqPanel(QtWidgets.QScrollArea):
    """Narrow, scrollable column with the formulas used by one plot."""

    def __init__(self, keys):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setStyleSheet("EqPanel { background: #fbfbf8; }")
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAsNeeded)
        body = QtWidgets.QWidget()
        body.setStyleSheet("background: #fbfbf8;")
        v = QtWidgets.QVBoxLayout(body)
        v.setContentsMargins(6, 4, 6, 4)
        v.setSpacing(2)
        for k in keys:
            e = EQ[k]
            v.addWidget(_small(e["title"], color="#333", bold=True))
            for s in e["eqs"]:
                v.addWidget(math_label(s, pt=9.5))
            v.addSpacing(4)
        v.addWidget(_small("Details: Math tab", italic=True, color="#888", pt=7))
        v.addStretch(1)
        self.setWidget(body)
        self.setMinimumWidth(90)
        self.setMinimumHeight(40)       # never makes its plot's row taller
        self.setToolTip("Formulas used for this plot. Full variable list on the Math tab.")
        self.setVisible(_visible)
        _panels.append(self)


def beside(plot, key):
    """Return a splitter holding `plot` with its equation panel on the right.
    Drag the divider to resize; the 'Show equations' switch hides all panels."""
    sp = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
    sp.setChildrenCollapsible(True)
    sp.addWidget(plot)
    sp.addWidget(EqPanel(PLOT_EQS[key]))
    sp.setStretchFactor(0, 4)
    sp.setStretchFactor(1, 1)
    sp.setSizes([800, 230])
    return sp


def set_panels_visible(on: bool):
    global _visible
    _visible = bool(on)
    for p in _panels:
        p.setVisible(_visible)


# ---------------------------------------------------------------------------
# Math tab
# ---------------------------------------------------------------------------
class MathTab(QtWidgets.QWidget):
    """Every calculation: formulas, variables/constants, and why. Scrollable."""

    def __init__(self, app=None):
        super().__init__()
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        intro = _small("Every calculation the GUI plots, as the code computes it. Symbol, meaning, value. "
                       "Formulas beside each plot come from this list.", color="#444", pt=9)
        outer.addWidget(intro)
        sa = QtWidgets.QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QtWidgets.QFrame.NoFrame)
        body = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(body)
        v.setSpacing(6)
        for n, (key, e) in enumerate(EQ.items(), 1):
            box = QtWidgets.QFrame()
            box.setFrameShape(QtWidgets.QFrame.StyledPanel)
            box.setStyleSheet("QFrame { background: #fcfcfa; }")
            b = QtWidgets.QVBoxLayout(box)
            b.setContentsMargins(10, 6, 10, 6)
            b.setSpacing(3)
            head = QtWidgets.QLabel(f"<b>{n}. {e['title']}</b>  "
                                    f"<span style='color:#888;font-size:8pt'>{e['src']}  ·  used in: {e['used']}</span>")
            head.setWordWrap(True)
            b.addWidget(head)
            for s in e["eqs"]:
                b.addWidget(math_label(s, pt=12))
            g = QtWidgets.QGridLayout()
            g.setHorizontalSpacing(12)
            g.setVerticalSpacing(1)
            for r, (sym, meaning, val) in enumerate(e["vars"]):
                g.addWidget(math_label(sym, pt=9), r, 0, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
                g.addWidget(_small(meaning, color="#333", pt=9), r, 1)
                g.addWidget(_small(val, color="#666", pt=9), r, 2)
            g.setColumnMinimumWidth(1, 380)
            g.setColumnStretch(3, 1)          # keep the value column next to the meaning
            b.addLayout(g)
            b.addWidget(_small("Why: " + e["why"], color="#555", italic=True, pt=9))
            v.addWidget(box)
        v.addStretch(1)
        sa.setWidget(body)
        outer.addWidget(sa, 1)
