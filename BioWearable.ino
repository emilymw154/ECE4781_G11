// =============================================================================
//  BioWearable  -  Beetle ESP32-C6 + MMA8452Q + SEN0344 (PPG) + MAX30009 (BioZ)
//
//  Shows live graphs and averaged vitals on a web page served by the board.
//
//  Files (each opens as a tab in the Arduino IDE):
//    config.h           pins, Wi-Fi, rates, feature switches   <- edit this one
//    accel_mma8452.h    accelerometer driver
//    ppg_sen0344.h      heart-rate / SpO2 board (DFRobot SEN0344 V2.0)
//    ppg_max30102.h     alternative: bare MAX30102 for raw red / IR waveforms
//    bioz_max30009.h    bioimpedance front-end
//    resp_rate.h        breathing-rate estimator
//    app_state.h        data shared between sensors and web page
//    web_server.h       Wi-Fi and the data addresses
//    dashboard_page.h   the web page itself
//
//  Arduino IDE: Board "DFRobot Beetle ESP32-C6", USB CDC On Boot "Enabled".
//  Libraries: SEN0344 mode needs DFRobot_BloodOxygen_S and DFRobot_RTU;
//             bare-MAX30102 mode needs none; BLE needs NimBLE-Arduino 2.x.
// =============================================================================
#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include "config.h"
#include "app_state.h"
#include "resp_rate.h"
#include "accel_mma8452.h"
// ---- Which PPG hardware is connected? ---------------------------------------
//  0 = DFRobot SEN0344 "Heart Rate & Oximeter Sensor V2.0". It has its own
//      processor, so it only gives heart rate + SpO2 (no raw red/IR waveform).
//  1 = a bare MAX30102 / MAX30101 breakout -> raw red/IR waveforms.
#ifndef PPG_RAW_MAX30102
#define PPG_RAW_MAX30102 0
#endif
#if PPG_RAW_MAX30102
#include "ppg_max30102.h"
#else
#include "ppg_sen0344.h"
#endif
#include "bioz_max30009.h"
#include "web_server.h"
#include "ble_stream.h"

// Feature switches for the live monitor (biowearable_monitor.py)
#ifndef ENABLE_BLE
#define ENABLE_BLE 1            // 1 = stream over Bluetooth LE
#endif
#ifndef STREAM_SERIAL
#define STREAM_SERIAL 0         // 1 = ALSO stream text over USB (python ... --serial)
#endif
#ifndef ENABLE_WIFI_DASHBOARD
#define ENABLE_WIFI_DASHBOARD 0 // 1 = old web dashboard; shares the radio with BLE
#endif

// ---- The parts ---------------------------------------------------------------
AppState  app;
Mma8452   accel;
#if PPG_RAW_MAX30102
Max30102  ppg;
#else
PpgSensor ppg;
#endif
Max30009  bioz;
Dashboard dashboard;
BleStream ble;

RespRate respAccel[3];                 // one estimator per accelerometer axis
RespRate respBioz;                     // and one for the impedance signal
RollingAvg<VITALS_AVG_S> hrHistory;    // one slot per second
RollingAvg<VITALS_AVG_S> spo2History;

// ---- Small helper: "is it time yet?" ------------------------------------------
struct Every {
  uint32_t periodMs, last = 0;
  explicit Every(uint32_t p) : periodMs(p) {}
  bool due(uint32_t now) {
    if (now - last < periodMs) return false;
    last = now;
    return true;
  }
};
Every accelTimer(1000 / ACCEL_HZ);
#if PPG_RAW_MAX30102
Every ppgTimer(10);                    // drain the MAX30102 FIFO often
#else
Every ppgTimer(PPG_POLL_MS);           // SEN0344 updates every few seconds
#endif
Every vitalsTimer(1000);
Every biozTimer(40);
Every bleTimer(50);                    // send collected samples over BLE

