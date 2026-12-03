// =============================================================================
//  app.h  -  the application: setup, main loop, commands and status packets
//
//  Kept in a header (instead of the .ino) so the Arduino IDE does not have to
//  auto-generate function prototypes. setup() and loop() are at the bottom.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>
#include <SPI.h>
#include <Preferences.h>

#include "config.h"
#include "protocol.h"
#include "accel_mma8452.h"
#include "ppg.h"
#include "max30009.h"
#include "bioz_engine.h"
#include "motion.h"
#include "scheduler.h"
#include "ble_link.h"

// ------------------------------------------------------------------ objects ---
static AccelMMA8452   accel;
static PpgSensor      ppg;
static Max30009       max30009;
static BiozEngine     bioz;
static MotionDetector motion;
static Scheduler      sched;
static BleLink        ble;
static Settings       cfg;

static bool accelOk = false, ppgOk = false, biozOk = false;
// BioZ measurement (drive current into the electrodes) runs only after the
// user sends BIOZ ON. Not saved in flash: every boot starts with BioZ off.
static bool biozEnabled = false;
static uint32_t accelPeriodUs = 20000, nextAccelUs = 0, lastAccelMs = 0;
static uint32_t lastPpgMs = 0, lastStatusMs = 0;
static int16_t lastHr = -2, lastSpo2 = -2;

// ------------------------------------------------------------ persistence ---
static void saveSettings() {
  Preferences p;
  if (!p.begin("cfg", false)) return;
  p.putBytes("s", &cfg, sizeof(cfg));
  p.end();
}
static void loadSettings() {
  Preferences p;
  if (!p.begin("cfg", true)) return;
  if (p.getBytesLength("s") == sizeof(cfg)) p.getBytes("s", &cfg, sizeof(cfg));
  p.end();
}

// Apply settings that touch the hardware.
static void applySettings(bool modeChanged) {
  accelPeriodUs = 1000000UL / cfg.sampleHz;
  if (accelOk) accel.configure((float)cfg.sampleHz);
  bioz.setOutputHz((float)cfg.sampleHz);
  motion.setThresholdMg((float)cfg.motionThrMg);
  ble.setBufferMs(cfg.bufferMs);
  if (modeChanged) sched.reset(cfg, millis());
}

// -------------------------------------------------------- outgoing packets ---
static void logMsg(const char *m) {
  Serial.printf("[%lu] %s\n", (unsigned long)millis(), m);
  ble.sendLog(millis(), m);
}

static void sendStatus() {
  PktStatus s{};
  uint32_t now = millis();
  s.mode = cfg.mode;
  s.recState = sched.state();
  uint16_t f = 0;
  if (accelOk) f |= ST_ACCEL_OK;
  if (ppgOk) f |= ST_PPG_OK;
  if (biozOk) f |= ST_BIOZ_OK;
  if (bioz.calValid()) f |= ST_CAL_VALID;
  if (sched.accelTriggered()) f |= ST_ACCEL_TRIG;
  if (bioz.streaming()) f |= ST_BIOZ_RUNNING;
  if (bioz.electrodeOff()) f |= ST_ELECTRODE_OFF;
  if (PpgSensor::kRaw) f |= ST_PPG_RAW;
  if (motion.active()) f |= ST_MOTION_NOW;
  if (ppg.active()) f |= ST_PPG_RUNNING;
  if (bioz.calRunning()) f |= ST_CAL_RUNNING;
  if (bioz.sweepRunning()) f |= ST_SWEEP_RUNNING;
  if (max30009.extClock()) f |= ST_EXT_CLOCK;
  if (biozEnabled) f |= ST_BIOZ_ENABLED;
  s.flags = f;
  s.bufferMs = cfg.bufferMs;
  s.sampleHzSet = cfg.sampleHz;
  s.accelHz = accelOk ? (float)cfg.sampleHz : 0.0f;
  s.biozHz = biozOk ? bioz.outputHz() : 0.0f;
  s.motionThrMg = cfg.motionThrMg;
  s.motionRmsMg = (uint16_t)min(motion.rmsMg(), 65535.0f);
  s.quietS = (uint16_t)min<uint32_t>(motion.quietS(now), 65535);
  s.nextRecS = sched.nextRecS(now);
  s.usePeriodMin = cfg.usePeriodMin;
  s.useRecordMin = cfg.useRecordMin;
  s.useQuietMin = cfg.useQuietMin;
  s.sweepPeriodS = cfg.sweepPeriodS;
  s.motionEvents = motion.events();
  s.biozFreqIdx = bioz.streamFreq();
  s.mtu = (uint8_t)min<uint16_t>(ble.payloadMax(), 255);
  ble.sendStruct(s, PKT_STATUS, now);
}

