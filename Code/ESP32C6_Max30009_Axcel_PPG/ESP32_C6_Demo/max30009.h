// =============================================================================
//  max30009.h  -  low-level SPI driver for the Analog Devices MAX30009
//                 bioimpedance (BioZ) analog front end
//
//  Every register value written here is listed, with the reason, in README.md
//  ("MAX30009 register settings"). Page numbers refer to the MAX30009 data
//  sheet (max30009.pdf in the project folder).
//
//  SPI protocol (datasheet p. 49-51)
//    Mode 0 (data latched on the rising SCLK edge), MSB first, CSB active low.
//    Write: [address] [0x00] [data]
//    Read : [address] [0x80] [data out]
//    FIFO : [0x0C] [0x80] then 3 bytes per sample, all samples in one burst.
//
//  Logic levels on the EV kit: the chip runs at 1.8 V. SCLK, SDI and CSB are
//  5.5 V tolerant (absolute maximum table) and switch above 1.4 V, so the
//  ESP32 drives them directly. SDO only reaches 1.8 V, which is below the
//  ESP32's guaranteed logic-high, so SDO goes through the TXB0104.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <SPI.h>
#include "config.h"

namespace mx {
// ---- Register addresses (datasheet register map, p. 58-59) ----
enum Reg : uint8_t {
  STATUS1 = 0x00, STATUS2 = 0x01,
  FIFO_WR_PTR = 0x08, FIFO_RD_PTR = 0x09, FIFO_CNT1 = 0x0A, FIFO_CNT2 = 0x0B,
  FIFO_DATA = 0x0C, FIFO_CFG1 = 0x0D, FIFO_CFG2 = 0x0E,
  SYS_SYNC = 0x10, SYS_CFG1 = 0x11, PIN_FUNC = 0x12, OUT_PIN = 0x13,
  PLL_CFG1 = 0x17, PLL_CFG2 = 0x18, PLL_CFG3 = 0x19, PLL_CFG4 = 0x1A,
  BIOZ_CFG1 = 0x20, BIOZ_CFG2 = 0x21, BIOZ_CFG3 = 0x22, BIOZ_CFG4 = 0x23,
  BIOZ_CFG5 = 0x24, BIOZ_CFG6 = 0x25, BIOZ_LO_THR = 0x26, BIOZ_HI_THR = 0x27,
  BIOZ_CFG7 = 0x28,
  MUX_CFG1 = 0x41, MUX_CFG2 = 0x42, MUX_CFG3 = 0x43, MUX_CFG4 = 0x44,
  DC_LEADS = 0x50, DC_LEAD_THR = 0x51, LEAD_BIAS = 0x58,
  INT_EN1 = 0x80, INT_EN2 = 0x81, PART_ID = 0xFF,
};

// ---- Bits used by the firmware ----
constexpr uint8_t ST1_FREQ_LOCK  = 1 << 3;   // Status 1: PLL frequency locked
constexpr uint8_t ST2_DRV_OOR    = 1 << 4;   // Status 2: drive electrode out of range
constexpr uint8_t CFG1_I_EN      = 1 << 0;   // BioZ Cfg 1: in-phase channel on
constexpr uint8_t CFG1_Q_EN      = 1 << 1;   // BioZ Cfg 1: quadrature channel on
constexpr uint8_t CFG1_BG_EN     = 1 << 2;   // BioZ Cfg 1: bandgap reference on
constexpr uint8_t CFG6_DRV_RESET = 1 << 5;   // BioZ Cfg 6: short the drive (offset measurement)
constexpr uint8_t CFG7_I_CLK_PH  = 1 << 2;   // BioZ Cfg 7: I demodulator in quadrature phase
constexpr uint8_t CFG7_Q_CLK_PH  = 1 << 3;   // BioZ Cfg 7: Q demodulator in phase
constexpr uint8_t FIFO_FLUSH     = 1 << 4;
constexpr uint8_t FIFO_RO        = 1 << 1;   // roll over (overwrite oldest) when full
constexpr uint8_t PART_ID_VALUE  = 0x42;

// ---- Static register values (see README table for the reasoning) ----
constexpr uint8_t V_SYS_CFG1  = 0x40;  // DISABLE_I2C = 1 (SPI only), SHDN = 0, running
constexpr uint8_t V_PLL_CFG3  = 0x00;  // PLL lock window: 1 PLL clock (low-jitter oscillator)
constexpr uint8_t V_PLL_EXT   = 0x60;  // REF_CLK_SEL = 1 external FCLK, CLK_FREQ_SEL = 1 (32.768 kHz)
constexpr uint8_t V_PLL_INT   = 0x20;  // fallback: internal 32.768 kHz oscillator
constexpr uint8_t V_BIOZ_CFG2 = 0x10;  // DHPF bypass, DLPF = 0.02 x SR (3.9 Hz at 195 sps)
constexpr uint8_t V_BIOZ_CFG4 = 0x01;  // fast start for ~200 ms after enabling (quick input bias)
constexpr uint8_t V_BIOZ_CFG6 = 0xCB;  // ext cap 1, DC restore 1, amp range med-high, amp BW high
constexpr uint8_t V_BIOZ_CFG7 = 0x02;  // INA chopping on, PGA chop = ADC_CLK/8
constexpr uint8_t V_MUX_RUN   = 0x02;  // MUX_EN = 1, CAL_EN = 0: electrodes connected
constexpr uint8_t V_MUX_BIST  = (BIOZ_BIST_RSEL << 6) | 0x20;  // 600 Ohm BIST on, mux off
constexpr uint8_t V_MUX_CFG2  = 0x03;  // guard drive (EL2A/EL3A) + internal input-C cancel
constexpr uint8_t V_MUX_CFG3  = 0xA0;  // BIP = EL2B, BIN = EL3B, DRVP = EL1, DRVN = EL4
constexpr uint8_t V_DC_LEADS  = 0x10;  // EN_DRV_OOR: flag a disconnected drive electrode
constexpr uint8_t V_LEAD_BIAS = 0x07;  // 100 MOhm bias on BIP and BIN
constexpr uint8_t V_FIFO_CFG2 = FIFO_RO;

// BioZ Cfg 3: EXT_RES 0 | LOFF_RAPID 0 | VDRV_MAG | IDRV_RGE | DRV_MODE 0 (current)
constexpr uint8_t V_CURRENT_RUN = (BIOZ_VDRV_MAG << 4) | (BIOZ_IDRV_RGE << 2);   // 0x38
constexpr uint8_t V_CURRENT_MIN = 0x00;  // 16 nA rms: used for the calibration offset step
}  // namespace mx

