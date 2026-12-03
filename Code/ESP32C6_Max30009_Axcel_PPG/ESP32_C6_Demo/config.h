// =============================================================================
//  config.h  -  every setting you are likely to change lives in this file
// =============================================================================
//
//  Neck-worn obstructive sleep apnea (OSA) screening wearable
//  ECE 4781 final project
//
//  Hardware
//    DFRobot Beetle ESP32-C6 (DFR1117)       microcontroller + Bluetooth LE
//    MMA8452Q breakout                       3-axis accelerometer   (I2C)
//    DFRobot SEN0344 (MAX30102 + MCU)        heart rate + SpO2      (I2C)
//    MAX30009EVKIT# sensor board             bioimpedance (BioZ)    (SPI)
//
//  Full wiring tables are in README.md (section "Wiring").
//
//  Settings marked [HOME] can also be changed live from the Python GUI's Home
//  tab. The values here are only the power-on defaults; whatever the GUI last
//  sent is saved in flash and survives a reboot.
// =============================================================================
#pragma once
#include <Arduino.h>

#define FW_VERSION   "1.0.0"
#define DEVICE_NAME  "NeckBioZ"          // Bluetooth name the GUI searches for

#include "board_pins.h"   // all pin numbers

#define I2C_HZ         400000UL   // both I2C sensors support 400 kHz fast mode

// ---------------------------------------------------------------------------
//  Sensor on/off switches (1 = on, 0 = off)
// ---------------------------------------------------------------------------
#define ENABLE_ACCEL   1
#define ENABLE_PPG     1
#define ENABLE_BIOZ    1     // set to 0 to run without the MAX30009 board attached

// PPG sensor choice. Both boards live at I2C address 0x57, so only ONE can be
// on the bus at a time.
//   Commented out (default): DFRobot SEN0344. Its own processor reports finished
//                            heart rate and SpO2 about every 4 s. No raw waveform.
//   Uncommented:             bare MAX30102 breakout. Streams the raw red and
//                            infrared light waveform; the GUI computes HR/SpO2.
#define USE_MAX30102_RAW      // on: your build uses the bare MAX30102 (raw red/IR to the GUI)

// ---------------------------------------------------------------------------
//  [HOME] Power-on defaults for the GUI-adjustable settings
// ---------------------------------------------------------------------------
#define DEFAULT_MODE            0      // 0 = Demo (everything always on), 1 = Use
#define DEFAULT_BUFFER_MS       500    // batch length before a BLE send (50 - 10000 ms)
#define DEFAULT_SAMPLE_HZ       50     // accel rate and BioZ output rate (1 - 200 Hz)
#define DEFAULT_MOTION_THR_MG   25     // motion threshold in milli-g (higher = less sensitive)

// Use-mode schedule (also [HOME], in the "Use-mode schedule" box)
#define DEFAULT_USE_PERIOD_MIN  30     // a scheduled recording starts every N minutes
#define DEFAULT_USE_RECORD_MIN  5      // each scheduled recording lasts N minutes
#define DEFAULT_USE_QUIET_MIN   2      // after a motion trigger, go back to the schedule
                                       // once motion stays below threshold this long
#define DEFAULT_SWEEP_PERIOD_S  60     // multi-frequency sweep every N s while BioZ runs

// ---------------------------------------------------------------------------
//  Motion detector
// ---------------------------------------------------------------------------
// Gravity is removed with a slow low-pass "tracker" so only movement remains.
// The remaining (dynamic) acceleration is turned into a running RMS
// (root-mean-square: the typical size of the wiggle) over about 1 second.
#define MOTION_GRAVITY_TAU_S    2.0f   // gravity tracker time constant
#define MOTION_RMS_TAU_S        1.0f   // RMS averaging time constant

// ---------------------------------------------------------------------------
//  PPG
// ---------------------------------------------------------------------------
#define PPG_I2C_ADDR            0x57
#define PPG_POLL_MS             1000   // SEN0344 updates its numbers about every 4 s
#define MAX30102_SAMPLE_HZ      100    // raw MAX30102 rate (only with USE_MAX30102_RAW)
#define MAX30102_LED_PA         0x30   // LED current = value x 0.2 mA (0x30 = 9.6 mA)

