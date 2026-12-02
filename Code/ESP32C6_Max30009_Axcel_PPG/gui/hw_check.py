"""
hw_check.py - quick "is everything connected?" check for the NeckBioZ board.

What it does:
  1. Finds the ESP32-C6 USB serial port (Espressif USB vendor id 0x303A).
  2. Resets the board and captures the firmware's boot log at 115200 baud.
  3. Reads the firmware's own detection lines (accelerometer, PPG, MAX30009
     part ID and clock/PLL) and prints a PASS / FAIL table.
  4. Optional (--ble): connects over Bluetooth LE like the GUI does and reads
     one STATUS packet, which carries the electrode (lead-off) flag and
     whether the PPG LEDs are actually running.

Usage:
  python hw_check.py              # serial only
  python hw_check.py --ble        # serial, then Bluetooth status
  python hw_check.py --port COM3  # skip port auto-detect

It never writes firmware; it only resets the chip (same as pressing RST).
"""
import argparse
import re
import sys
import time

import serial
import serial.tools.list_ports

ESPRESSIF_VID = 0x303A


def find_port():
    ports = list(serial.tools.list_ports.comports())
    for p in ports:
        if p.vid == ESPRESSIF_VID:
            return p.device
    return ports[0].device if len(ports) == 1 else None


def open_port(port, timeout_s=8.0):
    """Open the port, retrying while USB re-enumerates after a reset."""
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        try:
            return serial.Serial(port, 115200, timeout=0.1, write_timeout=1)
        except serial.SerialException:
            time.sleep(0.2)
    raise SystemExit(f"Could not reopen {port} after reset")


def capture_boot(port, listen_s):
    s = serial.Serial(port, 115200, timeout=0.1)
    # Hardware reset through the USB-Serial-JTAG peripheral: RTS=EN low, DTR=IO9 high (normal boot).
    s.dtr = False
    s.rts = True
    time.sleep(0.1)
    s.rts = False
    s.close()
    time.sleep(0.5)
    s = open_port(port)
    buf = b""
    t0 = time.time()
    sent_status = False
    while time.time() - t0 < listen_s:
        buf += s.read(4096)
        if not sent_status and b"Type HELP" in buf:
            s.write(b"STATUS\n")
            sent_status = True
    s.close()
    return buf.decode("utf-8", errors="replace")


def analyse(log):
    rows = []  # (item, ok, detail); ok None = not tested

    def find(pat):
        m = re.search(pat, log)
        return m

    banner = find(r"=== Neck BioZ.*firmware (\S+) ===")
    rows.append(("Firmware boots / prints banner", bool(banner),
                 f"firmware {banner.group(1)}" if banner else "no banner seen (wrong port, or not this firmware?)"))

    m = find(r"Accelerometer MMA8452Q: (found|NOT FOUND) \((0x[0-9A-Fa-f]+)\)")
    if m:
        rows.append(("MMA8452Q accelerometer (I2C 0x1C/0x1D)", m.group(1) == "found",
                     f"{m.group(1)} at {m.group(2)}" if m.group(1) == "found" else "no reply at 0x1C or 0x1D"))
    else:
        rows.append(("MMA8452Q accelerometer (I2C 0x1C/0x1D)", False, "line missing from log"))

    m = find(r"PPG (MAX30102 raw|SEN0344): (found|NOT FOUND)")
    if m:
        rows.append(("MAX30102 PPG (I2C 0x57)", m.group(2) == "found", f"{m.group(1)}: {m.group(2)}"))
    else:
        rows.append(("MAX30102 PPG (I2C 0x57)", False, "line missing from log"))

    m = find(r"BioZ MAX30009: (found|NOT FOUND) \(part ID (0x[0-9A-Fa-f]+)")
    if m:
        pid = int(m.group(2), 16)
        id_ok = pid == 0x42
        if id_ok:
            detail = "part ID 0x42 read correctly over SPI"
        elif pid in (0x00, 0xFF):
            detail = f"part ID {m.group(2)}: MISO stuck {'low' if pid == 0 else 'high'} (no SPI reply)"
        else:
            detail = f"part ID {m.group(2)}: garbled SPI (wiring/level shifter/clock)"
        rows.append(("MAX30009 SPI part ID (expect 0x42)", id_ok, detail))
        if id_ok:
            found = m.group(1) == "found"
            clk = find(r"Clock: (.+)")
            if found:
                ext = clk and "EV kit" in clk.group(1)
                rows.append(("MAX30009 PLL lock", True,
                             "locked on external 32.768 kHz osc" if ext else "locked on internal osc (external osc did not lock)"))
            else:
                rows.append(("MAX30009 PLL lock", False, "part ID OK but PLL failed to lock on both clocks"))
        else:
            rows.append(("MAX30009 PLL lock", None, "not tested (no SPI)"))
    else:
        rows.append(("MAX30009 SPI part ID (expect 0x42)", None, "no BioZ line (ENABLE_BIOZ is 0 in config.h?)"))

    done = "Type HELP" in log
    rows.append(("setup() finishes (no hang)", done,
                 "reached end of setup" if done else "stopped before end of setup; last line: "
                 + (log.strip().splitlines()[-1] if log.strip() else "(nothing)")))
    bt = find(r"Bluetooth (advertising|start FAILED)")
    rows.append(("Bluetooth advertising", bool(bt) and bt.group(1) == "advertising",
                 bt.group(0) if bt else "line missing"))
    return rows


