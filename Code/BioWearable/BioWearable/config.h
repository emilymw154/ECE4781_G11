// =============================================================================
//  config.h  -  every setting you are likely to change lives in this one file
// =============================================================================
//
//  WIRING (Beetle ESP32-C6, DFR1117)
//  ---------------------------------------------------------------------------
//  I2C bus, shared by both sensors (3.3 V logic, no level shifter needed)
//    Beetle 3V3      ->  MMA8452 3.3V/VCC   and  SEN0344 VCC (3V3)
//    Beetle GND      ->  MMA8452 GND        and  SEN0344 GND
//    Beetle 19 (SDA) ->  MMA8452 SDA        and  SEN0344 SDA
//    Beetle 20 (SCL) ->  MMA8452 SCL        and  SEN0344 SCL
//    MMA8452 I1, I2  ->  not connected (interrupt outputs, unused: we poll)
//    SEN0344 INT     ->  not connected
//
//  SPI bus to the MAX30009 (1.8 V chip) - ONLY through the TXB0104 shifter
//    Beetle 3V3      ->  TXB0104 high-side supply (VCCB)  + 1.8 V LDO input
//    1.8 V LDO out   ->  TXB0104 low-side supply (VCCA)   + MAX30009 AVDD/DVDD
//    Beetle 23 (SCK) ->  TXB B1 ... A1  ->  MAX30009 SCLK
//    Beetle 22 (MOSI)->  TXB B2 ... A2  ->  MAX30009 SDI
//    Beetle 21 (MISO)<-  TXB B3 ... A3  <-  MAX30009 SDO
//    Beetle 7  (CS)  ->  TXB B4 ... A4  ->  MAX30009 CSB
//    MAX30009 TRIG   ->  GND            MAX30009 INT, FCLK -> not connected
//
#pragma once

// ---------- Feature switches (1 = on, 0 = off) -------------------------------
#define ENABLE_ACCEL   1      // MMA8452Q accelerometer
#define ENABLE_PPG     1      // DFRobot SEN0344 V2.0 heart-rate / SpO2 board
#define ENABLE_BIOZ    0      // MAX30009 - set to 1 once the BioZ board is wired

// ---------- Wi-Fi ------------------------------------------------------------
// Leave WIFI_SSID empty and the Beetle creates its own network (AP_SSID below);
// join it from a phone/laptop and open http://192.168.4.1
// Fill WIFI_SSID / WIFI_PASS in to join your home network instead; the address
// to open is then printed on the Serial Monitor.
#define WIFI_SSID      ""
#define WIFI_PASS      ""
#define AP_SSID        "BioWearable"
#define AP_PASS        "biowear123"          // 8 characters minimum

// ---------- Pins (GPIO numbers printed on the Beetle) ------------------------
#define PIN_I2C_SDA    19
#define PIN_I2C_SCL    20
#define PIN_SPI_SCK    23
#define PIN_SPI_MISO   21
#define PIN_SPI_MOSI   22
#define PIN_BIOZ_CS    7
#define PIN_LED        15                    // on-board LED

// ---------- Accelerometer ----------------------------------------------------
#define ACCEL_HZ       25                    // samples per second sent to the graph

// ---------- PPG (SEN0344) ----------------------------------------------------
#define PPG_I2C_ADDR   0x57
#define PPG_POLL_MS    1000                  // the board itself updates every 4 s
#define VITALS_AVG_S   60                    // averaging window for HR and SpO2

// ---------- BioZ (MAX30009) --------------------------------------------------
// Stimulus frequency and sample rate. With the internal 32.768 kHz clock:
//   PLL clock  = 32768 x (BIOZ_MDIV + 1)
//   stimulus   = PLL clock / (K divider x DAC oversampling)
//   raw rate   = PLL clock / (N divider x ADC oversampling)
// The defaults give 49,984 Hz stimulus (the usual "50 kHz" BIA frequency) and
// 97.6 raw samples per second. Other valid combinations: datasheet Table 3.
#define BIOZ_MDIV          780               // M = 781
#define BIOZ_KDIV_CODE     1                 // 0:/1  1:/2  2:/4  3:/8 ...
#define BIOZ_NDIV_CODE     1                 // 0:/512  1:/1024
#define BIOZ_DAC_OSR_CODE  3                 // 0:32  1:64  2:128  3:256
#define BIOZ_ADC_OSR_CODE  5                 // 3:64  4:128  5:256

// Stimulus current = range + magnitude (datasheet BIOZ_IDRV_RGE table).
//   range 2, mag 0..3  ->  6.4 / 12.8 / 32 / 64 uA rms
//   range 3, mag 0..3  ->  128 / 256 / 640 / 1280 uA rms
#define BIOZ_IDRV_RANGE    2
#define BIOZ_VDRV_MAG      3                 // default: 64 uA rms

#define BIOZ_GAIN_CODE     3                 // 0:x1  1:x2  2:x5  3:x10
#define BIOZ_AHPF_CODE     5                 // analog high-pass: 3:1k 4:2k 5:5k Hz
#define BIOZ_EXT_CAP       1                 // 1 = 47 nF fitted between DRVXC-DRVSJ

#define BIOZ_AVG           8                 // raw samples averaged per graph point
#define BIOZ_SETTLE_MS     500               // data thrown away after switching on
#define BIOZ_RCAL_OHMS     680.0f            // calibration resistor on CAL1..CAL4
#define BIOZ_SPI_HZ        1000000           // keep modest on a breadboard

// Timed readings (the future "every 30 minutes"). 0 = manual button only.
#define BIOZ_AUTO_PERIOD_MIN   0             // e.g. 30
#define BIOZ_AUTO_DURATION_S   30            // length of each automatic reading

// ---------- Breathing-rate estimator ----------------------------------------
#define RESP_MIN_BPM       5                 // slower / faster than this is ignored
#define RESP_MAX_BPM       40
