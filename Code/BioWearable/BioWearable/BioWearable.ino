// =============================================================================
//  BioWearable  -  Beetle ESP32-C6 + MMA8452Q + SEN0344 (PPG) + MAX30009 (BioZ)
//
//  Shows live graphs and averaged vitals on a web page served by the board.
//
//  Files (each opens as a tab in the Arduino IDE):
//    config.h           pins, Wi-Fi, rates, feature switches   <- edit this one
//    accel_mma8452.h    accelerometer driver
//    ppg_sen0344.h      heart-rate / SpO2 board
//    bioz_max30009.h    bioimpedance front-end
//    resp_rate.h        breathing-rate estimator
//    app_state.h        data shared between sensors and web page
//    web_server.h       Wi-Fi and the data addresses
//    dashboard_page.h   the web page itself
//
//  Arduino IDE: Board "DFRobot Beetle ESP32-C6", USB CDC On Boot "Enabled".
//  Library needed: DFRobot_BloodOxygen_S.
// =============================================================================
#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include "config.h"
#include "app_state.h"
#include "resp_rate.h"
#include "accel_mma8452.h"
#include "ppg_sen0344.h"
#include "bioz_max30009.h"
#include "web_server.h"

// ---- The parts ---------------------------------------------------------------
AppState  app;
Mma8452   accel;
PpgSensor ppg;
Max30009  bioz;
Dashboard dashboard;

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
Every ppgTimer(PPG_POLL_MS);
Every vitalsTimer(1000);
Every biozTimer(40);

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
}

void readPpg() {
  ppg.read(app.heartRate, app.spo2);
}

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
  app.ppgOk = ppg.begin();
  Serial.printf("PPG board SEN0344: %s\n", app.ppgOk ? "found" : "NOT found - check wiring");
#endif

#if ENABLE_BIOZ
  SPI.begin(PIN_SPI_SCK, PIN_SPI_MISO, PIN_SPI_MOSI, -1);
  app.biozOk = bioz.begin(SPI, PIN_BIOZ_CS, onBiozPoint);
  Serial.printf("BioZ MAX30009: %s\n", app.biozOk ? "found" : "NOT found - check SPI, level shifter, 1.8 V");
  if (app.biozOk)
    Serial.printf("BioZ stimulus %.0f Hz, %.1f points per second\n", Max30009::stimulusHz(), Max30009::pointHz());
#endif
  respBioz.begin(Max30009::pointHz(), 0.02f);                     // ignore < 0.02 ohm

  dashboard.begin(app, setBioz, calibrateBioz, Max30009::pointHz(), Max30009::stimulusHz(), biozCalScale);
  digitalWrite(PIN_LED, HIGH);                                    // LED on = ready
}

void loop() {
  const uint32_t now = millis();
  dashboard.handle();

  if (app.accelOk && accelTimer.due(now)) readAccel(now);
  if (app.ppgOk && ppgTimer.due(now)) readPpg();
  if (app.biozOn && biozTimer.due(now)) bioz.poll();
  if (vitalsTimer.due(now)) updateVitals(now);
  runBiozSchedule(now);
}
