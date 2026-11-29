// =============================================================================
//  ppg_max30102.h  -  raw red / IR driver for the MAX30102 (I2C address 0x57)
//
//  No external library needed. Reads the chip's FIFO directly.
//  18-bit samples: 0 .. 262143. A value pinned at 262143 means the ADC is
//  saturated -> lower the LED current below.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>

class Max30102 {
public:
  static constexpr uint8_t  ADDR      = 0x57;
  static constexpr uint16_t SAMPLE_HZ = 100;      // must match SR bits written in begin()

  // LED current = value * 0.2 mA  (0x24 = 7.2 mA, 0x30 = 9.6 mA, 0x7F = 25 mA)
  // Raise for a weak signal, lower if the raw waveform flat-tops at 262143.
  static constexpr uint8_t LED_RED_PA = 0x30;
  static constexpr uint8_t LED_IR_PA  = 0x30;

  struct Sample { uint32_t red, ir; };

  bool begin(TwoWire &wire) {
    w_ = &wire;
    if (readReg(REG_PART_ID) != 0x15) return false;   // not a MAX30102

    writeReg(REG_MODE, 0x40);                          // soft reset
    for (uint8_t i = 0; i < 20; i++) {                 // reset bit self-clears
      delay(5);
      if (!(readReg(REG_MODE) & 0x40)) break;
    }

    writeReg(REG_FIFO_CFG, 0x10);       // no averaging, FIFO rollover on
    writeReg(REG_MODE, 0x03);           // SpO2 mode = red + IR
    // ADC range 4096 nA (01), 100 samples/s (001), 411 us pulse = 18 bit (11)
    writeReg(REG_SPO2_CFG, (0x01 << 5) | (0x01 << 2) | 0x03);
    writeReg(REG_LED_RED, LED_RED_PA);
    writeReg(REG_LED_IR,  LED_IR_PA);

    writeReg(REG_FIFO_WR, 0);           // clear FIFO pointers
    writeReg(REG_FIFO_OVF, 0);
    writeReg(REG_FIFO_RD, 0);
    readReg(REG_INT_STATUS1);           // clear any pending interrupt flags
    return true;
  }

  // Drain everything waiting in the FIFO. Returns number of samples written
  // to out[] (oldest first). Call at least every ~100 ms.
  uint8_t readFifo(Sample *out, uint8_t maxN) {
    const uint8_t wr  = readReg(REG_FIFO_WR) & 0x1F;
    const uint8_t rd  = readReg(REG_FIFO_RD) & 0x1F;
    uint8_t n = (wr - rd) & 0x1F;
    if (n == 0 && readReg(REG_FIFO_OVF) > 0) n = 32;   // FIFO completely full
    if (n > maxN) n = maxN;

    for (uint8_t i = 0; i < n; i++) {
      w_->beginTransmission(ADDR);
      w_->write(REG_FIFO_DATA);
      if (w_->endTransmission() != 0) return i;       // full STOP, then read
      if (w_->requestFrom((int)ADDR, 6) != 6) return i;
      uint32_t r = 0, ir = 0;
      for (uint8_t b = 0; b < 3; b++) r  = (r  << 8) | w_->read();
      for (uint8_t b = 0; b < 3; b++) ir = (ir << 8) | w_->read();
      out[i].red = r  & 0x3FFFF;
      out[i].ir  = ir & 0x3FFFF;
    }
    return n;
  }

private:
  enum : uint8_t {
    REG_INT_STATUS1 = 0x00, REG_FIFO_WR = 0x04, REG_FIFO_OVF = 0x05,
    REG_FIFO_RD = 0x06, REG_FIFO_DATA = 0x07, REG_FIFO_CFG = 0x08,
    REG_MODE = 0x09, REG_SPO2_CFG = 0x0A, REG_LED_RED = 0x0C,
    REG_LED_IR = 0x0D, REG_PART_ID = 0xFF
  };

  TwoWire *w_ = nullptr;

  uint8_t readReg(uint8_t reg) {
    w_->beginTransmission(ADDR);
    w_->write(reg);
    if (w_->endTransmission() != 0) return 0;         // full STOP, then read
    if (w_->requestFrom((int)ADDR, 1) != 1) return 0;
    return w_->read();
  }

  void writeReg(uint8_t reg, uint8_t val) {
    w_->beginTransmission(ADDR);
    w_->write(reg);
    w_->write(val);
    w_->endTransmission();
  }
};
