"""
main_window.py - the BioZ measurement GUI window: data source (Bluetooth or
simulator), top bar, left settings sidebar, tabs, log window, and the timers
that drive computing and plotting.

  +--------------------------------------------------------------+
  | top bar: connect, status lights, readout boxes               |
  +-----------+--------------------------------------------------+
  | sidebar   | tabs: Home, Raw, Computed, Compensated,           |
  | settings  |       Calibration                                 |
  | [Save]    |                                                   |
  +-----------+--------------------------------------------------+
  | log window (+ sweep progress bar while a sweep runs)          |
  +--------------------------------------------------------------+

Recorded CSVs are opened in the separate BioZ data app (data_app.py).

  Data flow:  BleWorker / Simulator --packet--> DataStore.handle_packet
              (decode, timestamps, gaps, CSV)  --signals--> tabs
  Timers:     1 Hz  DataStore.compute()   (breathing rate, posture, trend, events)
              10 Hz refresh() of the visible tab only (keeps the GUI light)
"""
from __future__ import annotations

import os
import time

from PyQt5 import QtCore, QtWidgets

from ble_worker import BleWorker
from datastore import DataStore
from simulator import Simulator
import protocol as pr
from sidebar import Sidebar
from tab_calibration import CalibrationTab
from tab_compensated import CompensatedTab
from tab_computed import ComputedTab
from tab_home import HomeTab
from tab_raw import RawTab
from topbar import TopBar

QS_KEY = ("NeckBioZ", "GUI")          # QSettings shared with the data app (recordings folder)
SWEEP_EST_S = 7.0                     # one sweep: 4 frequencies x 1.5 s averaging + switching


class FitScroll(QtWidgets.QScrollArea):
    """Holds one tab page. The page always fills the window; scroll bars
    appear only if the window is smaller than the page's minimum size.

    At 1280 x 720 (a 1920 x 1080 laptop at 150 % scaling) and up every page
    fits and nothing scrolls. On a smaller screen the page scrolls instead of
    forcing the whole window to be bigger than the screen (which is what
    pushed the old GUI off-screen). Qt's own "widgetResizable" mode is not used
    because it sizes pages with word-wrapped text to their preferred height,
    which made pages taller than the window and scroll for no reason."""

    def __init__(self, page):
        super().__init__()
        self.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.setWidgetResizable(False)
        self.setWidget(page)
        page.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if obj is self.widget() and ev.type() == QtCore.QEvent.LayoutRequest:
            QtCore.QTimer.singleShot(0, self._fit)
        return False

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self._fit()

    def _fit(self):
        page = self.widget()
        if page is None:
            return
        need = page.minimumSizeHint().expandedTo(page.minimumSize())
        have = self.size()          # whole area; scroll bars only if the page cannot fit
        sb = self.style().pixelMetric(QtWidgets.QStyle.PM_ScrollBarExtent)
        w_ok = need.width() <= have.width()
        h_ok = need.height() <= have.height()
        w = have.width() - (0 if h_ok else sb)
        h = have.height() - (0 if w_ok else sb)
        page.resize(max(need.width(), w), max(need.height(), h))


def _fit(page):
    return FitScroll(page)