class Max30009 {
 public:
  // ---------------------------------------------------------------- setup ---
  bool begin(SPIClass &spi, uint8_t csPin) {
    spi_ = &spi;
    cs_ = csPin;
    pinMode(cs_, OUTPUT);
    digitalWrite(cs_, HIGH);
    delay(10);

    partId_ = read(mx::PART_ID);
    if (partId_ != mx::PART_ID_VALUE) return false;

    // Soft-reset sequence required by the datasheet (p. 24). Skipping any
    // step can leave registers unresponsive until a power cycle.
    write(mx::BIOZ_CFG1, mx::CFG1_BG_EN);       // BG_EN = 1
    write(mx::SYS_CFG1, 0x00);                  // SHDN = 0
    write(mx::PLL_CFG4, 0x00);                  // REF_CLK_SEL = 0
    write(mx::PLL_CFG1, 0x00);                  // PLL_EN = 0
    delay(1);
    write(mx::SYS_CFG1, 0x01);                  // RESET = 1 (self-clearing)
    delay(10);

    write(mx::SYS_CFG1, mx::V_SYS_CFG1);        // SPI only, running
    bistErr_ = (int8_t)read(mx::MUX_CFG4);      // factory error of the 600 Ohm resistor

    write(mx::PIN_FUNC, 0x04);                  // INT pin default (unused: we poll)
    write(mx::OUT_PIN, 0x00);
    write(mx::INT_EN1, 0x00);
    write(mx::INT_EN2, 0x00);
    write(mx::FIFO_CFG2, mx::V_FIFO_CFG2 | mx::FIFO_FLUSH);

    write(mx::BIOZ_CFG2, mx::V_BIOZ_CFG2);
    write(mx::BIOZ_CFG4, mx::V_BIOZ_CFG4);
    write(mx::BIOZ_CFG6, mx::V_BIOZ_CFG6);
    write(mx::BIOZ_CFG7, mx::V_BIOZ_CFG7);
    write(mx::MUX_CFG1, mx::V_MUX_RUN);
    write(mx::MUX_CFG2, mx::V_MUX_CFG2);
    write(mx::MUX_CFG3, mx::V_MUX_CFG3);
    write(mx::DC_LEADS, mx::V_DC_LEADS);
    write(mx::DC_LEAD_THR, 0x00);
    write(mx::LEAD_BIAS, mx::V_LEAD_BIAS);

    // Bandgap must be on before PLL_EN (p. 23); it takes up to 6 ms.
    write(mx::BIOZ_CFG1, mx::CFG1_BG_EN);
    delay(10);

    // Try the EV kit's 32.768 kHz oscillator (Y1 -> FCLK) first. If the PLL
    // does not lock (oscillator missing / unpowered), fall back to the
    // internal oscillator so the system still works.
    extClock_ = true;
    if (!setFrequency(BIOZ_PRIMARY_FREQ)) {
      extClock_ = false;
      if (!setFrequency(BIOZ_PRIMARY_FREQ)) return false;
    }
    found_ = true;
    return true;
  }

