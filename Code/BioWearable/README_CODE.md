# BioWearable

A wearable vitals prototype built on the DFRobot Beetle ESP32-C6. It reads three sensors and shows live graphs and averaged vitals on a web page served by the board itself, so no app install is needed.

| Sensor | What it measures | Bus | Status |
|---|---|---|---|
| MMA8452Q | 3-axis acceleration (movement, breathing tilt) | I2C | Working |
| DFRobot Fermion MAX30102 V2.0 (SEN0344) | Heart rate and SpO2 | I2C | Working |
| MAX30009 | Bioimpedance (BioZ), 4-electrode | SPI, through a level shifter | Code staged, switched off until the board is built |

---

## 1. Wiring

### Now: accelerometer and pulse sensor (I2C, all 3.3 V)

Both sensors share the same two I2C wires. Each chip has its own address, so they don't conflict.

| Beetle pin | MMA8452 | SEN0344 PPG |
|---|---|---|
| 3V3 | 3.3V / VCC | VCC |
| GND | GND | GND |
| 19 (SDA) | SDA | SDA |
| 20 (SCL) | SCL | SCL |
| not connected | I1, I2 | INT |

- **I2C addresses:** the PPG board is at 0x57. The MMA8452 is at 0x1D or 0x1C depending on its SA0 jumper, and the code tries both.
- **I1, I2 and INT** are interrupt outputs (pins a chip pulses when new data is ready). The code polls the sensors instead, so leave them unconnected.
- **Check the pin labels** printed on your Beetle against this table before powering up.

### Later: MAX30009 BioZ board (SPI, through the TXB0104)

The MAX30009 runs at 1.8 V and its pins must never see more than 2.2 V. The ESP32 runs at 3.3 V, so every SPI line goes through the Adafruit TXB0104 level shifter (a translator chip powered from both voltages).

| Beetle pin | TXB0104 | MAX30009 |
|---|---|---|
| 23 (SCK) | B1 → A1 | SCLK |
| 22 (MOSI) | B2 → A2 | SDI |
| 21 (MISO) | B3 ← A3 | SDO |
| 7 (CS) | B4 → A4 | CSB |
| 3V3 | VCCB, and the 1.8 V LDO input | |
| | VCCA, from the 1.8 V LDO output | AVDD, DVDD |
| GND | GND | AGND, DGND, TRIG |

- **High side (B, VCCB)** connects to the ESP32 at 3.3 V. **Low side (A, VCCA)** connects to the MAX30009 at 1.8 V.
- **OE** (output enable) on the TXB0104 must be high or its outputs stay off. Check whether the breakout pulls it up; if not, tie it to VCCA.
- **INT and FCLK** on the MAX30009 stay unconnected. The code polls the chip over SPI.
- **Use SPI, not I2C,** with the TXB0104. Its automatic direction sensing doesn't work well with I2C pull-up resistors.
- **Keep jumper wires short.** The TXB0104 has weak outputs.
- Pin 7 for chip-select is an arbitrary choice; change `PIN_BIOZ_CS` in `config.h` if you need it elsewhere.

### MAX30009 electrode circuit (per board)

| Location | Part |
|---|---|
| EL1, EL4 (drive electrodes) | 47 nF in series |
| DRVXC to DRVSJ | 47 nF (C<sub>EXT</sub>, blocks DC from the body) |
| EL2B, EL3B (sense electrodes) | ≥ 66 kΩ, 0.1 %, matched pair (66.5 kΩ or 68.1 kΩ) |
| AVDD, DVDD | 0.1 µF + 10 µF each |
| VREF | 1 µF to AGND |
| CAL1–CAL4 | 680 Ω, 0.05 % calibration resistor (see below) |
| 1.8 V LDO (TCR2LF18) | 1 µF on input, 1 µF on output |

- **Why ≥ 66 kΩ on the sense electrodes:** the datasheet requires enough series resistance to keep fault current at or below 50 µA if an electrode pin shorts to the highest voltage on the board. With 3.3 V on the board, $3.3\,\text{V} / 50\,\mu\text{A} = 66\,\text{k}\Omega$.
- **Calibration resistor wiring** is a four-wire (Kelvin) connection, where separate traces carry current and sense voltage so trace resistance drops out. One end of the resistor goes to CAL1 and CAL2, the other to CAL3 and CAL4, each pin with its own trace to the pad.
- **The MAX30009 is a 0.4 mm-pitch WLP** (bare-die ball grid). It can't go on a breadboard or be hand-soldered; it needs a small custom PCB, a solder-paste stencil and reflow.

