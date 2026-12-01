"""
main_window.py - the window, the data source (Bluetooth or simulator) and
the timers that drive computing and plotting.

  Data flow:  BleWorker / Simulator --packet--> DataStore.handle_packet
              (decode, timestamps, gaps, CSV)  --signals--> tabs
  Timers:     1 Hz  DataStore.compute()   (breathing rate, posture, trend, events)
              10 Hz refresh() of the visible tab only (keeps the GUI light)
"""
from __future__ import annotations

import os

from PyQt5 import QtCore, QtWidgets

from ble_worker import BleWorker
from datastore import DataStore
from simulator import Simulator
import equations
from tab_calibration import CalibrationTab
from tab_compensated import CompensatedTab
from tab_computed import ComputedTab
from tab_home import HomeTab
from tab_offline import OfflineTab
from tab_raw import RawTab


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


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, record_folder: str):
        super().__init__()
        self.setWindowTitle("NeckBioZ - neck bioimpedance sleep apnea screening")
        self.start_maximized = self._fit_to_screen()
        self.store = DataStore(record_folder)
        self.ble = BleWorker(self)
        self.sim = Simulator(self)
        self.source = None
        for src in (self.ble, self.sim):
            src.packet.connect(self._on_packet)
            src.connected.connect(self._on_connected)
            src.disconnected.connect(self._on_disconnected)
            src.state.connect(self._on_state)

        self.tabs = QtWidgets.QTabWidget()
        self.home = HomeTab(self)
        self.raw = RawTab(self)
        self.computed = ComputedTab(self)
        self.comp = CompensatedTab(self)
        self.offline = OfflineTab(self)
        self.calibration = CalibrationTab(self)
        self.math = equations.MathTab(self)
        for w, name in ((self.home, "Home"), (self.raw, "Raw"), (self.computed, "Computed"),
                        (self.comp, "Compensated"), (self.offline, "Offline"), (self.calibration, "Calibration"),
                        (self.math, "Math")):
            self.tabs.addTab(_fit(w), name)
        eq_box = QtWidgets.QCheckBox("Show equations beside plots")
        eq_box.setChecked(True)
        eq_box.toggled.connect(equations.set_panels_visible)
        self.tabs.setCornerWidget(eq_box, QtCore.Qt.TopRightCorner)
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage(f"Recordings folder: {record_folder}")

        self.t_compute = QtCore.QTimer(self)
        self.t_compute.timeout.connect(self.store.compute)
        self.t_compute.start(1000)
        self.t_plot = QtCore.QTimer(self)
        self.t_plot.timeout.connect(self._refresh)
        self.t_plot.start(100)

    def _fit_to_screen(self) -> bool:
        """Size the window to the screen it opens on instead of a fixed
        1500 x 950, which is taller and wider than a laptop at 125-150 %
        Windows display scaling (e.g. 1920 x 1080 at 150 % = 1280 x 720 usable
        "logical" pixels). Returns True when the screen is small enough that
        the window should simply open maximized."""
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
            self.home.log(f"> {cmd}")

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
            self.home.set_link_text(text)
            self.statusBar().showMessage(text, 5000)

    # ---------------------------------------------------------- refresh --
    def show_tab(self, page):
        """Switch to a tab by its page widget (pages sit inside scroll areas)."""
        for k in range(self.tabs.count()):
            if self.tabs.widget(k).widget() is page:
                self.tabs.setCurrentIndex(k)
                return

    def _refresh(self):
        w = self.tabs.currentWidget()
        if isinstance(w, QtWidgets.QScrollArea):
            w = w.widget()
        if hasattr(w, "refresh"):
            w.refresh()

    def closeEvent(self, e):
        self.sim.shutdown()
        self.ble.shutdown()
        self.store.stop_recording()
        super().closeEvent(e)