  bool found() const { return found_; }
  bool extClock() const { return extClock_; }
  uint8_t partId() const { return partId_; }
  int8_t bistErr() const { return bistErr_; }
  float bistOhms() const { return BIOZ_BIST_NOMINAL_OHM * (1.0f + bistErr_ / 512.0f); }

  // -------------------------------------------------------- frequency math ---
  static float pllHz(uint8_t idx)  { return 32768.0f * (BIOZ_FREQS[idx].mdiv + 1); }
  static float freqHz(uint8_t idx) {
    const BiozFreqRow &r = BIOZ_FREQS[idx];
    return pllHz(idx) / ((float)(1u << r.kdivCode) * (32u << r.dacOsrCode));
  }
  static float sampleHz(uint8_t idx) {
    const BiozFreqRow &r = BIOZ_FREQS[idx];
    return pllHz(idx) / ((float)(512u << r.ndivCode) * (8u << r.adcOsrCode));
  }

  // ------------------------------------------------- measurement control ---
  // Program the stimulus frequency. BioZ I/Q must already be off.
  // Returns false if the PLL fails to lock.
  bool setFrequency(uint8_t idx) {
    const BiozFreqRow &r = BIOZ_FREQS[idx];
    const bool newPll = (r.mdiv != pllMdiv_) || !pllOn_;
    const uint8_t cfg1 = (uint8_t)(((r.mdiv >> 8) & 0x03) << 6) | (r.ndivCode << 5) | (r.kdivCode << 1);
    if (newPll) {
      write(mx::PLL_CFG1, cfg1);                          // PLL_EN = 0 while changing M
      write(mx::PLL_CFG2, (uint8_t)(r.mdiv & 0xFF));
      write(mx::PLL_CFG3, mx::V_PLL_CFG3);
      write(mx::PLL_CFG4, extClock_ ? mx::V_PLL_EXT : mx::V_PLL_INT);
      write(mx::PLL_CFG1, cfg1 | 0x01);                   // PLL_EN = 1
      if (!waitLock()) { pllOn_ = false; return false; }
      pllMdiv_ = r.mdiv;
      pllOn_ = true;
    } else {
      write(mx::PLL_CFG1, cfg1 | 0x01);                   // same M: only the dividers change
    }
    // BioZ Cfg 1: DAC_OSR[7:6] | ADC_OSR[5:3] | BG_EN, I/Q still off
    cfg1_ = (uint8_t)(r.dacOsrCode << 6) | (r.adcOsrCode << 3) | mx::CFG1_BG_EN;
    write(mx::BIOZ_CFG1, cfg1_);
    // BioZ Cfg 5: AHPF[7:4] | INA low-noise (0) | demod on (0) | gain
    write(mx::BIOZ_CFG5, (uint8_t)(r.ahpfCode << 4) | BIOZ_GAIN_CODE);
    freqIdx_ = idx;
    return true;
  }