static void sendInfo() {
  PktInfo p{};
  strncpy(p.fw, FW_VERSION, sizeof(p.fw));
  p.partId = max30009.partId();
  p.bistErr = max30009.bistErr();
  p.numFreqs = BIOZ_NUM_FREQS;
  p.primaryIdx = BIOZ_PRIMARY_FREQ;
  p.ipkA = BIOZ_IPK_A;
  p.gainVV = BIOZ_GAIN_VV;
  p.vrefV = BIOZ_VREF_V;
  for (uint8_t f = 0; f < BIOZ_NUM_FREQS && f < 8; f++)
    p.freqs[f] = {Max30009::freqHz(f), Max30009::sampleHz(f)};
  ble.sendStruct(p, PKT_INFO, millis());
}

static void sendCal(uint32_t t, uint8_t f, const BiozCal &c, float rcal) {
  PktCal p{};
  p.freqIdx = f; p.ok = c.valid; p.freqHz = Max30009::freqHz(f); p.rcalOhm = rcal;
  p.iOff = c.iOff; p.qOff = c.qOff; p.iCoef = c.iCoef; p.qCoef = c.qCoef;
  p.iPhDeg = c.iPhDeg; p.qPhDeg = c.qPhDeg;
  ble.sendStruct(p, PKT_CAL, t);
  Serial.printf("CAL f=%.0f Hz ok=%d Ioff=%.2f Qoff=%.2f Icoef=%.4f Qcoef=%.4f Iph=%.2f Qph=%.2f\n",
                p.freqHz, p.ok, p.iOff, p.qOff, p.iCoef, p.qCoef, p.iPhDeg, p.qPhDeg);
}

// BioZ engine callbacks
static void onBiozSample(uint32_t t, uint8_t f, float i, float q) { ble.pushBioz(t, f, i, q); }
static void onSweepPoint(uint32_t t, uint16_t id, uint8_t f, bool last, float i, float q, uint16_t n) {
  PktSweep p{};
  p.sweepId = id; p.freqIdx = f; p.last = last; p.freqHz = Max30009::freqHz(f);
  p.i = i; p.q = q; p.nAvg = n;
  ble.sendStruct(p, PKT_SWEEP, t);
}
static void onBiozLog(const char *m) { logMsg(m); }