// ---- BioZ on / off --------------------------------------------------------------
// Called by the dashboard button and by the automatic timer.
bool setBioz(bool on) {
  if (!app.biozOk) return false;
  if (on == app.biozOn) return true;
  if (on) {
    if (!bioz.start()) return false;
    app.biozSumMag = app.biozSumPhase = 0;
    app.biozPoints = 0;
    app.biozStartedMs = millis();
    respBioz.reset();
    if (!bioz.pllLocked()) Serial.println("BioZ: warning, PLL lock not reported");
  } else {
    bioz.stop();
  }
  app.biozOn = on;
  Serial.printf("BioZ %s\n", on ? "started" : "stopped");
  return true;
}

bool calibrateBioz() {
  if (!app.biozOk || app.biozOn) return false;
  const bool ok = bioz.calibrate();
  Serial.printf("BioZ calibration %s, scale %.4f\n", ok ? "done" : "failed", bioz.calScale());
  return ok;
}

float biozCalScale() { return bioz.calScale(); }

// Called by the BioZ driver for every averaged impedance point.
void onBiozPoint(float magnitudeOhms, float phaseDeg) {
  app.bioz.push({magnitudeOhms, phaseDeg});
  app.biozSumMag += magnitudeOhms;
  app.biozSumPhase += phaseDeg;
  app.biozPoints++;
  respBioz.update(magnitudeOhms, millis());
}

// ---- Periodic jobs --------------------------------------------------------------
void readAccel(uint32_t now) {
  float x, y, z;
  if (!accel.read(x, y, z)) return;
  app.accel.push({(int16_t)lroundf(x * 1000), (int16_t)lroundf(y * 1000), (int16_t)lroundf(z * 1000)});
  respAccel[0].update(x, now);
  respAccel[1].update(y, now);
  respAccel[2].update(z, now);
#if ENABLE_BLE
  ble.pushAccel(now, (int16_t)lroundf(x * 1000), (int16_t)lroundf(y * 1000), (int16_t)lroundf(z * 1000));
#endif
#if STREAM_SERIAL
  Serial.printf("A,%lu,%d,%d,%d\n", (unsigned long)now,
                (int)lroundf(x * 1000), (int)lroundf(y * 1000), (int)lroundf(z * 1000));
#endif
}

#if PPG_RAW_MAX30102
// Drain the MAX30102 FIFO and stream every raw red/IR sample.
// (app.heartRate / app.spo2 are not updated in this mode.)
void readPpg(uint32_t now) {
  Max30102::Sample s[32];
  const uint8_t n = ppg.readFifo(s, 32);
  const uint32_t period = 1000 / Max30102::SAMPLE_HZ;
  for (uint8_t i = 0; i < n; i++) {
    // samples in one batch were taken period ms apart; back-date them
    const uint32_t t = now - (uint32_t)(n - 1 - i) * period;
#if ENABLE_BLE
    ble.pushPpg(t, s[i].red, s[i].ir);
#endif
#if STREAM_SERIAL
    Serial.printf("R,%lu,%lu,%lu\n", (unsigned long)t,
                  (unsigned long)s[i].red, (unsigned long)s[i].ir);
#endif
  }
}
#else
// SEN0344: the module computes heart rate and SpO2 itself.
void readPpg(uint32_t now) {
  ppg.read(app.heartRate, app.spo2);
#if ENABLE_BLE
  ble.pushVitals(now, (float)app.heartRate, (float)app.spo2);
#endif
#if STREAM_SERIAL
  Serial.printf("P,%lu,%.0f,%.0f\n", (unsigned long)now,
                (float)app.heartRate, (float)app.spo2);
#endif
}
#endif

// Once a second: refresh the averages and pick the breathing-rate source.
void updateVitals(uint32_t now) {
  hrHistory.add(app.heartRate);
  spo2History.add(app.spo2);
  app.heartRateAvg = hrHistory.mean();
  app.spo2Avg = spo2History.mean();

  // Breathing: BioZ is the better signal while it is running; otherwise use
  // the accelerometer axis that moves most with each breath.
  float br = app.biozOn ? respBioz.bpm(now) : NAN;
  const char *src = "bioz";
  if (isnan(br) && app.accelOk) {
    uint8_t best = 0;
    for (uint8_t i = 1; i < 3; i++)
      if (respAccel[i].power() > respAccel[best].power()) best = i;
    br = respAccel[best].bpm(now);
    src = "accel";
  }
  app.breathsPerMin = br;
  app.breathSource = isnan(br) ? "none" : src;
}

