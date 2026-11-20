// =============================================================================
//  accel_mma8452.h  -  MMA8452Q 3-axis accelerometer over I2C (no library)
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>

class Mma8452 {
 public:
  // Finds the chip at 0x1D or 0x1C (depends on the SA0 jumper) and starts it
  // at +/-2 g, 50 samples per second.
  bool begin(TwoWire &wire = Wire) {
    wire_ = &wire;
    const uint8_t candidates[] = {0x1D, 0x1C};
    for (uint8_t a : candidates) {
      addr_ = a;
      uint8_t id = 0;
      if (readBytes(REG_WHO_AM_I, &id, 1) && id == 0x2A) {
        writeReg(REG_CTRL1, 0x00);        // standby: settings can only change here
        writeReg(REG_XYZ_CFG, 0x00);      // full scale +/-2 g
        writeReg(REG_CTRL1, 0x21);        // 50 Hz output rate, active
        return true;
      }
    }
    return false;
  }

  // Acceleration in g. Returns false if the chip did not answer.
  bool read(float &x, float &y, float &z) {
    uint8_t b[6];
    if (!readBytes(REG_OUT_X_MSB, b, 6)) return false;
    x = toG(b[0], b[1]);
    y = toG(b[2], b[3]);
    z = toG(b[4], b[5]);
    return true;
  }

  uint8_t address() const { return addr_; }

 private:
  static const uint8_t REG_OUT_X_MSB = 0x01, REG_WHO_AM_I = 0x0D,
                       REG_XYZ_CFG = 0x0E, REG_CTRL1 = 0x2A;

  // 12-bit, left-justified, two's complement; 1024 counts per g at +/-2 g.
  static float toG(uint8_t msb, uint8_t lsb) {
    const int16_t raw = (int16_t)((msb << 8) | lsb) >> 4;
    return raw / 1024.0f;
  }

  void writeReg(uint8_t reg, uint8_t value) {
    wire_->beginTransmission(addr_);
    wire_->write(reg);
    wire_->write(value);
    wire_->endTransmission();
  }

  bool readBytes(uint8_t reg, uint8_t *dst, uint8_t n) {
    wire_->beginTransmission(addr_);
    wire_->write(reg);
    if (wire_->endTransmission(false) != 0) return false;   // repeated start
    if (wire_->requestFrom(addr_, n) != n) return false;
    for (uint8_t i = 0; i < n; i++) dst[i] = wire_->read();
    return true;
  }

  TwoWire *wire_ = nullptr;
  uint8_t addr_ = 0x1D;
};