class LogPanel(QtWidgets.QWidget):
    """Feedback / console log at the bottom of the window. While a sweep runs,
    a progress bar appears beside it."""

    def __init__(self):
        super().__init__()
        h = QtWidgets.QHBoxLayout(self)
        h.setContentsMargins(0, 0, 0, 0)
        self.box = QtWidgets.QPlainTextEdit()
        self.box.setReadOnly(True)
        self.box.setMaximumBlockCount(2000)
        self.box.setFixedHeight(64)
        h.addWidget(self.box, 1)
        side = QtWidgets.QVBoxLayout()
        self.prog_lbl = QtWidgets.QLabel("")
        self.prog = QtWidgets.QProgressBar()
        self.prog.setFixedWidth(240)
        self.prog.setTextVisible(True)
        side.addWidget(self.prog_lbl)
        side.addWidget(self.prog)
        side.addStretch(1)
        self.prog_box = QtWidgets.QWidget()
        self.prog_box.setLayout(side)
        h.addWidget(self.prog_box)
        self.prog_box.hide()
        self._t = QtCore.QTimer(self)
        self._t.timeout.connect(self._tick)
        self._total = 0
        self._done = 0
        self._t0 = 0.0
        self._device_sweep = False

    def log(self, text):
        self.box.appendPlainText(time.strftime("%H:%M:%S  ") + text)

    # sweep progress -------------------------------------------------------
    def sweep_started(self, total: int):
        """GUI-requested sweeps: determinate bar over `total` sweeps."""
        self._total, self._done, self._t0 = max(1, total), 0, time.time()
        self.prog.setRange(0, 1000)
        self.prog_box.show()
        self._t.start(100)
        self._tick()

    def sweep_done(self):
        if self._total:
            self._done += 1
            self._t0 = time.time()
            if self._done >= self._total:
                self._finish(f"{self._total} sweep(s) done")
        elif self._device_sweep:
            self._finish("Sweep done")

    def device_sweeping(self, on: bool):
        """Sweeps started by the device itself (auto-sweep): busy bar."""
        if self._total:
            return
        if on and not self._device_sweep:
            self._device_sweep = True
            self.prog.setRange(0, 0)            # busy (moving) bar: length unknown
            self.prog_lbl.setText("Auto-sweep running...")
            self.prog_box.show()
        elif not on and self._device_sweep:
            self._finish("Sweep done")

    def _tick(self):
        el = time.time() - self._t0
        if el > 6 * SWEEP_EST_S:
            self._finish("No sweep result received (is BioZ connected?)")
            return
        frac = (self._done + min(el / SWEEP_EST_S, 0.95)) / self._total
        self.prog.setValue(int(1000 * frac))
        self.prog.setFormat(f"{100 * frac:.0f} %")
        self.prog_lbl.setText(f"Sweep {min(self._done + 1, self._total)} of {self._total} running...")

    def _finish(self, text):
        self._t.stop()
        self._total = self._done = 0
        self._device_sweep = False
        self.prog.setRange(0, 1000)
        self.prog.setValue(1000)
        self.prog_lbl.setText(text)
        QtCore.QTimer.singleShot(2500, lambda: (self._total == 0 and not self._device_sweep)
                                 and self.prog_box.hide())


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, record_folder: str):
        super().__init__()
        self.setWindowTitle("BioZ measurement GUI - NeckBioZ neck bioimpedance")
        self.start_maximized = self._fit_to_screen()
        self.ask_name_on_stop = True
        self.store = DataStore(record_folder)
        self.ble = BleWorker(self)
        self.sim = Simulator(self)
        self.source = None
        for src in (self.ble, self.sim):
            src.packet.connect(self._on_packet)
            src.connected.connect(self._on_connected)
            src.disconnected.connect(self._on_disconnected)
            src.state.connect(self._on_state)

        self.logpanel = LogPanel()
        self.top = TopBar(self)
        self.sidebar = Sidebar(self)
        side_col = QtWidgets.QWidget()
        sv = QtWidgets.QVBoxLayout(side_col)
        sv.setContentsMargins(0, 0, 0, 0)
        inner = QtWidgets.QScrollArea()
        inner.setWidgetResizable(True)
        inner.setFrameShape(QtWidgets.QFrame.NoFrame)
        inner.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        inner.setWidget(self.sidebar)
        sv.addWidget(inner, 1)
        self.btn_save = QtWidgets.QPushButton("Save settings")
        self.btn_save.setToolTip("Keep the current settings for the next launch: user info, SpO2 calibration "
                                 "choice, plot windows, sweep options, motion threshold switch.")
        self.btn_save.clicked.connect(self.save_settings)
        sv.addWidget(self.btn_save)
        self.sidebar_scroll = side_col            # what the top bar's Settings button hides
        side_col.setFixedWidth(330)

        self.tabs = QtWidgets.QTabWidget()
        self.home = HomeTab(self)
        self.raw = RawTab(self)
        self.computed = ComputedTab(self)
        self.comp = CompensatedTab(self)
        self.calibration = CalibrationTab(self)
        for w, name in ((self.home, "Home"), (self.raw, "Raw"), (self.computed, "Computed"),
                        (self.comp, "Compensated"), (self.calibration, "Calibration")):
            self.tabs.addTab(_fit(w), name)

        central = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(central)
        cv.setContentsMargins(4, 4, 4, 2)
        cv.setSpacing(4)
        cv.addWidget(self.top)
        mid = QtWidgets.QHBoxLayout()
        mid.setSpacing(4)
        mid.addWidget(side_col)
        mid.addWidget(self.tabs, 1)
        cv.addLayout(mid, 1)
        cv.addWidget(self.logpanel)
        self.setCentralWidget(central)
        self.statusBar().showMessage(f"Recordings folder: {record_folder}")

        self.sidebar.reload_cals()
        self.store.log_message.connect(self.log)
        self.store.info_changed.connect(lambda i: self.log(
            f"Device firmware {i.fw}, MAX30009 part ID 0x{i.part_id:02X}, frequencies "
            f"{', '.join(f'{f / 1000:.1f}' for f in i.freqs_hz)} kHz"))
        self.store.sweep_done.connect(lambda _sw: self.logpanel.sweep_done())
        self.store.status_changed.connect(
            lambda s: self.logpanel.device_sweeping(s.flag(pr.ST_SWEEP_RUNNING)))
        self.load_settings()

        self.t_compute = QtCore.QTimer(self)
        self.t_compute.timeout.connect(self.store.compute)
        self.t_compute.start(1000)
        self.t_plot = QtCore.QTimer(self)
        self.t_plot.timeout.connect(self._refresh)
        self.t_plot.start(100)

    def _fit_to_screen(self) -> bool:
        """Size the window to the screen it opens on. Returns True when the
        screen is small enough that the window should open maximized."""
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is None:
            self.resize(1500, 950)
            return False
        g = screen.availableGeometry()          # excludes the taskbar
        w = min(1500, int(g.width() * 0.95))
        h = min(950, int(g.height() * 0.92))
        self.resize(w, h)
        self.move(g.x() + (g.width() - w) // 2, g.y() + (g.height() - h) // 2)
        return g.width() < 1500 or g.height() < 950

    def log(self, text):
        self.logpanel.log(text)

    # ----------------------------------------------------------- source --
    def connect_source(self, simulator: bool):
        new = self.sim if simulator else self.ble
        if self.source is not None and self.source is not new:
            self.source.stop_link()
        if self.source is not new:
            self.store.reset_session()      # a different device = a new session
        self.source = new
        new.start_link()

    def disconnect_source(self):
        if self.source:
            self.source.stop_link()

    def link_connected(self):
        return bool(self.source and self.source.is_connected)

    def send(self, cmd: str):
        if self.link_connected():
            self.source.send(cmd)
            self.log(f"> {cmd}")

    def _on_packet(self, data, recv):
        if self.sender() is self.source:
            self.store.handle_packet(data, recv)

    def _on_connected(self, addr):
        if self.sender() is self.source:
            self.store.on_connected()

    def _on_disconnected(self):
        if self.sender() is self.source:
            self.store.on_disconnected()

    def _on_state(self, text):
        if self.sender() is self.source or self.source is None:
            self.top.set_link_text(text)
            self.statusBar().showMessage(text, 5000)

    def set_record_folder(self, d: str):
        """Change where recordings go. Remembered at once (the data app reads
        the same setting to list recordings)."""
        self.store.record_folder = d
        qs = QtCore.QSettings(*QS_KEY)
        qs.setValue("record_folder", d)
        qs.sync()
        self.log(f"Recordings folder: {d}")
        self.statusBar().showMessage(f"Recordings folder: {d}")

    # ------------------------------------------------------ save / refresh --
    def _setting_widgets(self):
        """(key, getter, setter) for everything Save keeps."""
        sb = self.sidebar

        def combo(cb):
            return (lambda: cb.currentIndex(), lambda v: cb.setCurrentIndex(int(v)))

        def dspin(s):
            return (lambda: s.value(), lambda v: s.setValue(float(v)))

        def check(bx):
            return (lambda: bx.isChecked(), lambda v: bx.setChecked(str(v).lower() in ("true", "1")))

        return {
            "subject_id": (lambda: sb.subject.text(), lambda v: sb.set_subject(str(v))),
            "neck_len_cm": dspin(sb.neck_len),
            "neck_circ_cm": dspin(sb.neck_circ),
            "spo2_calibration": (lambda: sb.spo2_cal.currentText(), lambda v: sb.reload_cals(select=str(v))),
            "motion_thr_enabled": check(sb.thr_on),
            "sweeps_per_press": combo(sb.n_sweeps),
            "home_window": combo(self.home.win),
            "raw_window": combo(self.raw.win),
            "computed_window": combo(self.computed.win),
            "comp_window": combo(self.comp.win),
            "cal_window_s": (lambda: self.calibration.win.value(), lambda v: self.calibration.win.setValue(int(v))),
        }

    def load_settings(self):
        qs = QtCore.QSettings(*QS_KEY)
        for key, (_, setter) in self._setting_widgets().items():
            if qs.contains(key):
                try:
                    setter(qs.value(key))
                except (TypeError, ValueError):
                    pass

    def save_settings(self):
        qs = QtCore.QSettings(*QS_KEY)
        for key, (getter, _) in self._setting_widgets().items():
            qs.setValue(key, getter())
        qs.setValue("record_folder", self.store.record_folder)
        qs.sync()
        self.store._row(time.time(), None, "log", note="GUI settings saved")
        self.statusBar().showMessage(f"Settings saved ({qs.fileName()})", 6000)
        self.log("Settings saved")

    def refresh_all(self):
        """Apply current settings and redraw every tab now."""
        self.store.recompute_derived()
        self.store.compute()
        for k in range(self.tabs.count()):
            page = self.tabs.widget(k).widget()
            hist = getattr(page, "hist", None)
            if hist is not None:
                hist._reset()                    # paused plots re-draw the whole buffer
            if hasattr(page, "_paused_done"):
                page._paused_done.clear()
            if hasattr(page, "_last"):
                page._last = 0.0                 # Compensated: recompute now
            if hasattr(page, "refresh"):
                page.refresh()
        if self.store.latest:
            self.top.on_computed(dict(self.store.latest))
        self.statusBar().showMessage("Refreshed", 3000)

    def show_tab(self, page):
        """Switch to a tab by its page widget (pages sit inside scroll areas)."""
        for k in range(self.tabs.count()):
            if self.tabs.widget(k).widget() is page:
                self.tabs.setCurrentIndex(k)
                return

    def _refresh(self):
        self.top.refresh()
        w = self.tabs.currentWidget()
        if isinstance(w, QtWidgets.QScrollArea):
            w = w.widget()
        if hasattr(w, "refresh"):
            w.refresh()

    def closeEvent(self, e):
        if self.store.log.active:
            self.home.stop_and_name(self.ask_name_on_stop)
        self.sim.shutdown()
        self.ble.shutdown()
        self.store.stop_recording()
        super().closeEvent(e)