  // Measurement variants used by the engine.
  enum class Setup : uint8_t { Run, CalOffset, CalInPhase, CalQuad };

  // Apply a measurement setup and start I + Q conversions. The datasheet asks
  // for the frequency to be set before the current (patient-safety interlock,
  // p. 90), so the current register is always written last.
  void start(Setup s) {
    stop();
    const bool bist = (s != Setup::Run);
    write(mx::MUX_CFG1, bist ? mx::V_MUX_BIST : mx::V_MUX_RUN);
    write(mx::BIOZ_CFG6, s == Setup::CalOffset ? (mx::V_BIOZ_CFG6 | mx::CFG6_DRV_RESET) : mx::V_BIOZ_CFG6);
    uint8_t c7 = mx::V_BIOZ_CFG7;
    if (s == Setup::CalInPhase) c7 |= mx::CFG7_Q_CLK_PH;   // both channels in phase
    if (s == Setup::CalQuad)    c7 |= mx::CFG7_I_CLK_PH;   // both channels in quadrature
    write(mx::BIOZ_CFG7, c7);
    write(mx::BIOZ_CFG3, s == Setup::CalOffset ? mx::V_CURRENT_MIN : mx::V_CURRENT_RUN);
    cfg3Read_ = read(mx::BIOZ_CFG3);
    currentClamped_ = (s != Setup::CalOffset) && (cfg3Read_ != mx::V_CURRENT_RUN);
    flushFifo();
    // Written from the value setFrequency() programmed, not read-modify-write:
    // one bad SPI read here used to leave wrong OSR bits or I/Q off (stream stall).
    write(mx::BIOZ_CFG1, cfg1_ | mx::CFG1_I_EN | mx::CFG1_Q_EN);
    running_ = true;
  }

  // Stop I/Q conversions (drive off). Bandgap and PLL stay on so the next
  // start is fast; the datasheet recommends keeping the bandgap on.
  void stop() {
    write(mx::BIOZ_CFG1, cfg1_);                    // I_EN = Q_EN = 0, bandgap on
    flushFifo();
    running_ = false;
  }

  bool running() const { return running_; }
  uint8_t freqIdx() const { return freqIdx_; }
  bool currentClamped() const { return currentClamped_; }
  uint8_t cfg3Readback() const { return cfg3Read_; }     // BioZ Cfg 3 as read after start()
  // SPI clock (Hz). Starts at BIOZ_SPI_HZ; the SPIHZ command changes it at run time
  // to test a marginal SDO path (TXB0104) at different speeds.
  void setSpiHz(uint32_t hz) { spiHz_ = hz; }
  uint32_t spiHz() const { return spiHz_; }

  // SPI link test: reads PART_ID n times and does n write/read-back checks on
  // BIOZ_LO_THR (0x26, unused by this firmware; its value is restored).
  // Counts the reads that came back wrong. Any error = unreliable wiring.
  void spiTest(uint16_t n, uint16_t &badId, uint16_t &badWr) {
    static const uint8_t pat[4] = {0x55, 0xAA, 0x00, 0xFF};
    badId = badWr = 0;
    const uint8_t keep = read(mx::BIOZ_LO_THR);
    for (uint16_t k = 0; k < n; k++) {
      if (read(mx::PART_ID) != mx::PART_ID_VALUE) badId++;
      write(mx::BIOZ_LO_THR, pat[k & 3]);
      if (read(mx::BIOZ_LO_THR) != pat[k & 3]) badWr++;
    }
    write(mx::BIOZ_LO_THR, keep);
  }

  // Drive electrode out-of-range flag (reading Status 2 clears it).
  bool electrodeOff() { return (read(mx::STATUS2) & mx::ST2_DRV_OOR) != 0; }