---

## 2. Uploading the code

1. Keep the folder named `BioWearable` and open `BioWearable.ino` in the Arduino IDE. Each file opens as a tab.
2. **Boards Manager:** install "esp32 by Espressif Systems", then select the DFRobot Beetle ESP32-C6 board. If it isn't listed, use "ESP32C6 Dev Module".
3. **Tools → USB CDC On Boot → Enabled,** so status messages reach the Serial Monitor over USB-C.
4. **Library Manager:** install `DFRobot_BloodOxygen_S`.
5. Plug in over USB-C and upload.
6. Open the Serial Monitor at **115200 baud**. It prints which sensors were found and the dashboard address.

## 3. Opening the dashboard

- **Default (the Beetle makes its own network):** on your phone or laptop, join Wi-Fi `BioWearable` with password `biowear123`, then open `http://192.168.4.1`.
- **Home Wi-Fi instead:** fill in `WIFI_SSID` and `WIFI_PASS` in `config.h`. The address to open is printed on the Serial Monitor.

### What it shows

**Graphs**
- Accelerometer X, Y, Z in g (last ~10 seconds).
- Heart rate and SpO2 trend (last 2 minutes).
- BioZ impedance magnitude |Z| in ohms, with **Start/Stop** and **Calibrate** buttons.

**Averages**
- Heart rate: 60-second average and current reading.
- SpO2: 60-second average and current reading.
- Breathing rate, and which signal it came from.
- BioZ: mean impedance, phase (the timing shift between drive current and sensed voltage), stimulus frequency and reading length.

Status chips at the top show whether each sensor was found and whether the page is connected.

---

## 4. Turning on BioZ

1. Build and wire the MAX30009 board (section 1).
2. In `config.h`, set `ENABLE_BIOZ` to `1` and upload again.
3. The Serial Monitor should print `BioZ MAX30009: found` and the stimulus frequency.
4. On the dashboard, press **Calibrate** once (it measures the 680 Ω resistor for about 2 seconds and rescales all later readings), then **Start BioZ**.

### Timed readings
Set `BIOZ_AUTO_PERIOD_MIN` to `30` in `config.h` to take a reading every 30 minutes. Each reading lasts `BIOZ_AUTO_DURATION_S` seconds (default 30). Leave it at `0` for the manual button only.

---

## 5. Settings (`config.h`)

Every setting you're likely to change is in `config.h`.

| Setting | Default | What it does |
|---|---|---|
| `ENABLE_ACCEL` / `ENABLE_PPG` / `ENABLE_BIOZ` | 1 / 1 / 0 | Turns each sensor's code on or off |
| `WIFI_SSID`, `WIFI_PASS` | empty | Join a home network instead of making one |
| `AP_SSID`, `AP_PASS` | BioWearable / biowear123 | The Beetle's own network (password ≥ 8 characters) |
| `PIN_*` | see section 1 | GPIO numbers for I2C, SPI, CS and LED |
| `ACCEL_HZ` | 25 | Accelerometer samples per second |
| `VITALS_AVG_S` | 60 | Averaging window for heart rate and SpO2, in seconds |
| `BIOZ_MDIV`, `BIOZ_KDIV_CODE`, `BIOZ_NDIV_CODE`, `BIOZ_DAC_OSR_CODE`, `BIOZ_ADC_OSR_CODE` | 49,984 Hz stimulus, 97.6 raw samples/s | BioZ timing. Valid combinations are in the datasheet's Table 3 |
| `BIOZ_IDRV_RANGE`, `BIOZ_VDRV_MAG` | 2, 3 | Stimulus current, default 64 µA rms (table in `config.h`) |
| `BIOZ_GAIN_CODE` | 3 | Receive gain, default ×10 |
| `BIOZ_AVG` | 8 | Raw samples averaged per graph point (~12 points/s) |
| `BIOZ_RCAL_OHMS` | 680 | Value of your calibration resistor |
| `BIOZ_AUTO_PERIOD_MIN`, `BIOZ_AUTO_DURATION_S` | 0, 30 | Timed readings |
| `RESP_MIN_BPM`, `RESP_MAX_BPM` | 5, 40 | Breathing rates outside this range are ignored |

