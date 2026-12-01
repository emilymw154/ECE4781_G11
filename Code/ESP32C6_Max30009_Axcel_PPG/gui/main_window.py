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
from tab_calibration import CalibrationTab
from tab_compensated import CompensatedTab
from tab_computed import ComputedTab
from tab_home import HomeTab
from tab_offline import OfflineTab
from tab_raw import RawTab


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, record_folder: str):
        super().__init__()
        self.setWindowTitle("NeckBioZ - neck bioimpedance sleep apnea screening")
        self.resize(1500, 950)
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
        for w, name in ((self.home, "Home"), (self.raw, "Raw"), (self.computed, "Computed"),
                        (self.comp, "Compensated"), (self.offline, "Offline"), (self.calibration, "Calibration")):
            self.tabs.addTab(w, name)
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage(f"Recordings folder: {record_folder}")

        self.t_compute = QtCore.QTimer(self)
        self.t_compute.timeout.connect(self.store.compute)
        self.t_compute.start(1000)
        self.t_plot = QtCore.QTimer(self)
        self.t_plot.timeout.connect(self._refresh)
        self.t_plot.start(100)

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
    def _refresh(self):
        w = self.tabs.currentWidget()
        if hasattr(w, "refresh"):
            w.refresh()

    def closeEvent(self, e):
        self.sim.shutdown()
        self.ble.shutdown()
        self.store.stop_recording()
        super().closeEvent(e)