// Optional timed readings (BIOZ_AUTO_PERIOD_MIN in config.h).
void runBiozSchedule(uint32_t now) {
#if BIOZ_AUTO_PERIOD_MIN > 0
  static uint32_t lastAuto = 0;
  static bool autoRunning = false;
  if (!autoRunning && !app.biozOn && now - lastAuto >= BIOZ_AUTO_PERIOD_MIN * 60000UL) {
    lastAuto = now;
    autoRunning = setBioz(true);
  }
  if (autoRunning && now - app.biozStartedMs >= BIOZ_AUTO_DURATION_S * 1000UL) {
    setBioz(false);
    autoRunning = false;
  }
#else
  (void)now;
#endif
}

// ---- Arduino entry points -------------------------------------------------------
void setup() {
  Serial.begin(115200);
  delay(800);
  Serial.println("\nBioWearable starting");
  pinMode(PIN_LED, OUTPUT);

  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL);
  Wire.setClock(100000);

#if ENABLE_ACCEL
  app.accelOk = accel.begin(Wire);
  Serial.printf("Accelerometer MMA8452Q: %s\n", app.accelOk ? "found" : "NOT found - check SDA/SCL/3V3/GND");
  for (RespRate &r : respAccel) r.begin(ACCEL_HZ, 0.0005f);       // ignore < 0.5 mg
#endif

#if ENABLE_PPG
#if PPG_RAW_MAX30102
  app.ppgOk = ppg.begin(Wire);
  Serial.printf("PPG MAX30102 (raw): %s\n", app.ppgOk ? "found" : "NOT found - check SDA/SCL/VIN/GND");
#else
  app.ppgOk = ppg.begin();
  Serial.printf("PPG board SEN0344: %s\n", app.ppgOk ? "found" : "NOT found - check wiring");
#endif
#endif

#if ENABLE_BIOZ
  SPI.begin(PIN_SPI_SCK, PIN_SPI_MISO, PIN_SPI_MOSI, -1);
  app.biozOk = bioz.begin(SPI, PIN_BIOZ_CS, onBiozPoint);
  Serial.printf("BioZ MAX30009: %s\n", app.biozOk ? "found" : "NOT found - check SPI, level shifter, 1.8 V");
  if (app.biozOk)
    Serial.printf("BioZ stimulus %.0f Hz, %.1f points per second\n", Max30009::stimulusHz(), Max30009::pointHz());
#endif
  respBioz.begin(Max30009::pointHz(), 0.02f);                     // ignore < 0.02 ohm

#if ENABLE_WIFI_DASHBOARD
  dashboard.begin(app, setBioz, calibrateBioz, Max30009::pointHz(), Max30009::stimulusHz(), biozCalScale);
#endif
#if ENABLE_BLE
  ble.begin("BioWearable");
  Serial.println("Bluetooth LE: advertising as \"BioWearable\"");
#endif
  digitalWrite(PIN_LED, HIGH);                                    // LED on = ready
}

void loop() {
  const uint32_t now = millis();
#if ENABLE_WIFI_DASHBOARD
  dashboard.handle();
#endif

  if (app.accelOk && accelTimer.due(now)) readAccel(now);
  if (app.ppgOk && ppgTimer.due(now)) readPpg(now);
  if (app.biozOn && biozTimer.due(now)) bioz.poll();
  if (vitalsTimer.due(now)) updateVitals(now);
  runBiozSchedule(now);
#if ENABLE_BLE
  if (bleTimer.due(now))
#if PPG_RAW_MAX30102
    ble.service(now, app.accelOk, app.ppgOk, Max30102::SAMPLE_HZ, ACCEL_HZ, true);
#else
    ble.service(now, app.accelOk, app.ppgOk, 0, ACCEL_HZ, false);
#endif
#endif
}
