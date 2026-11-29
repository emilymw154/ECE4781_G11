// =============================================================================
//  bioz_max30009.h  -  MAX30009 bioimpedance front-end over SPI
//
//  4-electrode sine-wave current measurement:
//    EL1 = drive +   EL2B = sense +   EL3B = sense -   EL4 = drive -
//  Every point handed to the callback is impedance magnitude (ohms) and phase
//  (degrees) at the stimulus frequency chosen in config.h.
//
//  Register values come from the MAX30009 datasheet register map. This driver
//  was written from the datasheet and has not yet been run on hardware.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <SPI.h>
#include "config.h"

class Max30009 {
 public:
  typedef void (*PointFn)(float magnitudeOhms, float phaseDeg);

  // Returns true if the chip answers with its part ID (0x42).
  bool begin(SPIClass &spi, int csPin, PointFn onPoint) {
    spi_ = &spi;
    cs_ = csPin;
    onPoint_ = onPoint;
    pinMode(cs_, OUTPUT);
    digitalWrite(cs_, HIGH);
    present_ = (readReg(REG_PART_ID) == 0x42);
    if (present_) powerDown();
    return present_;
  }

  bool present() const { return present_; }
  bool running() const { return running_; }
  bool pllLocked() const { return pllLocked_; }
  float calScale() const { return calScale_; }

  static float stimulusHz() {
    return 32768.0f * (BIOZ_MDIV + 1) / ((1UL << BIOZ_KDIV_CODE) * (32UL << BIOZ_DAC_OSR_CODE));
  }
  static float rawSampleHz() {
    return 32768.0f * (BIOZ_MDIV + 1) / ((512UL << BIOZ_NDIV_CODE) * (8UL << BIOZ_ADC_OSR_CODE));
  }
  static float pointHz() { return rawSampleHz() / BIOZ_AVG; }

  // Switch the measurement on. Blocks for about 0.3 s while the chip wakes up.
  bool start() { return startInternal(false); }

  // Switch everything off and put the chip in shutdown (lowest power).
  void stop() {
    if (!present_) return;
    writeReg(REG_BIOZ_CFG1, BIOZ_CFG1_BASE | 0x04);   // I and Q channels off
    powerDown();
    running_ = false;
  }