// ------------------------------------------------------------- commands ---
// Text commands from the GUI (BLE) or the Serial Monitor.
static void handleCommand(String line) {
  line.trim();
  line.toUpperCase();
  if (line.length() == 0) return;
  int sp = line.indexOf(' ');
  String cmd = sp < 0 ? line : line.substring(0, sp);
  long v = sp < 0 ? 0 : line.substring(sp + 1).toInt();
  String arg = sp < 0 ? "" : line.substring(sp + 1);
  bool changed = false, modeChanged = false;
  char msg[80];

  if (cmd == "HELLO") { sendInfo(); for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++) sendCal(millis(), f, bioz.cal(f), max30009.bistOhms()); }
  else if (cmd == "MODE") {
    uint8_t m = (arg == "USE" || arg == "1") ? 1 : 0;
    modeChanged = (m != cfg.mode); cfg.mode = m; changed = true;
  }
  else if (cmd == "BUF")    { cfg.bufferMs = constrain(v, 50, 10000); changed = true; }
  else if (cmd == "RATE")   { cfg.sampleHz = constrain(v, 1, 200); changed = true; }
  else if (cmd == "THR")    { cfg.motionThrMg = constrain(v, 1, 2000); changed = true; }
  else if (cmd == "UPER")   { cfg.usePeriodMin = constrain(v, 1, 600); changed = true; }
  else if (cmd == "UREC")   { cfg.useRecordMin = constrain(v, 1, 600); changed = true; }
  else if (cmd == "UQUIET") { cfg.useQuietMin = constrain(v, 0, 60); changed = true; }
  else if (cmd == "SWP")    { cfg.sweepPeriodS = constrain(v, 0, 3600); changed = true; }
  else if (cmd == "CAL")    { if (biozOk) { bioz.requestCal(); logMsg("BioZ: calibration started (~30 s)"); } else logMsg("BioZ not found"); }
  else if (cmd == "SWEEP")  {
    if (!biozOk) logMsg("BioZ not found");
    else if (!biozEnabled) logMsg("BioZ is OFF: press BioZ ON before sweeping");
    else bioz.requestSweep();
  }
  else if (cmd == "SPITEST") {
    if (!biozOk) logMsg("BioZ not found");
    else {
      uint16_t n = (uint16_t)constrain(v > 0 ? v : 1000, 1, 20000), badId, badWr;
      bioz.setStreaming(false);
      bioz.service(millis());                    // stops the drive if it was streaming
      max30009.spiTest(n, badId, badWr);
      snprintf(msg, sizeof(msg), "SPI test: part ID %u/%u wrong, write+read-back %u/%u wrong",
               badId, n, badWr, n);
      logMsg(msg);
    }
  }
  else if (cmd == "SPIHZ") {      // SPIHZ n: MAX30009 SPI clock in Hz (not saved; boot uses BIOZ_SPI_HZ)
    if (v >= 10000 && v <= 8000000) max30009.setSpiHz((uint32_t)v);
    snprintf(msg, sizeof(msg), "BioZ SPI clock %lu Hz", (unsigned long)max30009.spiHz());
    logMsg(msg);
  }
  else if (cmd == "BIOZ") {
    bool on = (arg == "ON" || arg == "1");
    if (!biozOk) logMsg("BioZ not found");
    else if (on) {
      if (bioz.calRunning()) logMsg("BioZ: wait for the calibration to finish, then turn BioZ on");
      else {
        if (!bioz.calValid()) logMsg("BioZ ON without a valid calibration: R and X will be uncalibrated");
        biozEnabled = true;
        sched.clearSweep(millis());   // no sweep right away: first timed sweep comes SWP s after ON
        logMsg("BioZ ON: drive current on");
      }
    } else {
      biozEnabled = false;
      bioz.setStreaming(false);
      bioz.abortSweeps();
      logMsg("BioZ OFF: drive current off");
    }
  }
  else if (cmd == "STATUS") {
    snprintf(msg, sizeof(msg), "mode=%u rec=%u buf=%u rate=%u thr=%u motion=%.1f mg bioz_bad_words=%lu",
             cfg.mode, sched.state(), cfg.bufferMs, cfg.sampleHz, cfg.motionThrMg, motion.rmsMg(),
             (unsigned long)bioz.badWords());
    logMsg(msg);
  }
  else if (cmd == "HELP") {
    Serial.println("Commands: HELLO | MODE DEMO|USE | BUF ms | RATE hz | THR mg | UPER min | UREC min |"
                    " UQUIET min | SWP s | CAL | SWEEP | BIOZ ON|OFF | SPITEST [n] | SPIHZ hz | STATUS");
  }
  else { snprintf(msg, sizeof(msg), "Unknown command: %s", line.c_str()); logMsg(msg); }

  if (changed) {
    applySettings(modeChanged);
    saveSettings();
    snprintf(msg, sizeof(msg), "OK %s", line.c_str());
    logMsg(msg);
  }
  sendStatus();
}

// ------------------------------------------------------------------ setup ---
void setup() {
  Serial.begin(115200);
  pinMode(PIN_LED, OUTPUT);
  delay(300);
  Serial.println();
  Serial.println("=== Neck BioZ / PPG / accelerometer monitor, " BOARD_NAME " firmware " FW_VERSION " ===");

  loadSettings();

  Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, I2C_HZ);

#if ENABLE_ACCEL
  accelOk = accel.begin(Wire);
  Serial.printf("Accelerometer MMA8452Q: %s (0x%02X)\n", accelOk ? "found" : "NOT FOUND", accel.address());
#endif
#if ENABLE_PPG
  ppgOk = ppg.begin(Wire);
  Serial.printf("PPG %s: %s\n", PpgSensor::kRaw ? "MAX30102 raw" : "SEN0344", ppgOk ? "found" : "NOT FOUND");
#endif
#if ENABLE_BIOZ
  SPI.begin(PIN_SPI_SCK, PIN_SPI_MISO, PIN_SPI_MOSI, PIN_BIOZ_CS);
  biozOk = max30009.begin(SPI, PIN_BIOZ_CS);
  Serial.printf("BioZ MAX30009: %s (part ID 0x%02X, expected 0x42)\n", biozOk ? "found" : "NOT FOUND",
                max30009.partId());
  if (biozOk) {
    Serial.printf("  Clock: %s\n", max30009.extClock() ? "EV kit 32.768 kHz oscillator" : "internal oscillator (EV kit oscillator did not lock)");
    Serial.printf("  On-chip calibration resistor: %.1f Ohm (BIST_R_ERR = %d)\n", max30009.bistOhms(), max30009.bistErr());
    for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++)
      Serial.printf("  Frequency %u: %.0f Hz, %.2f samples/s\n", f, Max30009::freqHz(f), Max30009::sampleHz(f));
  }