async def ble_status(wait_s):
    import protocol as pr
    from bleak import BleakClient, BleakScanner
    dev = await BleakScanner.find_device_by_name(pr.DEVICE_NAME, timeout=10)
    if dev is None:
        return None, "NeckBioZ not found in a 10 s Bluetooth scan"
    got = {}

    def on_data(_, data):
        r = pr.parse(bytes(data))
        if r and r[1] == "status":
            got["s"] = r[2]
            got["t_ms"] = r[0].t_ms
        if r and r[1] == "info":
            got["info"] = r[2]
        if r and r[1] == "log":
            print("  BLE log:", r[2])

    async with BleakClient(dev) as c:
        await c.start_notify(pr.DATA_UUID, on_data)
        await c.write_gatt_char(pr.CMD_UUID, b"HELLO", response=True)
        t0 = time.time()
        while time.time() - t0 < wait_s and "s" not in got:
            import asyncio
            await asyncio.sleep(0.2)
        # keep listening a little so the electrode check (1 Hz) is fresh
        import asyncio
        await asyncio.sleep(2.5)
        await c.stop_notify(pr.DATA_UUID)
    return got, None


def print_table(rows):
    w = max(len(r[0]) for r in rows)
    print("\n" + "Check".ljust(w) + "  Result  Detail")
    print("-" * (w + 40))
    for item, ok, detail in rows:
        res = "PASS" if ok else ("----" if ok is None else "FAIL")
        print(f"{item.ljust(w)}  {res}    {detail}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port")
    ap.add_argument("--listen", type=float, default=10.0, help="seconds of boot log to capture")
    ap.add_argument("--ble", action="store_true", help="also read the STATUS packet over Bluetooth")
    a = ap.parse_args()

    port = a.port or find_port()
    if not port:
        raise SystemExit("No ESP32 serial port found. Is the USB cable a data cable?")
    print(f"Port: {port}. Resetting board and listening {a.listen:.0f} s...\n")
    log = capture_boot(port, a.listen)
    print("----- boot log -----")
    print(log.rstrip() or "(nothing received)")
    print("--------------------")
    rows = analyse(log)

    if a.ble:
        import asyncio
        import protocol as pr
        try:
            got, err = asyncio.run(ble_status(15))
        except Exception as e:  # noqa: BLE001
            got, err = None, f"Bluetooth error: {e}"
        s = got.get("s") if got else None
        if s is None:
            rows.append(("BLE status packet", False, err or "no STATUS packet received"))
        else:
            up = got.get("t_ms", 0) / 1000
            rows.append(("BLE status packet", True,
                         f"mode={pr.MODE_NAMES.get(s.mode, s.mode)}, board up {up:.0f} s "
                         "(sensors are detected only at boot)"))
            # Same detection results the boot log prints, read from the status flags.
            rows.append(("[BLE] MMA8452Q accelerometer found", s.flag(pr.ST_ACCEL_OK), "I2C detect at boot"))
            rows.append(("[BLE] MAX30102 PPG found (0x57, ID 0x15)", s.flag(pr.ST_PPG_OK), "I2C detect at boot"))
            info = got.get("info")
            pid = info.part_id if info else None
            if pid is not None:
                d = ("0x42 OK" if pid == 0x42 else
                     f"0x{pid:02X}: MISO stuck {'low' if pid == 0 else 'high'} (no SPI reply)" if pid in (0, 0xFF)
                     else f"0x{pid:02X}: garbled SPI")
                rows.append(("[BLE] MAX30009 SPI part ID (expect 0x42)", pid == 0x42, d))
            rows.append(("[BLE] MAX30009 init + PLL lock", s.flag(pr.ST_BIOZ_OK),
                         ("ext 32.768 kHz osc" if s.flag(pr.ST_EXT_CLOCK) else "internal osc")
                         if s.flag(pr.ST_BIOZ_OK) else "failed (part ID wrong or PLL did not lock)"))
            rows.append(("PPG LEDs running", s.flag(pr.ST_PPG_RUNNING),
                         "PPG sampling on" if s.flag(pr.ST_PPG_RUNNING) else
                         "PPG idle (LEDs off): Use mode between recordings, or PPG not found"))
            running = s.flag(pr.ST_BIOZ_RUNNING)
            if not running:
                why = ("calibrating" if s.flag(pr.ST_CAL_RUNNING) else
                       "is OFF (press BioZ ON in the GUI)" if not s.flag(pr.ST_BIOZ_ENABLED) else
                       "drive not running")
                rows.append(("Electrodes attached (lead-off)", None, f"not tested: BioZ {why}"))
            else:
                off = s.flag(pr.ST_ELECTRODE_OFF)
                rows.append(("Electrodes attached (lead-off)", not off,
                             "drive electrode out of range (disconnected)" if off else "drive current in range"))
    print_table(rows)
    sys.exit(0 if all(r[1] is not False for r in rows) else 1)


if __name__ == "__main__":
    main()