  // Call often from loop(). Empties the chip's FIFO and reports new points.
  void poll() {
    if (!running_) return;
    const uint16_t n = fifoCount();
    if (n == 0) return;

    // One burst read for everything waiting: 3 bytes per sample.
    spi_->beginTransaction(SPISettings(BIOZ_SPI_HZ, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(REG_FIFO_DATA);
    spi_->transfer(SPI_READ);
    for (uint16_t i = 0; i < n * 3; i++) fifo_[i] = spi_->transfer(0x00);
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();

    for (uint16_t i = 0; i < n; i++) {
      const uint32_t word = ((uint32_t)fifo_[3 * i] << 16) | ((uint32_t)fifo_[3 * i + 1] << 8) | fifo_[3 * i + 2];
      const uint8_t tag = word >> 20;
      int32_t value = word & 0xFFFFF;                 // 20-bit two's complement
      if (value & 0x80000) value -= 0x100000;
      if (tag == TAG_IN_PHASE) {
        lastI_ = value;
        haveI_ = true;
      } else if (tag == TAG_QUADRATURE && haveI_) {
        haveI_ = false;
        addPair(lastI_, value);
      }
    }
  }

  // Measures the on-board calibration resistor (CAL1..CAL4) for ~1.5 s and
  // stores a magnitude scale and phase offset used for all later readings.
  // This is a simplified version of the datasheet's full I/Q calibration.
  bool calibrate() {
    if (!present_ || running_) return false;
    calScale_ = 1.0f;
    calPhase_ = 0.0f;
    capSumMag_ = capSumPhase_ = 0;
    capCount_ = 0;
    capturing_ = true;
    if (!startInternal(true)) { capturing_ = false; return false; }
    const uint32_t t0 = millis();
    while (millis() - t0 < BIOZ_SETTLE_MS + 1500) { poll(); delay(20); }
    stop();
    capturing_ = false;
    if (capCount_ == 0) return false;
    const float mag = capSumMag_ / capCount_;
    if (mag <= 0) return false;
    calScale_ = BIOZ_RCAL_OHMS / mag;
    calPhase_ = capSumPhase_ / capCount_;
    return true;
  }

 private:
  // ---- Register addresses (datasheet "User Register Map") -------------------
  static const uint8_t REG_STATUS1 = 0x00, REG_FIFO_CNT1 = 0x0A, REG_FIFO_CNT2 = 0x0B,
                       REG_FIFO_DATA = 0x0C, REG_FIFO_CFG2 = 0x0E, REG_SYS_CFG1 = 0x11,
                       REG_PLL_CFG1 = 0x17, REG_PLL_CFG2 = 0x18, REG_PLL_CFG4 = 0x1A,
                       REG_BIOZ_CFG1 = 0x20, REG_BIOZ_CFG2 = 0x21, REG_BIOZ_CFG3 = 0x22,
                       REG_BIOZ_CFG5 = 0x24, REG_BIOZ_CFG6 = 0x25, REG_MUX_CFG1 = 0x41,
                       REG_MUX_CFG3 = 0x43, REG_PART_ID = 0xFF;
  static const uint8_t SPI_READ = 0x80, SPI_WRITE = 0x00;
  static const uint8_t TAG_IN_PHASE = 0x1, TAG_QUADRATURE = 0x2;

  // Oversampling fields of BioZ Configuration 1; the low 3 bits are the enables
  // (bit2 = bandgap reference, bit1 = Q channel, bit0 = I channel).
  static const uint8_t BIOZ_CFG1_BASE = (BIOZ_DAC_OSR_CODE << 6) | (BIOZ_ADC_OSR_CODE << 3);
  // PLL Configuration 1 without the enable bit.
  static const uint8_t PLL_CFG1_BASE =
      (((BIOZ_MDIV >> 8) & 0x03) << 6) | (BIOZ_NDIV_CODE << 5) | (BIOZ_KDIV_CODE << 1);

  bool startInternal(bool useCalResistor) {
    if (!present_) return false;
    writeReg(REG_SYS_CFG1, 0x00);                     // leave shutdown
    writeReg(REG_PLL_CFG4, 0x20);                     // internal 32.768 kHz reference
    writeReg(REG_BIOZ_CFG1, 0x04);                    // bandgap reference on ...
    delay(250);                                       // ... needs ~200 ms to settle

    writeReg(REG_PLL_CFG2, BIOZ_MDIV & 0xFF);
    writeReg(REG_PLL_CFG1, PLL_CFG1_BASE);
    writeReg(REG_PLL_CFG1, PLL_CFG1_BASE | 0x01);     // PLL on
    pllLocked_ = false;
    for (uint8_t i = 0; i < 50 && !pllLocked_; i++) { // wait up to 100 ms for lock
      delay(2);
      pllLocked_ = readReg(REG_STATUS1) & 0x08;       // FREQ_LOCK
    }

    writeReg(REG_BIOZ_CFG2, 0x20);                    // digital LPF 0.25 x rate, no HPF
    writeReg(REG_BIOZ_CFG3, (BIOZ_VDRV_MAG << 4) | (BIOZ_IDRV_RANGE << 2)); // current drive
    writeReg(REG_BIOZ_CFG5, (BIOZ_AHPF_CODE << 4) | BIOZ_GAIN_CODE);
    writeReg(REG_BIOZ_CFG6, (BIOZ_EXT_CAP << 7) | (BIOZ_IDRV_RANGE << 2) | 0x03);
    writeReg(REG_MUX_CFG3, 0xA0);                     // BIP=EL2B BIN=EL3B DRVP=EL1 DRVN=EL4
    writeReg(REG_MUX_CFG1, useCalResistor ? 0x03 : 0x02); // mux on (+ CAL resistor)

    writeReg(REG_FIFO_CFG2, 0x10);                    // flush FIFO
    writeReg(REG_BIOZ_CFG1, BIOZ_CFG1_BASE | 0x07);   // bandgap + Q + I on
    accI_ = accQ_ = 0;
    accN_ = 0;
    haveI_ = false;
    startMs_ = millis();
    running_ = true;
    return true;
  }

  void powerDown() {
    writeReg(REG_PLL_CFG1, PLL_CFG1_BASE);            // PLL off
    writeReg(REG_MUX_CFG1, 0x00);                     // electrodes disconnected
    writeReg(REG_BIOZ_CFG1, 0x00);                    // bandgap off
    writeReg(REG_SYS_CFG1, 0x02);                     // SHDN
  }

  // Average BIOZ_AVG raw I/Q pairs, then convert to ohms and degrees.
  void addPair(int32_t i, int32_t q) {
    if (millis() - startMs_ < BIOZ_SETTLE_MS) return; // still settling
    accI_ += i;
    accQ_ += q;
    if (++accN_ < BIOZ_AVG) return;
    const float zi = countsToOhms((float)accI_ / accN_);
    const float zq = countsToOhms((float)accQ_ / accN_);
    accI_ = accQ_ = 0;
    accN_ = 0;

    const float mag = sqrtf(zi * zi + zq * zq) * calScale_;
    const float phase = atan2f(zq, zi) * 57.29578f - calPhase_;
    if (capturing_) {
      capSumMag_ += mag;
      capSumPhase_ += phase;
      capCount_++;
    } else if (onPoint_) {
      onPoint_(mag, phase);
    }
  }

  // Datasheet: Z = counts x VREF / (2^19 x gain x (2/pi) x Ipeak), VREF = 1 V.
  static float countsToOhms(float counts) {
    static const float gain[4] = {1, 2, 5, 10};
    static const float iPeakAmps[4][4] = {
        {23e-9f, 45e-9f, 113e-9f, 226e-9f},
        {452e-9f, 905e-9f, 2.262e-6f, 4.525e-6f},
        {9.05e-6f, 18.10e-6f, 45.25e-6f, 90.50e-6f},
        {181e-6f, 362e-6f, 905e-6f, 1810e-6f}};
    const float denom = 524288.0f * gain[BIOZ_GAIN_CODE] * 0.6366198f *
                        iPeakAmps[BIOZ_IDRV_RANGE][BIOZ_VDRV_MAG];
    return counts / denom;
  }

  uint16_t fifoCount() {
    const uint16_t hi = readReg(REG_FIFO_CNT1) & 0x80;        // bit 8 of the count
    return (hi << 1) | readReg(REG_FIFO_CNT2);
  }

  // SPI frame: address byte, read/write byte, data byte.
  void writeReg(uint8_t reg, uint8_t value) {
    spi_->beginTransaction(SPISettings(BIOZ_SPI_HZ, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(reg);
    spi_->transfer(SPI_WRITE);
    spi_->transfer(value);
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();
  }

  uint8_t readReg(uint8_t reg) {
    spi_->beginTransaction(SPISettings(BIOZ_SPI_HZ, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(reg);
    spi_->transfer(SPI_READ);
    const uint8_t value = spi_->transfer(0x00);
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();
    return value;
  }

  SPIClass *spi_ = nullptr;
  int cs_ = -1;
  PointFn onPoint_ = nullptr;
  bool present_ = false, running_ = false, pllLocked_ = false;
  bool haveI_ = false, capturing_ = false;
  int32_t lastI_ = 0;
  int64_t accI_ = 0, accQ_ = 0;
  uint16_t accN_ = 0;
  uint32_t startMs_ = 0;
  float calScale_ = 1.0f, calPhase_ = 0.0f;
  float capSumMag_ = 0, capSumPhase_ = 0;
  uint32_t capCount_ = 0;
  uint8_t fifo_[256 * 3];
};
