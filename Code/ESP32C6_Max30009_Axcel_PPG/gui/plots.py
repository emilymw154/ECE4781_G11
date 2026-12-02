"""
plots.py - small helpers shared by all tabs (pyqtgraph setup, gap-aware
curves, shaded regions, time axes).
"""
from __future__ import annotations

from datetime import datetime

import numpy as np
import pyqtgraph as pg
from PyQt5 import QtCore, QtGui, QtWidgets

pg.setConfigOptions(antialias=True, background="w", foreground="#222")

# One colour per signal family, used everywhere so the same thing always
# looks the same.
C = dict(x="#d62728", y="#2ca02c", z="#1f77b4", i="#9467bd", q="#ff7f0e", r="#1f77b4", xr="#ff7f0e",
         mag="#17becf", ph="#8c564b", hr="#d62728", spo2="#1f77b4", red="#d62728", ir="#7f7f7f",
         motion="#ff7f0e", thr="#d62728", resp="#2ca02c", comp="#1f77b4", env="#9467bd", trend="#1f77b4",
         ecw="#8c564b", nfv="#2ca02c")
POSTURE_COLORS = {"Upright": "#7f7f7f", "Supine": "#d62728", "Prone": "#9467bd", "Right side": "#2ca02c",
                  "Left side": "#1f77b4", "Inverted": "#8c564b", "Unknown": "#cccccc"}
EVENT_COLORS = {"apnea": (214, 39, 40, 70), "hypopnea": (255, 127, 14, 70), "hypopnea?": (255, 187, 120, 60),
                "desaturation": (31, 119, 180, 50), "gap": (120, 120, 120, 60), "triggered": (255, 215, 0, 45)}


class ClockAxis(pg.AxisItem):
    """Bottom axis that shows wall-clock time for Unix-second x values."""

    def tickStrings(self, values, scale, spacing):
        fmt = "%H:%M:%S" if spacing < 3600 else "%H:%M"
        out = []
        for v in values:
            try:
                out.append(datetime.fromtimestamp(v).strftime(fmt))
            except (OverflowError, OSError, ValueError):
                out.append("")
        return out


def make_plot(title="", ylabel="", units=None, clock=True):
    p = pg.PlotWidget(axisItems={"bottom": ClockAxis(orientation="bottom")} if clock else None)
    p.setTitle(title, size="10pt")
    p.setLabel("left", ylabel, units=units)
    p.getAxis("left").setWidth(72)          # same width everywhere so stacked plots line up
    p.showGrid(x=True, y=True, alpha=0.25)
    p.addLegend(offset=(5, 5), labelTextSize="8pt")
    p.setMouseEnabled(x=True, y=True)
    if clock:
        # Only draw the points inside the visible x range, and thin them to
        # about one point per screen pixel while keeping each pixel's min and
        # max ("peak" mode, so spikes are not lost). This is what lets a paused
        # plot hold the whole in-memory history and still pan smoothly.
        p.setClipToView(True)
        p.setDownsampling(auto=True, mode="peak")
    return p


def curve(plot, color, name=None, width=1.2, symbol=None):
    kw = dict(pen=pg.mkPen(color, width=width), name=name, connect="finite")
    if symbol:
        kw.update(symbol=symbol, symbolSize=5, symbolBrush=color, symbolPen=None)
    return plot.plot([], [], **kw)


def with_gaps(t, *ys, max_gap_s=1.0):
    """Insert NaN where samples are further apart than max_gap_s, so lines break
    at Bluetooth gaps instead of being drawn straight across."""
    t = np.asarray(t, float)
    if len(t) < 2:
        return (t, *[np.asarray(y, float) for y in ys])
    br = np.where(np.diff(t) > max_gap_s)[0]
    if len(br) == 0:
        return (t, *[np.asarray(y, float) for y in ys])
    t2 = np.insert(t, br + 1, np.nan)
    out = [np.insert(np.asarray(y, float), br + 1, np.nan) for y in ys]
    return (t2, *out)


def set_curve(c, t, y, max_gap_s=1.0):
    t2, y2 = with_gaps(t, y, max_gap_s=max_gap_s)
    c.setData(t2, y2, connect="finite")