  // ------------------------------------------------------------------ FIFO ---
  uint16_t fifoCount() {
    uint8_t c1 = read(mx::FIFO_CNT1), c2 = read(mx::FIFO_CNT2);
    uint16_t n = (uint16_t)((c1 & 0x80) << 1) | c2;  // FIFO_DATA_COUNT[8:0]
    return n > 256 ? 0 : n;                          // FIFO holds 256 words: more = bad SPI read
  }

  void flushFifo() { write(mx::FIFO_CFG2, mx::V_FIFO_CFG2 | mx::FIFO_FLUSH); }

  // Burst-read up to maxWords 24-bit FIFO words.
  uint16_t readFifo(uint32_t *words, uint16_t maxWords) {
    uint16_t n = fifoCount();
    if (n > maxWords) n = maxWords;
    if (n == 0) return 0;
    spi_->beginTransaction(SPISettings(spiHz_, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(mx::FIFO_DATA);
    spi_->transfer(0x80);
    for (uint16_t i = 0; i < n; i++) {
      uint32_t b2 = spi_->transfer(0), b1 = spi_->transfer(0), b0 = spi_->transfer(0);
      words[i] = (b2 << 16) | (b1 << 8) | b0;
    }
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();
    return n;
  }

  // FIFO word -> tag (bits 23:20) and signed 20-bit value (bits 19:0)
  static uint8_t tagOf(uint32_t w) { return (uint8_t)(w >> 20) & 0x0F; }
  static int32_t valueOf(uint32_t w) {
    int32_t v = (int32_t)(w & 0xFFFFF);
    if (v & 0x80000) v -= 0x100000;                  // sign-extend 20-bit two's complement
    return v;
  }
  // FIFO tags: 0x1 BioZ I, 0x2 BioZ Q, 0xE marker. Anything else (0xF = invalid
  // data, or a tag damaged by a bad SPI read) is rejected by the engine.
  static constexpr uint8_t TAG_I = 0x1, TAG_Q = 0x2, TAG_MARKER = 0xE;

  // Counts -> Ohm for sine-wave current drive (datasheet p. 38):
  //   Z = counts x VREF / (2^19 x GAIN x 2/pi x I_peak)
  static float countsToOhm(float counts) {
    return counts * BIOZ_VREF_V / (524288.0f * BIOZ_GAIN_VV * (2.0f / PI) * BIOZ_IPK_A);
  }

  // ------------------------------------------------------- raw register IO ---
  uint8_t read(uint8_t reg) {
    spi_->beginTransaction(SPISettings(spiHz_, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(reg);
    spi_->transfer(0x80);
    uint8_t v = spi_->transfer(0x00);
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();
    return v;
  }
  void write(uint8_t reg, uint8_t val) {
    spi_->beginTransaction(SPISettings(spiHz_, MSBFIRST, SPI_MODE0));
    digitalWrite(cs_, LOW);
    spi_->transfer(reg);
    spi_->transfer(0x00);
    spi_->transfer(val);
    digitalWrite(cs_, HIGH);
    spi_->endTransaction();
  }

 private:
  SPIClass *spi_ = nullptr;
  uint8_t cs_ = 0;
  bool found_ = false, extClock_ = true, pllOn_ = false, running_ = false;
  bool currentClamped_ = false;
  uint8_t cfg3Read_ = 0;
  uint8_t cfg1_ = mx::CFG1_BG_EN;                    // BioZ Cfg 1 as last programmed (I/Q off)
  uint32_t spiHz_ = BIOZ_SPI_HZ;
  uint16_t pllMdiv_ = 0xFFFF;
  uint8_t freqIdx_ = 0, partId_ = 0;
  int8_t bistErr_ = 0;

  bool waitLock() {
    uint32_t t0 = millis();
    while (millis() - t0 < BIOZ_PLL_TIMEOUT_MS) {
      if (read(mx::STATUS1) & mx::ST1_FREQ_LOCK) return true;
      delay(1);
    }
    return false;
  }
};