// ---------------------------------------------------------------------------
//  BioZ (MAX30009) - see README "MAX30009 register settings" for the reasoning
// ---------------------------------------------------------------------------
#define BIOZ_SPI_HZ             200000UL   // 200 kHz. The SDO path through the TXB0104 on the
                                           // breadboard gave 23-50 % bad reads at 1-4 MHz and ~0.1 %
                                           // at 150-250 kHz (SPITEST, 2026-12-02). Chip allows 24 MHz.

// Stimulus current. IDRV range 2 (5.525 kOhm) + VDRV magnitude 3 (500 mVpk)
//   = 90.5 uA peak = 64 uA rms (datasheet BIOZ_IDRV_RGE table).
// Datasheet Table 10 allows up to 1280 uA above 16.384 kHz and 256 uA above
// 2.048 kHz, so 64 uA is far inside the limit at every frequency used below.
#define BIOZ_IDRV_RGE           2
#define BIOZ_VDRV_MAG           3
#define BIOZ_GAIN_CODE          3          // 0:x1 1:x2 2:x5 3:x10 receive gain
#define BIOZ_GAIN_VV            10.0f      // must match BIOZ_GAIN_CODE
#define BIOZ_IPK_A              (0.500f / 5525.0f)   // 90.50e-6 A peak drive current
#define BIOZ_VREF_V             1.0f       // ADC reference (datasheet typical)

// Timing for settling and averaging
#define BIOZ_SETTLE_MS          700        // data discarded after every reconfigure
#define BIOZ_SWEEP_AVG_MS       1500       // averaging time for each sweep point
#define BIOZ_CAL_AVG_MS         2000       // averaging time for each calibration step
#define BIOZ_PLL_TIMEOUT_MS     50         // datasheet PLL lock time is 2-5 ms

// On-chip calibration resistor: BMUX_RSEL 0x2 = 600 Ohm nominal. The factory
// measured error is read from register 0x44 at start-up and applied:
//   R_actual = 600 x (1 + BIST_R_ERR / 512)        (datasheet register 0x44)
#define BIOZ_BIST_RSEL          2
#define BIOZ_BIST_NOMINAL_OHM   600.0f

// Frequency table. Every row comes from datasheet Table 3 (REF_CLK = 32.768 kHz).
//   PLL_CLK  = 32768 x (MDIV + 1)              must be 14 - 28 MHz
//   F_BIOZ   = PLL_CLK / (KDIV x DAC_OSR)      stimulus frequency
//   SR_BIOZ  = PLL_CLK / (NDIV x ADC_OSR)      I/Q sample rate
//   ADC_CLK  = PLL_CLK / NDIV                  must be 16 - 36.375 kHz
// Codes: KDIV 0:/1 1:/2 2:/4 3:/8 4:/16 ...   NDIV 0:/512 1:/1024
//        DAC_OSR 0:32 1:64 2:128 3:256          ADC_OSR 3:64 4:128 5:256 6:512 7:1024
//        AHPF (analog high-pass corner) 3:1 kHz 5:5 kHz
struct BiozFreqRow {
  uint16_t mdiv;      // MDIV (M - 1)
  uint8_t  kdivCode;
  uint8_t  ndivCode;
  uint8_t  dacOsrCode;
  uint8_t  adcOsrCode;
  uint8_t  ahpfCode;
};

// Index:          MDIV KDIV NDIV DAC ADC AHPF       F_BIOZ      SR_BIOZ
static const BiozFreqRow BIOZ_FREQS[] = {
  /* 0 */ {  624,  4,   1,   3,  5,  3 },   //   5,000 Hz    78.13 sps
  /* 1 */ {  780,  1,   1,   3,  4,  5 },   //  49,984 Hz   195.25 sps
  /* 2 */ {  780,  0,   1,   3,  4,  5 },   //  99,968 Hz   195.25 sps
  /* 3 */ {  780,  0,   1,   2,  4,  5 },   // 199,936 Hz   195.25 sps
};
#define BIOZ_NUM_FREQS          (sizeof(BIOZ_FREQS) / sizeof(BIOZ_FREQS[0]))
#define BIOZ_PRIMARY_FREQ       1          // 50 kHz: the continuous respiration / NFV channel