class Regions:
    """A set of shaded time spans on a plot (events, gaps, triggered)."""

    def __init__(self, plot):
        self.plot = plot
        self.items = []

    def set(self, spans):
        """spans: list of (start, end, kind)."""
        for it in self.items:
            self.plot.removeItem(it)
        self.items = []
        for s, e, kind in spans:
            col = EVENT_COLORS.get(kind, (150, 150, 150, 50))
            r = pg.LinearRegionItem(values=(s, max(e, s + 0.1)), movable=False, brush=pg.mkBrush(*col),
                                    pen=pg.mkPen(None))
            r.setZValue(-10)
            r.setToolTip(kind)
            self.plot.addItem(r)
            self.items.append(r)


def label(text, bold=False, size=None, color=None):
    lab = QtWidgets.QLabel(text)
    f = lab.font()
    f.setBold(bold)
    if size:
        f.setPointSize(size)
    lab.setFont(f)
    if color:
        lab.setStyleSheet(f"color: {color}")
    return lab


class Tile(QtWidgets.QFrame):
    """Big-number readout used on the Home tab. Compact (value and unit on one
    line) so three rows of tiles plus the trend plots fit a laptop screen."""

    def __init__(self, title, unit=""):
        super().__init__()
        self.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.setStyleSheet("Tile { background: #fafafa; border: 1px solid #ddd; border-radius: 6px; }")
        v = QtWidgets.QVBoxLayout(self)
        v.setContentsMargins(8, 3, 8, 3)
        v.setSpacing(0)
        self.t = label(title, size=9, color="#555")
        self.v = label("--", bold=True, size=17)
        self.u = label(unit, size=8, color="#777")
        self.s = label("", size=8, color="#777")
        # One line, clipped if the tile is narrow (full text in the tooltip).
        # Word-wrapping let a long note grow the tile, which grew the window's
        # minimum height past a laptop screen.
        self.s.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        self.t.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.v)
        row.addWidget(self.u, 1, QtCore.Qt.AlignBottom)
        v.addWidget(self.t)
        v.addLayout(row)
        v.addWidget(self.s)

    def set(self, value, sub=None, color=None):
        self.v.setText(value)
        self.setToolTip(f"{self.t.text()}: {value}" + (f"\n{sub}" if sub else ""))
        self.v.setStyleSheet(f"color: {color}" if color else "")
        if sub is not None:
            self.s.setText(sub)
            self.s.setToolTip(sub)


class PauseHistory:
    """Live / paused bookkeeping shared by the windowed tabs.

    Live:   draw only the selected window and keep the x axis on the newest data.
    Paused: draw everything still held in memory (DataStore.KEEP_S) once, leave
            the current view where it is, and let the user pan and zoom across
            the whole history. Un-pausing returns to the live window."""

    def __init__(self, pause_box, win_combo):
        self.pause = pause_box
        self.win = win_combo
        self._drawn_full = False
        pause_box.toggled.connect(self._reset)
        win_combo.currentIndexChanged.connect(self._reset)

    def _reset(self, *_):
        self._drawn_full = False

    def span(self, now):
        """Return (redraw, since, follow).
        redraw False: nothing to do this tick (paused and already drawn).
        since None:   draw the whole buffer.
        follow True:  caller should set the x range to (since, now)."""
        if self.pause.isChecked():
            if self._drawn_full:
                return False, None, False
            self._drawn_full = True
            return True, None, False
        return True, now - self.win.currentData(), True


def in_window(t, since):
    """Boolean mask t >= since for plain-list histories (since None = all)."""
    t = np.asarray(t, float)
    return np.ones(len(t), bool) if since is None else t >= since


def pause_box(keep_s):
    cb = QtWidgets.QCheckBox(f"Pause (pan and zoom through the last {keep_s // 60} min)")
    cb.setToolTip("While paused, everything still held in memory is plotted. Drag to pan, "
                  "scroll to zoom, right-click > View All to see it all. Un-pause to return to live.")
    return cb


def window_combo(default_s=60):
    cb = QtWidgets.QComboBox()
    for s, txt in ((10, "10 s"), (30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min"), (900, "15 min")):
        cb.addItem(txt, s)
    cb.setCurrentIndex(max(0, cb.findData(default_s)))
    return cb


def fnum(v, nd=1, none="--"):
    try:
        if v is None or not np.isfinite(v):
            return none
    except TypeError:
        return none
    return f"{v:.{nd}f}"
