// =============================================================================
//  accel_mma8452.h  -  NXP MMA8452Q 3-axis accelerometer (I2C), no library
//
//  Register numbers and bit fields: MMA8452Q datasheet (MMA8452Q.pdf in the
//  project folder), register map table.
//
//  Settings used and why
//    +/-2 g range        best resolution (1024 counts per g, about 1 mg/count);
//                        neck movement during sleep is far below 2 g.
//    High-resolution     MODS = 10: the chip oversamples internally, lowest noise.
//    LNOISE = 1          low-noise mode, valid for +/-2 g and +/-4 g only.
//    Output data rate    the smallest chip rate that is >= the requested rate.
//                        The firmware then reads the newest value on its own
//                        exact timer, so the sample rate the GUI sees is exact.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>

class AccelMMA8452 {
 public:
  bool begin(TwoWire &wire) {
    w_ = &wire;
    // The SA0 jumper sets the address to 0x1D (default) or 0x1C. Try both.
    for (uint8_t a : {(uint8_t)0x1D, (uint8_t)0x1C}) {
      addr_ = a;
      if (readReg(REG_WHO_AM_I) == 0x2A) { found_ = true; break; }
    }
    if (!found_) return false;
    configure(50.0f);
    return true;
  }

  bool found() const { return found_; }
  uint8_t address() const { return addr_; }

  // Pick the chip's output data rate (ODR) for a requested sampling rate.
  void configure(float requestedHz) {
    if (!found_) return;
    static const float odr[] = {800, 400, 200, 100, 50, 12.5f, 6.25f, 1.56f};
    uint8_t code = 0;                       // fastest by default
    for (uint8_t c = 0; c < 8; c++)         // slowest rate that is still >= requested
      if (odr[c] >= requestedHz) code = c;
    chipOdrHz_ = odr[code];

    writeReg(REG_CTRL_REG1, 0x00);          // standby: config registers only change here
    writeReg(REG_XYZ_DATA_CFG, 0x00);       // FS = +/-2 g, no high-pass on output
    writeReg(REG_CTRL_REG2, 0x02);          // MODS = 10 high resolution
    // CTRL_REG1: DR[2:0] at bits 5:3, LNOISE bit 2, ACTIVE bit 0
    writeReg(REG_CTRL_REG1, (uint8_t)((code << 3) | 0x04 | 0x01));
  }

  float chipOdrHz() const { return chipOdrHz_; }

  // Read the newest X/Y/Z in milli-g. Returns false on an I2C error.
  bool read(int16_t &xMg, int16_t &yMg, int16_t &zMg) {
    if (!found_) return false;
    w_->beginTransmission(addr_);
    w_->write(REG_OUT_X_MSB);
    if (w_->endTransmission(false) != 0) return false;     // repeated start
    if (w_->requestFrom((int)addr_, 6) != 6) return false;
    int16_t v[3];
    for (uint8_t i = 0; i < 3; i++) {
      uint8_t msb = w_->read(), lsb = w_->read();
      // 12-bit two's complement, left-justified in 16 bits -> shift right 4
      int16_t counts = (int16_t)((uint16_t)msb << 8 | lsb) >> 4;
      v[i] = (int16_t)((int32_t)counts * 1000 / 1024);      // 1024 counts per g at +/-2 g
    }
    xMg = v[0]; yMg = v[1]; zMg = v[2];
    return true;
  }

 private:
  enum : uint8_t {
    REG_OUT_X_MSB = 0x01, REG_WHO_AM_I = 0x0D, REG_XYZ_DATA_CFG = 0x0E,
    REG_CTRL_REG1 = 0x2A, REG_CTRL_REG2 = 0x2B,
  };
  TwoWire *w_ = nullptr;
  uint8_t addr_ = 0x1D;
  bool found_ = false;
  float chipOdrHz_ = 0;

  uint8_t readReg(uint8_t reg) {
    w_->beginTransmission(addr_);
    w_->write(reg);
    if (w_->endTransmission(false) != 0) return 0;
    if (w_->requestFrom((int)addr_, 1) != 1) return 0;
    return w_->read();
  }
  void writeReg(uint8_t reg, uint8_t val) {
    w_->beginTransmission(addr_);
    w_->write(reg);
    w_->write(val);
    w_->endTransmission();
  }
};
