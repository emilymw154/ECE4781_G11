"""
ble_worker.py - the Bluetooth LE link to the device (bleak, in a background thread).

Why a thread: bleak is asyncio-based (asyncio = Python's cooperative
multitasking), and the Qt GUI has its own event loop. Running bleak's loop in
a QThread keeps the plots smooth while Bluetooth waits for data. Results come
back to the GUI through Qt signals, which Qt delivers safely across threads.

What it does
  1. Scans for a device named "NeckBioZ" (or advertising our service UUID).
  2. Connects and subscribes to the DATA characteristic (notifications =
     the device pushes packets without being asked).
  3. Sends "HELLO" so the device replies with its INFO and calibration packets.
  4. If the link drops it says so (the DataStore logs the gap) and keeps
     trying to reconnect until you press Disconnect.

Both this class and simulator.Simulator have the same signals and methods, so
the rest of the GUI does not care which one is feeding it.
"""
from __future__ import annotations

import asyncio
import time

from PyQt5 import QtCore

import protocol as pr

try:
    from bleak import BleakClient, BleakScanner
    HAVE_BLEAK = True
except ImportError:  # GUI still runs (simulator / offline) without bleak
    HAVE_BLEAK = False


class BleWorker(QtCore.QThread):
    packet = QtCore.pyqtSignal(bytes, float)   # raw notification, PC receive time (Unix s)
    connected = QtCore.pyqtSignal(str)         # device address
    disconnected = QtCore.pyqtSignal()
    state = QtCore.pyqtSignal(str)             # human-readable link state

    SCAN_TIMEOUT_S = 6.0
    RETRY_S = 2.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._want = False            # user wants a connection
        self._quit = False
        self._client = None
        self._wake: asyncio.Event | None = None

    # ------------------------------------------------------- GUI-side API --
    def start_link(self):
        self._want = True
        if not self.isRunning():
            self.start()
        else:
            self._poke()

    def stop_link(self):
        self._want = False
        self._poke()

    def send(self, text: str):
        """Queue a text command (e.g. 'RATE 100'). Ignored when not connected."""
        if self._loop and self._client:
            asyncio.run_coroutine_threadsafe(self._write(text), self._loop)

    def shutdown(self):
        self._quit = True
        self._want = False
        self._poke()
        self.wait(5000)

    @property
    def is_connected(self) -> bool:
        return bool(self._client and self._client.is_connected)

    # ------------------------------------------------------------ thread --
    def run(self):
        if not HAVE_BLEAK:
            self.state.emit("bleak is not installed: pip install bleak")
            return
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._wake = asyncio.Event()
        try:
            self._loop.run_until_complete(self._main())
        finally:
            self._loop.close()
            self._loop = None

    def _poke(self):
        if self._loop and self._wake:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _sleep_or_wake(self, s):
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=s)
        except asyncio.TimeoutError:
            pass
        self._wake.clear()

    async def _main(self):
        while not self._quit:
            if not self._want:
                self.state.emit("Not connected")
                await self._sleep_or_wake(3600)
                continue
            dev = await self._scan()
            if dev is None:
                if self._want:
                    self.state.emit("Device not found, retrying...")
                    await self._sleep_or_wake(self.RETRY_S)
                continue
            await self._session(dev)
            if self._want and not self._quit:
                self.state.emit("Link lost, reconnecting...")
                await self._sleep_or_wake(self.RETRY_S)

    async def _scan(self):
        self.state.emit(f"Scanning for {pr.DEVICE_NAME}...")
        try:
            return await BleakScanner.find_device_by_filter(
                lambda d, ad: (d.name == pr.DEVICE_NAME) or
                              (pr.SERVICE_UUID.lower() in [u.lower() for u in (ad.service_uuids or [])]),
                timeout=self.SCAN_TIMEOUT_S)
        except Exception as e:  # adapter off, permissions, ...
            self.state.emit(f"Scan failed: {e}")
            return None

    async def _session(self, dev):
        lost = asyncio.Event()

        def on_disc(_client):
            self._loop.call_soon_threadsafe(lost.set)

        def on_data(_char, data: bytearray):
            self.packet.emit(bytes(data), time.time())

        self.state.emit(f"Connecting to {dev.address}...")
        try:
            async with BleakClient(dev, disconnected_callback=on_disc, timeout=15.0) as client:
                self._client = client
                await client.start_notify(pr.DATA_UUID, on_data)
                self.connected.emit(dev.address)
                self.state.emit(f"Connected to {dev.address}")
                await self._write("HELLO")
                while self._want and not self._quit and not lost.is_set() and client.is_connected:
                    await self._sleep_or_wake(0.5)
                if client.is_connected:
                    try:
                        await client.stop_notify(pr.DATA_UUID)
                    except Exception:
                        pass
        except Exception as e:
            self.state.emit(f"Connection error: {e}")
        finally:
            was = self._client is not None
            self._client = None
            if was:
                self.disconnected.emit()

    async def _write(self, text: str):
        c = self._client
        if not c:
            return
        try:
            # write-with-response: the device confirms each command was received
            await c.write_gatt_char(pr.CMD_UUID, text.encode("ascii"), response=True)
        except Exception as e:
            self.state.emit(f"Command '{text}' failed: {e}")