#endif

  bioz.onStreamSample = onBiozSample;
  bioz.onSweepPoint = onSweepPoint;
  bioz.onCal = sendCal;
  bioz.onLog = onBiozLog;
  bioz.begin(&max30009);
  // BioZ stays off at boot: no calibration and no drive current until the
  // GUI sends CAL and then BIOZ ON.
  if (biozOk) Serial.printf("BioZ is OFF. Stored calibration: %s. Send CAL, then BIOZ ON.\n",
                            bioz.calValid() ? "valid" : "none");

  if (!ble.begin(DEVICE_NAME)) Serial.println("Bluetooth start FAILED");
  else Serial.println("Bluetooth advertising as \"" DEVICE_NAME "\"");

  applySettings(true);
  nextAccelUs = micros();
  Serial.println("Type HELP for commands.");
}

// ------------------------------------------------------------------- loop ---
void loop() {
  const uint32_t now = millis();

  // 1) Commands from Bluetooth and from the Serial Monitor
  String c;
  if (ble.popCommand(c)) handleCommand(c);
  static String serialLine;
  while (Serial.available()) {
    char ch = (char)Serial.read();
    if (ch == '\n' || ch == '\r') { if (serialLine.length()) handleCommand(serialLine); serialLine = ""; }
    else if (serialLine.length() < 60) serialLine += ch;
  }
  if (ble.takeHello()) { delay(300); handleCommand("HELLO"); }

  // 2) Accelerometer on an exact micros() timer -> motion detector -> BLE
  if (accelOk && (int32_t)(micros() - nextAccelUs) >= 0) {
    nextAccelUs += accelPeriodUs;
    if ((int32_t)(micros() - nextAccelUs) > (int32_t)(10 * accelPeriodUs)) nextAccelUs = micros();  // fell far behind
    int16_t x, y, z;
    if (accel.read(x, y, z)) {
      float dt = lastAccelMs ? (now - lastAccelMs) / 1000.0f : accelPeriodUs / 1e6f;
      lastAccelMs = now;
      motion.update(x, y, z, dt, now);
      ble.pushAccel(now, x, y, z);
    }
  }

  // 3) Scheduler decides what runs
  sched.update(cfg, motion.active(), motion.quietS(now), now);
  if (biozOk) {
    // After BIOZ ON the 50 kHz stream runs continuously: not gated by the
    // Demo/Use scheduler, motion or PPG. Only BIOZ OFF stops it.
    bioz.setStreaming(biozEnabled);
    bool sweepDue = sched.wantSweep();                 // read it either way: it clears itself
    if (sweepDue && biozEnabled) bioz.requestSweep();
  }
  if (ppgOk) ppg.setActive(sched.wantPpg());

  // 4) PPG
  if (ppgOk && ppg.active()) {
#ifdef USE_MAX30102_RAW
    if (now - lastPpgMs >= 50) {
      lastPpgMs = now;
      PpgSensor::Sample s[32];
      uint8_t n = ppg.readFifo(s, 32);
      for (uint8_t k = 0; k < n; k++)
        ble.pushPpgRaw(now - (uint32_t)(n - 1 - k) * (1000 / MAX30102_SAMPLE_HZ), s[k].red, s[k].ir);
    }
#else
    if (now - lastPpgMs >= PPG_POLL_MS) {
      lastPpgMs = now;
      int16_t hr, spo2;
      ppg.readVitals(hr, spo2);
      if (hr != lastHr || spo2 != lastSpo2) {       // send only new numbers
        lastHr = hr; lastSpo2 = spo2;
        PktVitals v{}; v.hrBpm = hr; v.spo2Pct = spo2;
        ble.sendStruct(v, PKT_VITALS, now);
      }
    }
#endif
  }

  // 5) BioZ engine (FIFO + sweep/calibration jobs)
  if (biozOk) bioz.service(now);

  // 6) Bluetooth batching and the 1 Hz status packet
  ble.service(now);
  if (now - lastStatusMs >= 1000) {
    lastStatusMs = now;
    if (ble.connected()) sendStatus();
    // LED: slow blink = waiting for GUI, fast blink = recording, solid = connected idle
    bool rec = sched.state() != REC_IDLE;
    digitalWrite(PIN_LED, ble.connected() ? HIGH : LOW);
    if (rec && ble.connected()) digitalWrite(PIN_LED, (now / 1000) & 1);
  }
}