The BioZ timing formulas, with the internal 32.768 kHz clock:

$$f_{PLL} = 32768 \times (\text{MDIV} + 1)$$

$$f_{stimulus} = \frac{f_{PLL}}{K \times \text{DAC OSR}} \qquad f_{sample} = \frac{f_{PLL}}{N \times \text{ADC OSR}}$$

---

## 6. Files

| File | Purpose |
|---|---|
| `BioWearable.ino` | Main sketch: start-up, timing loop, BioZ on/off |
| `config.h` | Pins, Wi-Fi, rates and feature switches. **Edit this one.** |
| `accel_mma8452.h` | MMA8452Q driver (no library needed) |
| `ppg_sen0344.h` | Wrapper for the DFRobot pulse board |
| `bioz_max30009.h` | MAX30009 driver: setup, FIFO reading, ohms conversion, calibration |
| `resp_rate.h` | Breathing-rate estimator |
| `app_state.h` | Data shared between sensors and the web page |
| `web_server.h` | Wi-Fi and the web addresses (`/`, `/data`, `/bioz`) |
| `dashboard_page.h` | The dashboard page (HTML, CSS, JavaScript) |

---

## 7. Known limitations

- **No raw PPG waveform.** The SEN0344 V2.0 has its own processor that runs the heart-rate and SpO2 algorithm and reports finished numbers about every 4 seconds. The library can't read the raw light signal, so the dashboard graphs a trend instead of a beat-by-beat pulse curve. A raw MAX30102 breakout would be needed for a true PPG waveform.
- **Breathing rate is a rough estimate.** Without a raw PPG, it comes from the accelerometer's slow tilt with each breath, so it only works with the sensor on the neck or chest and the wearer still. While BioZ is running, it switches to the impedance signal, which is better.
- **The MAX30009 driver is untested on hardware.** It was written from the datasheet's register map and checked against a simulated chip. Expect to adjust it on first contact with real silicon.
- **Calibration is simplified.** It corrects magnitude and phase with one scale factor and one offset, not the datasheet's full I/Q (in-phase and quadrature) procedure.
- **Not compiled on the real toolchain yet.** The code built cleanly on a desktop compiler with stand-in Arduino headers; the first Arduino IDE build for the ESP32-C6 is the real test.

---

## 8. Parts list (2 boards)

| Part | Digi-Key # | Qty |
|---|---|---|
| MAX30009ENA+T bioimpedance AFE | 175-MAX30009ENA+TCT-ND | 2 |
| 47 nF 50 V X7R 0603 (Murata GCM188R71H473KA55D) | 490-4934-1-ND | 10 |
| 40.2 kΩ 0.1 % 0603 (YAGEO AT0603BRD0740K2L), superseded by ≥ 66 kΩ | 13-AT0603BRD0740K2LCT-ND | 10 |
| ≥ 66 kΩ 0.1 % 0603, sense electrodes | — | 10 |
| 10 µF 6.3 V X5R 0603 (Cal-Chip GMC10X5R106K6R3NT) | 4713-GMC10X5R106K6R3NTCT-ND | 10 |
| 0.1 µF 50 V X7R 0603 (Murata GCM188R71H104KA57J) | 490-8020-1-ND | 10 |
| 1 µF 25 V X5R 0603 (Cal-Chip GMC10X5R105K25NT) | 4713-GMC10X5R105K25NTCT-ND | 10 |
| 1.8 V 200 mA LDO (Toshiba TCR2LF18,LM(CT) | TCR2LF18LM(CTCT-ND | 10 |
| 680 Ω 0.05 % 0603 calibration resistor (Susumu RG1608N-681-W-T1) | RG16N680WCT-ND | 5 |
| Adafruit TXB0104 level-shifter breakout (#1875) | 1528-1033-ND | 1–2 |
| DFRobot Beetle ESP32-C6 (DFR1117) | DFRobot | 2 |
| DFRobot Fermion MAX30102 V2.0 (SEN0344) | DFRobot | — |
| MMA8452Q accelerometer breakout | — | — |

Also needed: a PCB and stencil for the MAX30009, solder paste and a reflow method, header pins, and electrodes with lead wires.
