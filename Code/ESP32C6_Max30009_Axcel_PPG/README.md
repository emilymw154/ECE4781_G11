# NeckBioZ: neck-worn sleep apnea screening wearable (ECE 4781)

Firmware (Arduino IDE) and a Python GUI for a neck-worn device that records
bioimpedance (BioZ: how strongly tissue opposes a tiny AC current), motion,
posture, heart rate and SpO2 (blood-oxygen saturation), and streams them to a
PC over Bluetooth LE.

Status (2026-12-02): firmware compiles for both boards on ESP32 Arduino cores
3.3.x and 4.0.x. On the Beetle ESP32-C6 the MMA8452Q accelerometer and the
MH-ET LIVE MAX30102 PPG board (`USE_MAX30102_RAW` on) are wired and streaming
to the GUI. The MAX30009 BioZ board is wired on SPI through the TXB0104 level
shifter (see [Pin map](#pin-map-all-devices)); check it with
[`hw_check.py`](#hardware-check-hw_checkpy) before trusting BioZ data. The
PC side is now two apps: the **BioZ measurement GUI** (live data) and the
**BioZ data app GUI** (open and process recordings). For the first run with
sensors, start with [First power-up](#first-power-up).

---

## Safety notes (read first)

1. **Never power the device from a wall-connected supply while electrodes are on
   a person.** Use a battery, or a laptop running on battery. A USB cable to a
   mains-powered PC links the electrodes to mains earth through the PC.
2. **Single-fault protection is incomplete on the EV kit.** The MAX30009
   datasheet shows 47 nF coupling capacitors *and* 40.2 kΩ series resistors on
   each electrode for single-fault protection (protection if one part fails
   short). The MAX30009EVKIT sensor board has the 47 nF capacitors (C5-C8) but
   **not** the 40.2 kΩ resistors. This is acceptable for a short, supervised
   class demo, but should be stated in the report, and the 40.2 kΩ resistors
   should be added before any unsupervised or overnight use
   (Analog Devices 2021, application diagram; Analog Devices 2024, schematic p. 27).
3. **Drive current.** The firmware drives 64 µA rms (90.5 µA peak). The chip's
   own safety table allows 256 µA above 2.048 kHz and 1,280 µA above
   16.384 kHz (Analog Devices 2021, Table 10), so every frequency used here
   (5, 50, 100, 200 kHz) is well inside the limit. The firmware always programs
   the frequency **before** the current (the chip enforces the limit for the
   frequency that is set) and reads the current register back; a clamped
   current is reported in the Serial Monitor.
4. **Electrodes:** wet gel ECG electrodes, on intact skin only, never across
   the chest (heart) and never on someone with an implanted electronic device
   (pacemaker, defibrillator). Remove them if the skin itches or reddens.
5. **Not a medical device.** Event counts, SpO2 and "events per hour" are
   screening indicators for a class project, not a diagnosis.
6. **1.8 V only on the MAX30009 side.** The MAX30009 SDO pin is rated to 2.2 V
   maximum (Analog Devices 2021, Absolute Maximum Ratings). Never connect it to
   3.3 V; it goes through the TXB0104 low side.
7. **ESP32-C3 strapping pins.** On the XIAO ESP32-C3 bench build, GPIO 8 and 9
   choose the boot mode at reset. If the board boots into download mode with
   the MAX30009 wired, unplug the D9 (MISO) wire, reset, and plug it back.

---

## Contents

| Path | What it is |
|---|---|
| `ESP32_C6_Demo/` | Firmware for the real wearable: **DFRobot Beetle ESP32-C6** |
| `ESP32_C3/` | Same firmware for bench tests on a **Seeed XIAO ESP32-C3** (only `board_pins.h` differs) |
| `gui/` | Python GUIs (PyQt5 + pyqtgraph): measurement GUI, data app, hardware check, launchers |
| `docs/` | `NeckBioZ_math_reference.pdf` (every GUI calculation, typeset) and its `.tex` source |
| `recordings/` | Default folder for recorded CSV files (created on first recording; not in git, see `.gitignore`) |
| `.gitignore` | Keeps `recordings/` and Python caches out of the repository |
| `README.md` | This file. Kept up to date with every change. |

Firmware files (identical in both sketch folders except `board_pins.h`):

| File | Purpose |
|---|---|
| `*.ino` | Entry point; only includes `app.h` |
| `board_pins.h` | Board name and pins (the only per-board file) |
| `config.h` | Every setting: defaults, sensor switches, MAX30009 frequency table |
| `app.h` | `setup()`, `loop()`, text commands, status packets |
| `protocol.h` | Bluetooth packet layout (mirrored in `gui/protocol.py`) |
| `max30009.h` | MAX30009 register-level SPI driver |
| `bioz_engine.h` | BioZ streaming, frequency sweep, datasheet calibration, saving calibration in flash |
| `accel_mma8452.h` | MMA8452Q accelerometer driver |
| `ppg.h` | Raw MAX30102 driver selected for the final C6 build |
| `motion.h` | Motion detector (threshold set on the GUI Home tab) |
| `scheduler.h` | Demo / Use mode state machine |
| `ble_link.h` | Bluetooth LE server, batching, command queue |

GUI files (`gui/`):

| File | Purpose |
|---|---|
| `Make desktop shortcuts.bat` | Run once: puts **BioZ measurement GUI** and **BioZ data app GUI** shortcuts on the desktop (and removes the old "NeckBioZ GUI" shortcut) |
| `Open BioZ measurement GUI.bat` / `(console).bat` | Start the measurement GUI; the console version keeps a window open so errors stay visible |
| `Open BioZ data app GUI.bat` / `(console).bat` | Start the data app, same two versions |
| `run_gui.py` | Measurement GUI entry point: `python run_gui.py` (or `--sim` for the simulator) |
| `run_data_app.py` | Data app entry point: `python run_data_app.py [FILE.csv]` |
| `hw_check.py` | Command-line "is everything connected?" check over USB serial (and optionally Bluetooth) |
| `main_window.py` | Measurement GUI window: data source switching, timers, log |
| `topbar.py`, `sidebar.py` | Top bar (connect, status lights, readouts) and left settings sidebar |
| `tab_home.py`, `tab_raw.py`, `tab_computed.py`, `tab_compensated.py`, `tab_calibration.py` | Measurement GUI tabs |
| `data_app.py`, `tab_offline.py`, `offline_methods.py` | Data app window, its Offline tab and the numbered offline methods |
| `datastore.py` | Packet handling, time stamps, gap detection, CSV logging, 1 Hz computed values |
| `processing.py` | Every signal-processing step, each with its reason and source |
| `equations.py` | The formula behind every calculated plot (opened from the triangle bar beside each plot) |
| `make_math_pdf.py` | Rebuilds `docs/NeckBioZ_math_reference.pdf` from `equations.py` |
| `spo2_cal.py`, `spo2_calibrations.json` | Named SpO2 calibrations (made on the Calibration tab) |
| `protocol.py` | Packet decoder (and encoder used by the simulator) |
| `ble_worker.py` | Bluetooth LE client (bleak) in a background thread |
| `simulator.py` | Fake device that sends the firmware's exact packets |
| `plots.py` | Shared plotting helpers |
| `requirements.txt` | Python packages |
| `CALIBRATION_AND_COMPARISON.md`, `PPG_finger_comparison.csv` | Neck vs fingertip PPG comparison notes and data |

---

## Quick start

### A. Bench test: XIAO ESP32-C3 (no sensors needed) or no board at all

1. Install the GUI (see [GUI setup](#gui-setup)), then run
   `python run_gui.py --sim`. The simulator acts like a complete device, so
   every tab, the CSV, gap logging and the event detector can be tried with
   no hardware. On the Home tab, **Simulate 5 s Bluetooth drop** and
   **Lose 3 packets** test gap logging.
2. To test the real Bluetooth link: flash `ESP32_C3/ESP32_C3.ino` to the XIAO
   (see [Arduino setup](#arduino-ide-setup)). With nothing wired, the Serial
   Monitor shows the accelerometer, PPG and BioZ as `NOT FOUND`; everything
   else runs. In the GUI choose **Bluetooth (NeckBioZ)** and press **Connect**.
   You should see status updates, the settings boxes follow the device, and
   setting changes are echoed in the log.

### B. The real wearable (Beetle ESP32-C6), step by step

1. **Wire it** using [Pin map (all devices)](#pin-map-all-devices) below.
   Unplug the EV kit's microcontroller ribbon (J3) first. Power off while wiring.
2. **Arduino IDE, one-time setup** (details in [Arduino IDE setup](#arduino-ide-setup)):
   - Tools > Board > Boards Manager: install **esp32** by Espressif.
   - No MAX30102-specific Arduino library is required; the selected raw driver uses register-level I2C.
3. **Upload:**
   - Plug the Beetle into the PC with a USB-C data cable.
   - File > Open: `Code/ESP32C6_Max30009_Axcel_PPG/ESP32_C6_Demo/ESP32_C6_Demo.ino`.
   - Tools > Board > esp32 > **DFRobot Beetle ESP32-C6**.
   - Tools > **USB CDC On Boot > Enabled**.
   - Tools > Port: the Beetle's COM port.
   - Click **Upload** (the right-arrow button).
   - If the upload can't connect: hold **BOOT**, tap **RST**, release BOOT,
     upload again, then tap RST once it finishes.
4. **Check it:** Tools > Serial Monitor at **115200** baud, tap RST. The banner
   lists each sensor as OK or NOT FOUND (see [First power-up](#first-power-up)).
   Close the Serial Monitor afterwards. Or, with the Serial Monitor closed, run
   `python hw_check.py` in `gui/` for a PASS / FAIL table
   (see [Hardware check](#hardware-check-hw_checkpy)).
5. **Run the GUI:** in `gui/`, double-click **Make desktop shortcuts.bat**
   once, then start **BioZ measurement GUI** from the desktop. The first start
   installs any missing Python packages. From Command Prompt instead:
   ```
   cd "<repo>\Code\ESP32C6_Max30009_Axcel_PPG\gui"
   python -m pip install -r requirements.txt
   python run_gui.py
   ```
   Replace `<repo>` with the folder you cloned the repository into. The pip line is only needed
   once per PC.
6. **Connect:** turn Bluetooth on in Windows (no pairing needed). In the top
   bar, Source = **Bluetooth (NeckBioZ)**, press **Connect**; the status lights
   turn green for each sensor found. On the Home tab press **Start recording**;
   **Stop** asks for a name and saves `BioZ_<name>_<start time>.csv`.
   Open recordings later in **BioZ data app GUI**.
7. **Safety:** with electrodes on a person, run the laptop on battery (see
   [Safety notes](#safety-notes-read-first)).

### Pin map (all devices)

Beetle ESP32-C6 (the wearable). Full details and the XIAO C3 pins are in
[Wiring](#wiring).

| Device | Device pin | Beetle ESP32-C6 pin | Notes |
|---|---|---|---|
| MMA8452Q accelerometer | VCC | 3V3 | |
| | GND | GND | |
| | SDA | GPIO 19 | I2C, shared with the PPG |
| | SCL | GPIO 20 | I2C, shared with the PPG |
| | I1, I2, SA0 | not connected | firmware tries addresses 0x1D, then 0x1C |
| MH-ET LIVE MAX30102 board | VIN | 3V3 | |
| | GND | GND | |
| | SDA | GPIO 19 | I2C address 0x57 |
| | SCL | GPIO 20 | |
| | INT | not connected | FIFO polled by firmware |
| 1.8 V supply (TCR2LF18 or your 1.8 V converter) | IN | 3V3 | add the input/output capacitors |
| | GND | GND | |
| | OUT (1.8 V) | EV kit J1 pin 3, TXB0104 VCCA and OE | **check 1.8 V with a meter before connecting** |
| TXB0104 level shifter | VCCB | 3V3 | |
| | VCCA, OE | 1.8 V | |
| | GND | GND | |
| | A1 | EV kit J1 pin 13 (SDO) | 1.8 V side |
| | B1 | GPIO 21 (MISO) | 3.3 V side |
| MAX30009 EV kit (sensor board) | J1 pin 11 SCLK | GPIO 23 | direct wire |
| | J1 pin 12 SDI | GPIO 22 | direct wire |
| | J1 pin 13 SDO | through TXB0104 A1 → B1 → GPIO 21 | never wire SDO straight to the ESP32 |
| | J2 pin 8 CSB | GPIO 7 | direct wire |
| | J1 pin 3 | 1.8 V | |
| | J1 pins 4, 16 | GND | |
| | J2 pin 6 INT | not connected | firmware polls |
| | EL1, EL2B, EL3B, EL4 | electrodes | see [Electrodes](#electrodes-4-lead-wet-gel) |
| Status LED | | GPIO 15 | on-board blue LED |

All grounds are common (Beetle GND, regulator, TXB0104, EV kit, sensors).

---

## Wiring

All logic on the ESP32 side is 3.3 V. The MAX30009 side is 1.8 V.

### Power

```
 Beetle 3V3 ──┬──────────────────────────── MMA8452Q VCC, MAX30102 breakout VCC (if 3.3 V compatible)
              ├──────────────────────────── TXB0104 VCCB (pin 14)
              └── TCR2LF18 IN
                  TCR2LF18 OUT (1.8 V) ──┬── EV kit J1 pin 3 (1V8)
                                         └── TXB0104 VCCA (pin 1) and OE (pin 8)
 Beetle GND ─── TCR2LF18 GND ─── TXB0104 GND (pin 7) ─── EV kit J1 pin 4 and pin 16 (GND)
                                                     └── MMA8452Q GND, MAX30102 breakout GND
```

- **Unplug the EV kit's microcontroller board (the J3 ribbon).** Its processor is
  also an SPI master on the same wires and would fight the ESP32. The sensor
  board you keep (MAX30009_EVKIT_B) has the MAX30009, the 32.768 kHz oscillator
  Y1, the 47 nF electrode capacitors, the guard traces and the electrode
  jumpers; all are powered from the 1.8 V you feed into J1 pin 3
  (Analog Devices 2024, schematic p. 27).
- **TCR2LF18:** 1.8 V low-dropout regulator (a regulator that works with a small
  input-output difference) on perfboard. Add the input and output capacitors
  from its datasheet (typically 1 µF each, ceramic, close to the pins). This
  value is from memory of the TCR2LF series datasheet and was not re-checked.
- TXB0104 OE (output enable) is referenced to VCCA, so tie it to 1.8 V.
  Pin numbers above are for the 14-pin TSSOP/SOIC TXB0104; on a breakout board,
  use the labels printed on the board.

### ESP32 to MAX30009 EV kit (SPI)

| Signal | Beetle ESP32-C6 GPIO | XIAO ESP32-C3 pin (GPIO) | Path | EV kit pin |
|---|---|---|---|---|
| SCLK (clock) | 23 | D8 (GPIO 8) | direct wire | J1 pin 11 |
| SDI (data into MAX30009) | 22 | D10 (GPIO 10) | direct wire | J1 pin 12 |
| SDO (data out of MAX30009) | 21 | D9 (GPIO 9) | **TXB0104: A1 (1.8 V side) ← SDO, B1 (3.3 V side) → ESP32** | J1 pin 13 |
| CSB (chip select) | 7 | D3 (GPIO 5) | direct wire | J2 pin 8 |
| 1.8 V | | | from TCR2LF18 | J1 pin 3 |
| GND | GND | GND | | J1 pins 4, 16 |
| INT | not used (the firmware polls) | | | J2 pin 6 |

Why only SDO goes through the level shifter: SCLK, SDI and CSB tolerate up to
5.5 V and read as "high" above 1.4 V, so 3.3 V can drive them directly. SDO
only swings to 1.8 V, which is not a reliable high for the ESP32, and is rated
to 2.2 V maximum, so it must not see 3.3 V (Analog Devices 2021, Absolute
Maximum Ratings: "SDI/SDA, SCLK/SCL, CSB/I2C_SEL to DGND ... +5.5V";
"SDO/ADDR to DGND ... +2.2V"). A second reason: SCLK and SDI have 10 kΩ
pull-ups (R6, R7) to 1.8 V on the kit, and TXB-family auto-direction shifters
are known to misbehave with strong pull-ups (from memory of TI's TXB0104
guidance, not re-verified). Unused TXB0104 channels: tie their A inputs to
GND (or leave as the datasheet allows).

### Electrodes (4-lead, wet gel)

| MAX30009 pin | Role | Firmware setting (reg 0x43 = 0xA0) |
|---|---|---|
| EL1 | Drive + (DRVP) | outer electrode, one side of the neck |
| EL2B | Sense + (BIP) | inner electrode, same side as EL1 |
| EL3B | Sense − (BIN) | inner electrode, other side |
| EL4 | Drive − (DRVN) | outer electrode, other side |

Drive electrodes go outside the sense electrodes (tetrapolar, 4-lead
measurement), so electrode-skin resistance does not add to the measured value
(Grimnes & Martinsen 2015). Set the EV kit electrode jumpers (J4-J9) for
EL1/EL2B/EL3B/EL4 as in `Pics/BioMUX_settings.png` (repository root).

### Accelerometer (MMA8452Q breakout, I2C)

| MMA8452Q | Beetle ESP32-C6 | XIAO ESP32-C3 |
|---|---|---|
| VCC (3.3 V) | 3V3 | 3V3 |
| GND | GND | GND |
| SDA | GPIO 19 | D4 (GPIO 6) |
| SCL | GPIO 20 | D5 (GPIO 7) |
| SA0 | either; the firmware tries 0x1D then 0x1C | |

### PPG: MH-ET LIVE MAX30102 board (I2C address 0x57)

| MAX30102 board pin | Beetle ESP32-C6 connection | Notes |
|---|---|---|
| VIN | 3V3 | Check the silkscreen on your board before powering |
| GND | GND | Common ground |
| SDA | GPIO 19 | Shared I2C bus, address 0x57 |
| SCL | GPIO 20 | Shared I2C bus |
| INT | Not connected | Firmware polls the FIFO |

The board in use is an MH-ET LIVE MAX30102, and `ESP32_C6_Demo/config.h`
has `USE_MAX30102_RAW` defined to match (the DFRobot SEN0344 option is off).
The firmware reads raw red and IR samples at 100 Hz; the GUI calculates
preliminary HR and SpO2 estimates. Those estimates are uncalibrated, and neck
placement may produce substantially different results from fingertip use.

### Status LED

Beetle: on-board blue LED (GPIO 15). XIAO ESP32-C3 has no user LED; optional
LED + 330 Ω to GND on D2 (GPIO 4). Off = waiting for the GUI; on = connected;
blinking = connected and recording BioZ/PPG.

---

## Arduino IDE setup

1. **Board package:** Tools > Board > Boards Manager > "esp32" by Espressif.
   Tested to compile with **3.3.4**, **3.3.13** and **4.0.0**. The Bluetooth code picks the
   right API automatically (`ESP_ARDUINO_VERSION_MAJOR`).
2. **Board:**
   - Beetle: Tools > Board > esp32 > **DFRobot Beetle ESP32-C6**
   - XIAO: Tools > Board > esp32 > **XIAO_ESP32C3**
3. **Tools > USB CDC On Boot > Enabled** (otherwise the Serial Monitor is silent).
4. **PPG library:** None required for the selected raw MAX30102 build. The firmware accesses the sensor registers directly over I2C.
5. Open `ESP32_C6_Demo/ESP32_C6_Demo.ino` (or `ESP32_C3/ESP32_C3.ino`), Upload,
   open the Serial Monitor at **115200** baud.

Flash use: C6 about 59-62 %, C3 about 51-53 % (default partition scheme).
On core 3.3.4: C6 59 % (783,984 bytes), C3 51 % (681,494 bytes); RAM 8 % on both.

### Serial Monitor commands (same as the GUI sends)

| Command | Effect | Range |
|---|---|---|
| `HELLO` | Re-send device info and calibration | |
| `MODE DEMO` / `MODE USE` | Demo: always on. Use: scheduled + motion-triggered | |
| `BUF ms` | Buffer time before each Bluetooth send | 50-10000 |
| `RATE hz` | Accelerometer rate and BioZ output rate | 1-200 |
| `THR mg` | Motion threshold (higher = needs more movement) | 1-2000 |
| `UPER min` | Use mode: start a recording every N min | 1-600 |
| `UREC min` | Use mode: each recording lasts N min | 1-600 |
| `UQUIET min` | Use mode: quiet time before returning to the schedule | 0-60 |
| `SWP s` | Sweep period while BioZ runs (0 = off) | 0-3600 |
| `CAL` | Run the BioZ calibration (about 30 s) | |
| `SWEEP` | One frequency sweep now | |
| `STATUS` | Print the current state | |
| `HELP` | List commands | |

Settings are saved in flash (NVS) and survive a reboot.

---

## First power-up

1. **Without electrodes**, power the board from USB and open the Serial Monitor.
   Expect a banner with the board name, then lines for the accelerometer
   (`WHO_AM_I 0x2A`), PPG, and `MAX30009 part ID 0x42`.
2. **Clock:** the log says whether the PLL locked on the kit's 32.768 kHz
   oscillator (Y1) or fell back to the internal one. External is expected.
3. **Calibration** runs automatically the first time (about 30 s; it uses the
   on-chip 600 Ω resistor, so electrodes may be on or off). Coefficients are
   printed (`CAL f=... ok=1 ...`) and saved in flash. Re-run with `CAL` after
   changing current, gain or frequencies (a changed setting also invalidates
   the saved calibration automatically).
4. Connect the GUI. Check the **Sensors** tile: all OK, calibration valid,
   clock "kit 32.768 kHz".
5. **Resistor test before skin:** put a ~100 Ω resistor across the sense pair
   and ~100 Ω between each sense and drive electrode clip. |Z| on the Home tab
   should read close to the middle resistor and phase near 0 degrees.
6. Then electrodes on the neck (see the safety notes). Typical 50 kHz neck
   values are tens of ohms; breathing shows as a small ripple on the Raw tab.

---

## MAX30009 register settings (final)

Source for every value: MAX30009 datasheet (Analog Devices 2021), register map
pp. 67-90, Table 3 (frequency settings), Table 10 (current limits), pp. 46-47
(calibration). "Was" = the value in your EV kit GUI register export (a shutdown
snapshot of the GUI defaults, which gave a 128 Hz drive).

**Two changes since the table I sent in the thread:** `0x23` is now set
(fast start), and the analog high-pass in `0x24` is now chosen per frequency
(1 kHz at 5 kHz, 5 kHz otherwise). Both are marked ★.

### Fixed registers

| Reg | Name | Was | Final | Why |
|---|---|---|---|---|
| 0x0E | FIFO Config 2 | | 02 | FIFO roll-over (overwrite oldest if full); bit 4 is written to flush |
| 0x11 | System Config 1 | 02 | 40 | Out of shutdown; SPI only (DISABLE_I2C) |
| 0x12 | Pin Functional Config | | 04 | INT pin default (not used; firmware polls) |
| 0x13 | Output Pin Config | | 00 | Default |
| 0x19 | PLL Config 3 | | 00 | PLL lock window: 1 clock (low-jitter oscillator) |
| 0x1A | PLL Config 4 | 20 | **60** | Kit oscillator Y1 (32.768 kHz, ±10 ppm) as reference. Falls back to **20** (internal) if the PLL does not lock |
| 0x21 | BioZ Config 2 | 20 | 10 | Digital high-pass bypassed; digital low-pass 0.02 × SR = 3.9 Hz at 195 sps (keeps breathing and heartbeat, cuts noise) |
| 0x22 | BioZ Config 3 | 28 | 38 | 64 µA rms current drive (VDRV_MAG 3, IDRV_RGE 2); 00 during the calibration offset step |
| 0x23 ★ | BioZ Config 4 | | 01 | Fast start for ~200 ms after enabling, so the inputs settle quickly after every frequency change |
| 0x25 | BioZ Config 6 | CA | CB | Drive amplifier bandwidth high (recommended for BIA); +0x20 (DRV_RESET) during the offset step |
| 0x28 | BioZ Config 7 | | 02 | INA chopping on. Calibration only: +0x08 (Q_CLK_PHASE) for the in-phase step, +0x04 (I_CLK_PHASE) for the quadrature step |
| 0x41 | BioZ Mux Config 1 | | 02 | Electrodes connected (MUX_EN). Calibration: **A0** = on-chip 600 Ω resistor (BMUX_RSEL 2, BIST on), electrodes switched out |
| 0x42 | BioZ Mux Config 2 | 01 | 03 | Guard drive on (the kit has guard traces around BIP/BIN) + internal input-capacitance cancel |
| 0x43 | BioZ Mux Config 3 | A0 | A0 | BIP = EL2B, BIN = EL3B, DRVP = EL1, DRVN = EL4 |
| 0x50 | DC Leads Config | 00 | 10 | Flags a disconnected drive electrode (DRV_OOR, shown as "ELECTRODE OFF?") |
| 0x51 | DC Lead Detect Threshold | | 00 | Default |
| 0x58 | Lead Bias Config | | 07 | 100 MΩ bias on BIP and BIN |
| 0x80, 0x81 | Interrupt Enable 1, 2 | | 00 | Interrupts off (polling) |
| 0x44 | BioZ Mux Config 4 | | read | BIST_R_ERR: factory error of the 600 Ω resistor; R = 600 × (1 + err/512). Your export had 0xEF (−17) → about 580 Ω |

### Per-frequency registers (the sweep)

PLL_CLK = 32,768 × (MDIV + 1); F = PLL_CLK / (KDIV × DAC_OSR);
SR = PLL_CLK / (NDIV × ADC_OSR) (Analog Devices 2021, Table 3).

| Freq | MDIV | KDIV | DAC_OSR | NDIV | ADC_OSR | SR (sps) | 0x17 | 0x18 | 0x20 (running) | 0x24 ★ |
|---|---|---|---|---|---|---|---|---|---|---|
| 5,000 Hz | 624 | 16 | 256 | 1024 | 256 | 78.13 | A9 | 70 | EF | 33 (AHPF 1 kHz) |
| 49,984 Hz (primary) | 780 | 2 | 256 | 1024 | 128 | 195.25 | E3 | 0C | E7 | 53 (AHPF 5 kHz) |
| 99,968 Hz | 780 | 1 | 256 | 1024 | 128 | 195.25 | E1 | 0C | E7 | 53 |
| 199,936 Hz | 780 | 1 | 128 | 1024 | 128 | 195.25 | E1 | 0C | A7 | 53 |

- 0x17 bit 0 is PLL_EN; 0x20 bits 1:0 are Q_EN and I_EN (0x20 is written
  with them off, then they are turned on to start).
- 0x24 low nibble 3 = gain ×10, low-noise INA, demodulator on.
- The three upper frequencies share MDIV 780, so switching between them only
  changes dividers and the PLL does not relock (faster sweep).
- Why a 1 kHz analog high-pass at 5 kHz: a 5 kHz high-pass corner on a 5 kHz
  signal would attenuate the signal itself; 1 kHz still rejects low-frequency
  interference (design choice, from the AHPF options in the register map).
- The 50 kHz frequency streams continuously for breathing and neck fluid. The
  5 kHz / 200 kHz pair gives the extracellular fluid index (see methods).

### Calibration (datasheet pp. 46-47)

For each frequency, with the on-chip resistor (0x41 = A0):
1. **Offset:** drive shorted (DRV_RESET) at minimum current → I_off, Q_off.
2. **In-phase:** Q demodulator clock moved in phase (Q_CLK_PHASE) → both
   channels see the resistor in phase → I and Q gain coefficients.
3. **Quadrature:** I demodulator clock moved 90° (I_CLK_PHASE) → phase
   coefficients.
Coefficients go to the GUI (CAL packets), are saved in flash keyed by a hash of
the settings, and are applied in `gui/processing.py: apply_calibration`.

### Counts to ohms

Z = counts × VREF / (2^19 × gain × 2/π × I_peak) (Analog Devices 2021, p. 38),
with VREF = 1 V, gain = 10, I_peak = 0.5 V / 5,525 Ω = 90.5 µA.

---

## Firmware behaviour

**Modes**

- **Demo:** accelerometer, PPG and BioZ always on; a sweep every "Sweep every"
  seconds.
- **Use:** accelerometer always on. Every *Record every* minutes, BioZ + PPG
  record for *Record for* minutes (default 5 of every 30). Motion above the
  threshold starts recording at once (state "Triggered"). After motion has
  stayed below the threshold for *Quiet before sleep* minutes (default 2), it
  returns to the schedule. Each recording starts with a sweep. CSV rows from a
  triggered recording have `accel_triggered = 1`.

**Motion detector** (`motion.h`, same maths in `processing.motion_rms`):
gravity is tracked with a 2 s low-pass filter and subtracted; the remainder
(movement) is turned into an RMS (root-mean-square, the typical size of the
wiggle) with a 1 s time constant. "Moving" = RMS above the threshold. A
threshold is needed because a still accelerometer still shows a few mg of
noise plus breathing and heartbeat wobble (MMA8452Q noise 99 µg/√Hz in
low-noise mode; NXP 2016).

**Bluetooth:** samples are stamped with the device clock and batched for
*Buffer time* ms, then sent in packets sized to the negotiated MTU. While no
GUI is connected, data is dropped on purpose (short project, no flash
logging); the GUI logs the gap. A status packet goes out every second.

**BioZ streaming rate:** the chip makes 195.25 I/Q pairs per second at
50 kHz; the firmware averages N of them so the output is as close as
possible to the requested sample rate (e.g. RATE 50 → N = 4 → 48.8 Hz, shown on
the Home tab). Averaging also lowers noise by about √N.

---

## GUI setup

Python 3.10 or newer. There are two apps, sharing the same code folder and the
same recordings folder:

| App | Shortcut / launcher | Command | Use it to |
|---|---|---|---|
| **BioZ measurement GUI** | `Open BioZ measurement GUI.bat` | `python run_gui.py` (`--sim` for the simulator, `--folder DIR` for recordings) | Connect, change device settings, watch live data, record |
| **BioZ data app GUI** | `Open BioZ data app GUI.bat` | `python run_data_app.py [FILE.csv]` (`--folder DIR` to list another folder) | Open recordings and run offline processing |

**Shortcuts (Windows):** double-click `gui/Make desktop shortcuts.bat` once.
It creates both desktop shortcuts and deletes the old "NeckBioZ GUI" shortcut.
The launchers find Python (the `gui/.venv`, then `../.venv`, then `python` or
`py` on PATH) and install anything missing from `requirements.txt` on first
start. If an app does not open, use its `(console)` launcher to see the error;
windowless runs also write errors to `gui/gui_error.log`.

**Manual install:**

```
cd Code/ESP32C6_Max30009_Axcel_PPG/gui
python -m pip install -r requirements.txt
python run_gui.py           # or: python run_gui.py --sim
python run_data_app.py      # data app
```

Windows: Bluetooth must be on; no pairing is needed (the GUI scans by name).

Recordings go to the folder chosen on the Home tab (default `recordings/`,
listed in `.gitignore`, so test recordings stay out of the repository). The
data app lists the same folder, newest first.

**Math reference:** `docs/NeckBioZ_math_reference.pdf` lists every
calculation the GUI makes (formula, variables, why, and the source function).
The same formulas open from the thin triangle bar beside each calculated plot.
After changing `equations.py`, rebuild the PDF with `python make_math_pdf.py`
(needs a LaTeX install with `pdflatex`).

**Self-test (no hardware):**

```
python run_gui.py --selftest 120 --shots SOME_FOLDER --folder SOME_FOLDER
```

Runs the simulator for 120 s, simulates a 5 s Bluetooth drop and 3 lost
packets, saves a screenshot of every tab to `SOME_FOLDER` and prints a
`SELFTEST` line. Pass if `gaps >= 2`, `lost = 3` and `sweeps >= 1`.

### Hardware check (`hw_check.py`)

A quick command-line check that every sensor is connected. Close the Arduino
Serial Monitor and the measurement GUI first (they hold the port and the
Bluetooth link), then in `gui/`:

```
python hw_check.py              # serial only
python hw_check.py --ble        # serial, then one Bluetooth STATUS packet
python hw_check.py --port COM3  # skip port auto-detect
python hw_check.py --listen 15  # capture 15 s of boot log (default 10)
```

It finds the ESP32-C6 USB port (Espressif vendor ID 0x303A), resets the board
(same as pressing RST; it never writes firmware), captures the boot log, and
prints a PASS / FAIL table: MMA8452Q found, MAX30102 found (0x57), MAX30009 SPI
part ID (expect 0x42; 0x00 or 0xFF means MISO stuck, usually the TXB0104 or
1.8 V rail), MAX30009 init and PLL lock. With `--ble` it also reports the PPG
LED state and electrode contact (lead-off), which is only tested while BioZ is
running. Exit code 0 = no FAIL. Needs `pyserial` (in `requirements.txt`).

### Tabs

**BioZ measurement GUI.** The top bar (connect, status lights for Bluetooth,
each sensor and electrode contact, readout boxes) and the left sidebar (user
info, SpO2 calibration choice, mode and device settings, Calibrate / Sweep)
stay visible on every tab. Settings boxes always show the value the
**device** is using.

- **Home:** Start / Stop recording (Stop asks for a name), live BioZ
  resistance R and live heart rate.
- **Raw:** accelerometer x/y/z, BioZ I and Q counts, raw PPG red and IR,
  motion RMS. Grey bands = Bluetooth gaps. Pause to zoom freely.
- **Computed:** calibrated R, X, |Z| and phase, breathing rate, sleep
  position; latest sweep (R and −X vs frequency, Nyquist plot, table) and the
  ECW index per sweep.
- **Compensated** (one plot per sub-tab): 1 respiration before/after motion
  cancellation, 2 neck impedance by sleep position with movement excluded,
  3 HR/SpO2 with readings during movement flagged, 4 fluid index,
  5 apnea events with SpO2.
- **Calibration:** experimental neck vs fingertip PPG comparison; saves named
  SpO2 calibrations to `spo2_calibrations.json`, picked in the sidebar.

**BioZ data app GUI.**

- **Offline:** pick a recording from the list (or open any CSV), choose a
  channel and time range, run numbered methods or a pipeline (e.g.
  `3, 7, 14`); estimated run time per method is measured on your PC. Export
  the result to CSV.

### The CSV

One file per recording: `BioZ_<name>_<start time>.csv` in the recordings
folder (`BioZ_recording_<start time>.csv` if no name is given). Recording
starts with **Start recording** on the Home tab. Every
row has the same columns; a row fills only the columns that apply.

| Column | Meaning |
|---|---|
| date | Local date of the sample, `YYYY-MM-DD` (device clock mapped to PC time) |
| time | Local time of the sample, `HH:MM:SS.mmm` (milliseconds) |
| row_type | accel, bioz, sweep, vitals, ppgraw, computed, status, cal, gap, mark, log |
| mode, rec_state | Demo/Use; Demo/Idle/Scheduled/Triggered |
| accel_triggered | 1 while the recording was started by motion (Use mode) |
| ax_mg, ay_mg, az_mg | Acceleration, milli-g |
| motion_rms_mg | Device motion RMS (status and computed rows) |
| hr_bpm, spo2_pct | Preliminary GUI estimates from MAX30102 raw red/IR (vitals rows) |
| ppg_red, ppg_ir | Raw MAX30102 (ppgraw rows, only with `USE_MAX30102_RAW`) |
| bioz_freq_hz | Stimulus frequency |
| bioz_i_counts, bioz_q_counts | Raw I/Q (averaged counts) |
| z_real_ohm, z_imag_ohm, z_mag_ohm, z_phase_deg | Calibrated R, X, |Z|, phase |
| cal_valid | 1 if a valid calibration was applied |
| breath_rate_bpm, breath_source | Breathing rate and whether it came from BioZ or the accelerometer |
| posture, tilt_deg | Sleep position and tilt from upright |
| events_total | Breathing events so far |
| nfv_ml, nfv_change_pct, ecw_index | Neck fluid volume (mL, Gavrilovic Eq. 1), its % change vs. first minute, extracellular fluid index |
| note | Gap description, marks, calibration coefficients, log messages, events |

Excel tip: Excel may hide the milliseconds in the `time` column. Select the
column, Format Cells > Custom, and type `hh:mm:ss.000` to show them.
Recordings made before v1.0.3 have `unix_time, iso_time, device_ms` instead;
the data app's Offline tab reads both formats. The Offline tab's exported result also
uses `date` and `time` columns.

At 50 Hz the file grows by roughly 100 rows/s (about 50 MB per hour).

**Time stamps:** PC time = device clock (ms since boot) / 1000 + offset, written
to the CSV as `date` and `time`. The offset is the
smallest (receive time − device time) over the last 60 status packets. Status
packets are sent the moment they are made, so the smallest value is the one
with the least radio delay; the 1-minute window follows slow clock drift
(design choice).

**Gaps:** a `gap` row is written for (1) a disconnect (from the last sample
before to the first after reconnecting), (2) lost packets while connected
(the 16-bit sequence number jumps), (3) a device restart (device clock jumps
back). Plots break their lines at gaps.

---

## Processing methods (`gui/processing.py`)

Each function's comment explains what, why and the source. Summary:

| Step | Method | Why | Source |
|---|---|---|---|
| Counts → Ω | Datasheet formula | Physical units | Analog Devices 2021 |
| Calibration | Offset, gain, phase per frequency | Removes the chip's own I/Q errors | Analog Devices 2021 pp. 46-47 |
| Even time grid | Linear interpolation; gaps > 1 s left empty | Filters need evenly spaced samples | design choice |
| Filters | Zero-phase Butterworth (second-order sections) | Flat pass band; no time shift between sensors | Butterworth 1930 |
| Breathing signal | 0.1-0.7 Hz band-pass of 50 kHz R (6-42 breaths/min) | Breathing modulates neck impedance | design choice |
| Breathing rate | Peak of Welch spectrum over 30 s; used if the peak is ≥ 3× the band mean | Robust rate estimate with a quality check | Welch 1967 |
| Breathing from accel | Band-pass each axis, combine with PCA | Fallback when BioZ is off; orientation independent | design choice |
| Sleep position | Gravity direction (2 s mean) | Supine vs side matters for positional OSA | design choice |
| Motion cancellation | NLMS adaptive filter, accelerometer as reference | Removes impedance changes explained by movement | Widrow & Hoff 1960; Haykin 2002 |
| Apnea / hypopnea | Amplitude drop ≥ 90 % / ≥ 30 % for ≥ 10 s vs 2-min baseline; hypopnea confirmed by ≥ 3 % SpO2 drop | AASM-style rules applied to an impedance proxy | Berry et al. 2012 |
| Desaturation | SpO2 ≥ 3 % below 2-min max for ≥ 10 s | Oxygen desaturation index | Berry et al. 2012 |
| Neck fluid volume | NFV = (ρ² L⁵ C² / (4π R²))^(1/3), ρ = 47 Ω·cm, R = 50 kHz resistance, L = voltage-electrode spacing, C = neck circumference (both entered on Home); ΔNFV% = ((R_baseline / R)^(2/3) − 1) × 100 | Mainly extracellular neck fluid; model fits a short, wide neck better than a long cylinder | Gavrilovic, Popovic & Yadollahi 2015 (EMBC, doi:10.1109/EMBC.2015.7319758), Eq. 1 |
| ECW index | R_200kHz / R_5kHz | Share of extracellular fluid (rises with fluid shift into the neck) | Cole & Cole 1941; Kyle et al. 2004; White & Bradley 2013 |
| Raw PPG (option) | Ratio of ratios, SpO2 = 110 − 25R | Only for a bare MAX30102 | Webster 1997 |

### Offline methods (numbered)

1 Moving average · 2 Median filter · 3 Hampel outlier filter (Hampel 1974) ·
4 Remove slow drift (moving median) · 5 Butterworth low-pass ·
6 Butterworth high-pass · 7 Band-pass breathing · 8 Band-pass cardiac ·
9 Notch 60 Hz · 10 Savitzky-Golay (Savitzky & Golay 1964) ·
11 Wavelet denoise (Donoho & Johnstone 1994) · 12 Wavelet band extraction ·
13 NLMS motion cancellation · 14 Breathing events (AASM-adapted) ·
15 Welch spectrum (Welch 1967) · 16 Motion RMS · 17 Neck fluid change %.
Each method's purpose is shown in the tab when selected.

---

## Posture axes

The current mapping was changed after the board's physical orientation checks.
It assumes **-x toward the head**, **+z out of the front of the neck**, and
**+y toward the wearer's left** (`BODY_UP_AXIS=(0,-1)`,
`FRONT_AXIS=(2,+1)`, `LEFT_AXIS=(1,+1)` in `gui/processing.py`). This is an
initial mapping inferred from the reported labels, not a substitute for a
controlled six-position calibration. Verify it by recording the raw X/Y/Z
gravity vector in upright, supine, prone, left-side, right-side, and upside-down
positions. If a position is wrong, use the recorded dominant axis and sign to
adjust these three tuples. Keep the board fixed in its final enclosure during
this test.

---

## Limitations

- **BioZ not yet validated on hardware.** Accelerometer and PPG stream from
  the Beetle; the MAX30009 path is wired but its readings have not been
  checked against a known impedance.
- **The simulator's physiology is invented** for testing (made-up apneas,
  impedance values and Cole parameters). Do not report simulator numbers as data.
- **Apnea detection from neck impedance is not validated** against
  polysomnography (the clinical sleep test). AASM rules are defined for airflow
  and effort sensors; here they are applied to a proxy.
- **MAX30102 raw PPG** HR/SpO2 estimates are calculated from rolling waveform windows; quality and neck-site accuracy must be evaluated, so desaturation timing
  is coarse; it is very sensitive to motion.
- **Raw-PPG SpO2** (MAX30102 option) uses an uncalibrated textbook formula; trend only.
- **ECW index:** 5 kHz is not "zero" and 200 kHz is not "infinite" frequency,
  and compartments have different resistivities, so it tracks change, not an
  absolute ratio.
- **Neck fluid change** assumes fixed electrode spacing and fluid resistivity;
  electrode movement looks like fluid change.
- **Clock mapping** has up to a few tens of ms of uncertainty (radio delay).
- **No flash logging on the device:** data during a Bluetooth drop is lost (logged as a gap).

---

## Troubleshooting

| Symptom | Check |
|---|---|
| Serial Monitor empty | Tools > USB CDC On Boot > Enabled; 115200 baud |
| `MAX30009 NOT FOUND` / part ID 0x00 or 0xFF | Run `python hw_check.py`. 1.8 V on J1 pin 3; MCU board ribbon unplugged; SDO through TXB0104 with VCCA = 1.8 V, VCCB = 3.3 V, OE tied to 1.8 V; SCK 23, MOSI 22, MISO 21, CS 7 |
| An app does not open from its shortcut | Use the `(console)` launcher in `gui/` to see the error, or read `gui/gui_error.log` |
| PLL falls back to internal clock | Y1 powered (1.8 V rail); R11 fitted; otherwise it still works with ~±2 % frequency error (internal oscillator) |
| `ELECTRODE OFF?` | Drive electrodes (EL1, EL4) contact; jumper settings |
| GUI can't find device | Bluetooth on; only one GUI connected at a time; device advertising (LED off = waiting) |
| Lines break often | Increase buffer time (fewer, larger packets) or move closer |
| `ModuleNotFoundError: No module named 'PyQt5'` (or numpy, bleak, ...) | The GUI's Python packages aren't installed for the Python you ran. In the `gui` folder: `python -m pip install --user -r requirements.txt`, then `python run_gui.py` |
| XIAO boots into download mode | Unplug D9 (MISO) during reset (strapping pin) |

---

## References

- Analog Devices. (2021). *MAX30009: Low-power, high-performance bioimpedance analog front-end* (datasheet, Rev. 0/1). Local copy: `max30009.pdf`. https://www.analog.com/en/products/max30009.html (product page; exact datasheet revision URL not verified).
- Analog Devices. (2024). *MAX30009 Evaluation Kit* (EV kit user guide and schematic). Local copy: `max30009evkit-evk-rev2.pdf`. URL not verified.
- Berry, R. B., Budhiraja, R., Gottlieb, D. J., et al. (2012). Rules for scoring respiratory events in sleep: Update of the 2007 AASM Manual. *Journal of Clinical Sleep Medicine*, 8(5), 597-619. https://doi.org/10.5664/jcsm.2172
- Butterworth, S. (1930). On the theory of filter amplifiers. *Experimental Wireless and the Wireless Engineer*, 7, 536-541. No DOI.
- Cole, K. S., & Cole, R. H. (1941). Dispersion and absorption in dielectrics I. *Journal of Chemical Physics*, 9(4), 341-351. https://doi.org/10.1063/1.1750906
- Donoho, D. L., & Johnstone, I. M. (1994). Ideal spatial adaptation by wavelet shrinkage. *Biometrika*, 81(3), 425-455. https://doi.org/10.1093/biomet/81.3.425
- Grimnes, S., & Martinsen, Ø. G. (2015). *Bioimpedance and Bioelectricity Basics* (3rd ed.). Academic Press. https://doi.org/10.1016/C2012-0-06951-7 (DOI from memory, not verified).
- Hampel, F. R. (1974). The influence curve and its role in robust estimation. *Journal of the American Statistical Association*, 69(346), 383-393. https://doi.org/10.1080/01621459.1974.10482962
- Haykin, S. (2002). *Adaptive Filter Theory* (4th ed.). Prentice Hall. No DOI.
- Kyle, U. G., Bosaeus, I., De Lorenzo, A. D., et al. (2004). Bioelectrical impedance analysis, part I: Review of principles and methods. *Clinical Nutrition*, 23(5), 1226-1243. https://doi.org/10.1016/j.clnu.2004.06.004
- NXP Semiconductors. (2016). *MMA8452Q 3-axis, 12-bit/8-bit digital accelerometer* (datasheet, Rev. 10). Local copy: `MMA8452Q.pdf`. URL not verified.
- Savitzky, A., & Golay, M. J. E. (1964). Smoothing and differentiation of data by simplified least squares procedures. *Analytical Chemistry*, 36(8), 1627-1639. https://doi.org/10.1021/ac60214a047
- Webster, J. G. (Ed.). (1997). *Design of Pulse Oximeters*. IOP Publishing. No DOI verified.
- Welch, P. D. (1967). The use of fast Fourier transform for the estimation of power spectra. *IEEE Transactions on Audio and Electroacoustics*, 15(2), 70-73. https://doi.org/10.1109/TAU.1967.1161901
- White, L. H., & Bradley, T. D. (2013). Role of nocturnal rostral fluid shift in the pathogenesis of obstructive and central sleep apnoea. *The Journal of Physiology*, 591(5), 1179-1193. https://doi.org/10.1113/jphysiol.2012.245159
- Widrow, B., & Hoff, M. E. (1960). Adaptive switching circuits. *IRE WESCON Convention Record*, Part 4, 96-104. No DOI.

---

## Change log

- **2026-11-29 v1.0.0:** first version. Firmware for Beetle ESP32-C6
  (`ESP32_C6_Demo`) and XIAO ESP32-C3 (`ESP32_C3`); MAX30009 4-frequency sweep
  (5, 50, 100, 200 kHz) with datasheet calibration; MMA8452Q; bare MAX30102 breakout (raw red/IR
  raw option); Demo/Use modes; BLE batching with gap logging; Python GUI with
  Home/Raw/Computed/Compensated/Offline tabs and a simulator. Register changes
  vs. the first table: 0x23 = 01 added; 0x24 per frequency (33 at 5 kHz).
- **2026-11-29 v1.0.1:** verified on Windows. Both sketches compile in the
  Arduino IDE's arduino-cli on core 3.3.4 (C6 59 %, C3 51 % flash) with no
  code changes. GUI self-test passes (`rows=11873 gaps=2 lost=3 sweeps=2`).
  GUI layout fixes from the self-test screenshots: Home motion plot no longer
  squashed (title dropped, minimum heights, smaller log box); Computed sweep
  plot uses fixed 5/10/20/50/100/200 kHz ticks instead of overlapping
  automatic log ticks; sweep table shows all 4 frequencies without scrolling.
  Added `.gitignore` (recordings/, Python caches) and the self-test command.
- **2026-11-29 v1.0.2:** GUI: the Home Bluetooth tile now updates on its own
  (Connected / Disconnected, or "no sensor data received yet") instead of
  waiting for sensor data, so it works with a board that has no sensors
  attached. Empty trend plots show the current clock time instead of 19:00:00.
- **2026-11-29 v1.0.3:** recording CSV time is now two columns, `date`
  (YYYY-MM-DD) and `time` (HH:MM:SS.mmm, local), replacing `unix_time`,
  `iso_time` and `device_ms`. The Offline tab reads new and old files, and its
  exported result and events files use date and time too.
- **2026-11-29 v1.0.4:** GUI: after a device restart, "Device restarted" was
  logged again for every packet (about once a second) until the new clock
  caught up with the old one, and each of those reset the clock sync. Now a
  restart is detected and logged once.
- **2026-11-29 v1.0.5:** README: step-by-step Quick start for the Beetle
  ESP32-C6 (wire, upload, Serial Monitor check, GUI commands, connect) and a
  single pin map table for every device.
- **2026-11-29 v1.0.6:** Docs: neutral wording (XIAO ESP32-C3 described as a
  bench-test build; generic `<repo>` path in the Quick start).
- **2026-12-02 v1.1.0:** GUI split into two apps: **BioZ measurement GUI**
  (`run_gui.py`; tabs Home, Raw, Computed, Compensated, Calibration; top bar
  and settings sidebar) and **BioZ data app GUI** (`run_data_app.py`; Offline
  tab). `Make desktop shortcuts.bat` creates both shortcuts. The old Math tab
  became per-plot formula windows and `docs/NeckBioZ_math_reference.pdf`.
  Added `hw_check.py`. Recording is started from the Home tab and named on
  Stop. Hardware: MH-ET LIVE MAX30102 PPG (`USE_MAX30102_RAW`); BioZ on SPI
  (SCK 23, MOSI 22, MISO 21 through the TXB0104 with VCCA 1.8 V, VCCB 3.3 V,
  OE tied to 1.8 V; CS 7). Removed the old launcher aliases
  (`Make desktop shortcut.bat`, `Open NeckBioZ GUI*.bat`). README updated to match.
