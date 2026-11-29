// =============================================================================
//  ppg.h  -  photoplethysmography (PPG, light-based pulse sensing)
//
//  Two interchangeable sensors, chosen with USE_MAX30102_RAW in config.h.
//  Both answer at I2C address 0x57, so only one may be wired at a time.
//
//  1) DFRobot SEN0344 V2.0 (default)
//     A MAX30102 plus its own microcontroller that runs the heart-rate and
//     SpO2 (blood-oxygen saturation) algorithm. It reports finished numbers
//     about every 4 s and does NOT expose the raw light waveform.
//     Needs the Arduino library "DFRobot_BloodOxygen_S" (Library Manager).
//
//  2) Bare MAX30102 breakout (USE_MAX30102_RAW)
//     Raw red and infrared (IR) light samples at 100 Hz, read straight from
//     the chip's FIFO (first-in-first-out buffer). No library needed.
//     Heart rate and SpO2 are then computed in the Python GUI.
//     Register map: Analog Devices MAX30102 datasheet.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>
#include "config.h"

#ifndef USE_MAX30102_RAW
// ----------------------------------------------------------------- SEN0344 ---
#include <DFRobot_BloodOxygen_S.h>

class PpgSensor {
 public:
  static constexpr bool kRaw = false;

  bool begin(TwoWire &wire) {
    dev_ = new DFRobot_BloodOxygen_S_I2C(&wire, PPG_I2C_ADDR);
    found_ = dev_->begin();          // only checks that 0x57 answers
    return found_;
  }
  bool found() const { return found_; }

  // Start / stop the sensor's measurement (its LEDs turn off when stopped).
  void setActive(bool on) {
    if (!found_ || on == active_) return;
    if (on) dev_->sensorStartCollect(); else dev_->sensorEndCollect();
    active_ = on;
  }
  bool active() const { return active_; }

  // Latest numbers; -1 while the module has no valid reading yet.
  void readVitals(int16_t &hr, int16_t &spo2) {
    hr = spo2 = -1;
    if (!found_ || !active_) return;
    dev_->getHeartbeatSPO2();
    if (dev_->_sHeartbeatSPO2.Heartbeat > 0) hr = dev_->_sHeartbeatSPO2.Heartbeat;
    if (dev_->_sHeartbeatSPO2.SPO2 > 0)      spo2 = dev_->_sHeartbeatSPO2.SPO2;
  }

  // Raw interface does not exist on this board.
  struct Sample { uint32_t red, ir; };
  uint8_t readFifo(Sample *, uint8_t) { return 0; }

 private:
  DFRobot_BloodOxygen_S_I2C *dev_ = nullptr;
  bool found_ = false, active_ = false;
};

#else
// --------------------------------------------------------- bare MAX30102 ---
class PpgSensor {
 public:
  static constexpr bool kRaw = true;
  struct Sample { uint32_t red, ir; };

  bool begin(TwoWire &wire) {
    w_ = &wire;
    found_ = (readReg(REG_PART_ID) == 0x15);
    if (!found_) return false;
    writeReg(REG_MODE, 0x40);                          // soft reset
    for (uint8_t i = 0; i < 20 && (readReg(REG_MODE) & 0x40); i++) delay(5);
    writeReg(REG_FIFO_CFG, 0x10);                      // no sample averaging, FIFO roll-over on
    // SPO2_CONFIG: ADC range 4096 nA (01), 100 sps (001), 411 us pulse = 18-bit (11)
    writeReg(REG_SPO2_CFG, (0x01 << 5) | (0x01 << 2) | 0x03);
    writeReg(REG_LED_RED, MAX30102_LED_PA);
    writeReg(REG_LED_IR, MAX30102_LED_PA);
    writeReg(REG_MODE, 0x80);                          // shutdown until setActive(true)
    return true;
  }
  bool found() const { return found_; }

  void setActive(bool on) {
    if (!found_ || on == active_) return;
    if (on) {
      writeReg(REG_FIFO_WR, 0); writeReg(REG_FIFO_OVF, 0); writeReg(REG_FIFO_RD, 0);
      writeReg(REG_MODE, 0x03);                        // SpO2 mode: red + IR LEDs
    } else {
      writeReg(REG_MODE, 0x80);                        // SHDN bit: LEDs off
    }
    active_ = on;
  }
  bool active() const { return active_; }

  void readVitals(int16_t &hr, int16_t &spo2) { hr = spo2 = -1; }   // computed in the GUI

  // Drain the FIFO (32 samples deep = 320 ms at 100 Hz). Call every ~50 ms.
  uint8_t readFifo(Sample *out, uint8_t maxN) {
    if (!found_ || !active_) return 0;
    uint8_t wr = readReg(REG_FIFO_WR) & 0x1F, rd = readReg(REG_FIFO_RD) & 0x1F;
    uint8_t n = (wr - rd) & 0x1F;
    if (n > maxN) n = maxN;
    for (uint8_t i = 0; i < n; i++) {
      w_->beginTransmission(PPG_I2C_ADDR);
      w_->write(REG_FIFO_DATA);
      if (w_->endTransmission(false) != 0) return i;
      if (w_->requestFrom((int)PPG_I2C_ADDR, 6) != 6) return i;
      uint32_t r = 0, ir = 0;
      for (uint8_t b = 0; b < 3; b++) r = (r << 8) | w_->read();
      for (uint8_t b = 0; b < 3; b++) ir = (ir << 8) | w_->read();
      out[i].red = r & 0x3FFFF;                        // 18-bit data
      out[i].ir = ir & 0x3FFFF;
    }
    return n;
  }

 private:
  enum : uint8_t {
    REG_FIFO_WR = 0x04, REG_FIFO_OVF = 0x05, REG_FIFO_RD = 0x06, REG_FIFO_DATA = 0x07,
    REG_FIFO_CFG = 0x08, REG_MODE = 0x09, REG_SPO2_CFG = 0x0A, REG_LED_RED = 0x0C,
    REG_LED_IR = 0x0D, REG_PART_ID = 0xFF,
  };
  TwoWire *w_ = nullptr;
  bool found_ = false, active_ = false;

  uint8_t readReg(uint8_t reg) {
    w_->beginTransmission(PPG_I2C_ADDR);
    w_->write(reg);
    if (w_->endTransmission(false) != 0) return 0;
    if (w_->requestFrom((int)PPG_I2C_ADDR, 1) != 1) return 0;
    return w_->read();
  }
  void writeReg(uint8_t reg, uint8_t val) {
    w_->beginTransmission(PPG_I2C_ADDR);
    w_->write(reg);
    w_->write(val);
    w_->endTransmission();
  }
};
#endif
