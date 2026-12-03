// =============================================================================
//  bioz_engine.h  -  runs the MAX30009 without ever blocking the main loop
//
//  Three kinds of work, all non-blocking:
//
//  1) STREAM   continuous I/Q samples at the primary frequency (50 kHz).
//              This is the breathing / neck-fluid channel. Raw samples
//              (195.25 per second) are averaged in groups of N to give the
//              output rate chosen on the GUI Home tab.
//
//  2) SWEEP    a short visit to every frequency in BIOZ_FREQS (5, 50, 100,
//              200 kHz): settle, then average. Low-frequency current flows
//              mostly around cells (extracellular water, ECW); high-frequency
//              current also crosses cell membranes (ECW + intracellular water,
//              ICW). Comparing the two separates the fluid compartments.
//
//  3) CAL      the datasheet's 6-step I/Q calibration (p. 46-47) at every
//              frequency, using the on-chip 600 Ohm resistor:
//                a) offset   : drive shorted (DRV_RESET), minimum current
//                b) in-phase : both demodulators in phase   (Q_CLK_PHASE = 1)
//                c) quadrature: both demodulators in quadrature (I_CLK_PHASE = 1)
//              The coefficients are saved in flash and sent to the GUI, which
//              applies them (gui/processing.py: apply_calibration).
//
//  Work is a queue of "jobs". Each job reconfigures the chip, throws away
//  data for BIOZ_SETTLE_MS while the filters settle, then collects data.
//  When the queue is empty the engine returns to streaming (if wanted).
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include "config.h"
#include "max30009.h"

struct BiozCal {
  bool  valid = false;
  float iOff = 0, qOff = 0;           // Ohm
  float iCoef = 1, qCoef = 1;         // magnitude coefficients
  float iPhDeg = 0, qPhDeg = 0;       // phase coefficients, degrees
};

class BiozEngine {
 public:
  // Callbacks into the BLE layer (set by the main sketch)
  void (*onStreamSample)(uint32_t tMs, uint8_t freqIdx, float i, float q) = nullptr;
  void (*onSweepPoint)(uint32_t tMs, uint16_t sweepId, uint8_t freqIdx, bool last,
                       float i, float q, uint16_t n) = nullptr;
  void (*onCal)(uint32_t tMs, uint8_t freqIdx, const BiozCal &c, float rcal) = nullptr;
  void (*onLog)(const char *msg) = nullptr;

  bool begin(Max30009 *chip) {
    chip_ = chip;
    loadCal();
    return chip_->found();
  }

  // ------------------------------------------------------------- control ---
  void setStreaming(bool on) { wantStream_ = on; }
  bool streamingWanted() const { return wantStream_; }

  // Output rate requested from the GUI; the engine averages N raw samples.
  void setOutputHz(float hz) {
    float sr = Max30009::sampleHz(BIOZ_PRIMARY_FREQ);
    avgN_ = (uint16_t)max(1L, lroundf(sr / max(hz, 0.1f)));
  }
  float outputHz() const { return Max30009::sampleHz(BIOZ_PRIMARY_FREQ) / avgN_; }

  void requestSweep() {
    if (sweepQueued_) return;
    sweepQueued_ = true;
    sweepId_++;
    for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++) push({Kind::Sweep, f});
  }

  void requestCal() {
    calRunning_ = true;
    for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++) {
      push({Kind::CalOffset, f});
      push({Kind::CalInPhase, f});
      push({Kind::CalQuad, f});
    }
  }

  // Drop queued sweep points and stop a sweep point in progress (BIOZ OFF).
  // Calibration jobs are kept: they use the on-chip resistor, not the electrodes.
  void abortSweeps() {
    Job keep[kQMax]; uint8_t n = 0;
    for (uint8_t k = 0; k < qLen_; k++) {
      Job j = q_[(qHead_ + k) % kQMax];
      if (j.kind != Kind::Sweep) keep[n++] = j;
    }
    qHead_ = 0; qLen_ = n;
    for (uint8_t k = 0; k < n; k++) q_[k] = keep[k];
    if (job_.kind == Kind::Sweep) {
      chip_->stop();
      job_ = {Kind::None, 0};
      phase_ = Phase::Idle;
    }
    sweepQueued_ = false;
  }

  bool calValid() const {
    for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++) if (!cal_[f].valid) return false;
    return true;
  }
  bool calRunning() const { return calRunning_; }
  bool sweepRunning() const { return sweepQueued_; }
  bool streaming() const { return phase_ == Phase::Stream; }
  uint8_t streamFreq() const { return streaming() ? BIOZ_PRIMARY_FREQ : 0xFF; }
  bool busy() const { return qLen_ > 0 || phase_ == Phase::Settle || phase_ == Phase::Collect; }
  const BiozCal &cal(uint8_t f) const { return cal_[f]; }
  bool electrodeOff() const { return electrodeOff_; }
  uint32_t badWords() const { return badWords_; }   // rejected FIFO words since boot

  // ------------------------------------------------------------- service ---
  // Call every loop iteration. Reads the FIFO and advances the job queue.
  void service(uint32_t nowMs) {
    if (!chip_ || !chip_->found()) return;

    // 1) Decide what should be running if the chip is idle.
    if (phase_ == Phase::Idle || phase_ == Phase::Stream) {
      if (qLen_ > 0) {
        beginJob(popFront(), nowMs);
      } else if (wantStream_ && phase_ == Phase::Idle) {
        beginStream(nowMs);
      } else if (!wantStream_ && phase_ == Phase::Stream) {
        chip_->stop();
        phase_ = Phase::Idle;
        electrodeOff_ = false;           // no drive, so no lead-off information
      }
    }
    if (phase_ == Phase::Idle) return;

    // 2) Pull everything out of the FIFO (it holds 256 words = 0.65 s at 195 sps).
    uint16_t n = chip_->readFifo(fifo_, kFifoMax);
    float srHz = Max30009::sampleHz(chip_->freqIdx());
    // Each I/Q pair is 2 words. The newest pair was sampled "now"; earlier ones
    // are spaced 1/SR apart. Count the pairs first to back-date their times.
    // Bad-sample rejection (a rare wrong SPI read can corrupt a word):
    //  - only tags I (0x1), Q (0x2) and marker (0xE) are valid; any other tag
    //    (including 0xF "invalid data") is dropped and counted;
    //  - words must alternate I, Q. A Q with no I before it is dropped; an I
    //    followed by another I drops the first one (resync to the newest I).
    uint16_t pairs = 0;
    for (uint16_t k = 0; k < n; k++) if (Max30009::tagOf(fifo_[k]) == Max30009::TAG_Q) pairs++;
    uint16_t pairIdx = 0;
    for (uint16_t k = 0; k < n; k++) {
      uint8_t tag = Max30009::tagOf(fifo_[k]);
      if (tag == Max30009::TAG_I) {
        if (havePendI_) badWords_++;                 // previous I never got its Q
        pendI_ = Max30009::valueOf(fifo_[k]); havePendI_ = true;
      } else if (tag == Max30009::TAG_Q) {
        if (!havePendI_) { badWords_++; continue; }  // Q without an I: out of order
        int32_t q = Max30009::valueOf(fifo_[k]);
        uint32_t t = nowMs - (uint32_t)((pairs - 1 - min<uint16_t>(pairIdx, pairs - 1)) * 1000.0f / srHz);
        pairIdx++;
        havePendI_ = false;
        handlePair(t, (float)pendI_, (float)q);
      } else if (tag != Max30009::TAG_MARKER) {
        badWords_++;                                 // not a valid tag
      }
    }
    if (pairs > 0) lastDataMs_ = nowMs;

    // Stream watchdog: the chip makes ~195 pairs/s, so 1 s without any means the
    // conversion stopped (e.g. a register write lost on the SPI link). Restart it.
    if (phase_ == Phase::Stream && nowMs - lastDataMs_ > 1000) {
      log("BioZ: no stream data for 1 s, restarting the 50 kHz stream");
      beginStream(nowMs);
      return;
    }

    // 3) Phase timing.
    if (phase_ == Phase::Settle && nowMs - phaseStart_ >= BIOZ_SETTLE_MS) {
      phase_ = (job_.kind == Kind::None) ? Phase::Stream : Phase::Collect;
      phaseStart_ = nowMs;
      sumI_ = sumQ_ = 0; sumN_ = 0;
    } else if (phase_ == Phase::Collect) {
      uint32_t need = isCal(job_.kind) ? BIOZ_CAL_AVG_MS : BIOZ_SWEEP_AVG_MS;
      if (nowMs - phaseStart_ >= need) finishJob(nowMs);
    }

    // 4) Electrode check once a second while the drive runs.
    if (phase_ == Phase::Stream && nowMs - lastLeadCheck_ >= 1000) {
      lastLeadCheck_ = nowMs;
      electrodeOff_ = chip_->electrodeOff();
    }
  }

 private:
  enum class Kind : uint8_t { None, Sweep, CalOffset, CalInPhase, CalQuad };
  enum class Phase : uint8_t { Idle, Settle, Collect, Stream };
  struct Job { Kind kind; uint8_t freq; };

  static constexpr uint16_t kFifoMax = 256;
  static constexpr uint8_t kQMax = 3 * 8 + 8;

  Max30009 *chip_ = nullptr;
  uint32_t fifo_[kFifoMax];
  Job q_[kQMax];
  uint8_t qHead_ = 0, qLen_ = 0;
  Job job_{Kind::None, 0};
  Phase phase_ = Phase::Idle;
  uint32_t phaseStart_ = 0, lastLeadCheck_ = 0, lastDataMs_ = 0;
  bool wantStream_ = false, sweepQueued_ = false, calRunning_ = false, electrodeOff_ = false;
  uint16_t sweepId_ = 0, avgN_ = 4;

  int32_t pendI_ = 0; bool havePendI_ = false;
  double sumI_ = 0, sumQ_ = 0; uint32_t sumN_ = 0;          // job averaging
  double strI_ = 0, strQ_ = 0; uint16_t strN_ = 0;          // stream averaging
  float medI_[3] = {0, 0, 0}, medQ_[3] = {0, 0, 0};          // stream median-of-3 history
  uint8_t medK_ = 0, medN_ = 0;
  uint32_t badWords_ = 0;                                   // FIFO words rejected since boot
  static float median3(float a, float b, float c) {
    return max(min(a, b), min(max(a, b), c));
  }

  // Calibration scratch (Ohm) and results
  float offI_[8], offQ_[8], inI_[8], inQ_[8];
  BiozCal cal_[8];

  static bool isCal(Kind k) { return k == Kind::CalOffset || k == Kind::CalInPhase || k == Kind::CalQuad; }

  void push(Job j) { if (qLen_ < kQMax) q_[(qHead_ + qLen_++) % kQMax] = j; }
  Job popFront() { Job j = q_[qHead_]; qHead_ = (qHead_ + 1) % kQMax; qLen_--; return j; }

  void reconfigure(uint8_t freq, Max30009::Setup s, uint32_t nowMs) {
    chip_->stop();
    if (!chip_->setFrequency(freq)) log("BioZ: PLL did not lock");
    chip_->start(s);
    if (chip_->currentClamped()) {
      // Wrote V_CURRENT_RUN to BioZ Cfg 3 but read something else back. If only
      // the VDRV_MAG [5:4] / IDRV_RGE [3:2] fields changed, the chip's own
      // current-vs-frequency safety limit lowered the current. If any other bit
      // changed, the SPI read (or the write) went wrong, not the chip.
      const uint8_t rb = chip_->cfg3Readback();
      const bool onlyCurrentBits = ((rb ^ mx::V_CURRENT_RUN) & 0xC3) == 0;
      char m[110];
      snprintf(m, sizeof(m), "BioZ %.0f kHz: drive current reg wrote 0x%02X, read 0x%02X (%s)",
               Max30009::freqHz(freq) / 1000.0f, mx::V_CURRENT_RUN, rb,
               onlyCurrentBits ? "chip safety limit lowered the current" : "looks like an SPI error");
      log(m);
    }
    havePendI_ = false;
    strI_ = strQ_ = 0; strN_ = 0;
    medN_ = 0; medK_ = 0;
    phase_ = Phase::Settle;
    phaseStart_ = nowMs;
    lastDataMs_ = nowMs;
  }

  void beginStream(uint32_t nowMs) {
    job_ = {Kind::None, BIOZ_PRIMARY_FREQ};
    reconfigure(BIOZ_PRIMARY_FREQ, Max30009::Setup::Run, nowMs);
  }

  void beginJob(Job j, uint32_t nowMs) {
    job_ = j;
    Max30009::Setup s = Max30009::Setup::Run;
    if (j.kind == Kind::CalOffset)  s = Max30009::Setup::CalOffset;
    if (j.kind == Kind::CalInPhase) s = Max30009::Setup::CalInPhase;
    if (j.kind == Kind::CalQuad)    s = Max30009::Setup::CalQuad;
    reconfigure(j.freq, s, nowMs);
  }

  void handlePair(uint32_t t, float i, float q) {
    if (phase_ == Phase::Collect) { sumI_ += i; sumQ_ += q; sumN_++; }
    else if (phase_ == Phase::Stream) {
      // Median of the last 3 raw pairs (I and Q separately) before averaging:
      // one corrupted value is replaced by its neighbours instead of becoming
      // a spike. Breathing and pulse are far slower than 195 pairs/s, so the
      // signal itself is unchanged.
      medI_[medK_] = i; medQ_[medK_] = q; medK_ = (medK_ + 1) % 3;
      if (medN_ < 3) medN_++;
      if (medN_ == 3) { i = median3(medI_[0], medI_[1], medI_[2]); q = median3(medQ_[0], medQ_[1], medQ_[2]); }
      strI_ += i; strQ_ += q;
      if (++strN_ >= avgN_) {
        if (onStreamSample) onStreamSample(t, BIOZ_PRIMARY_FREQ, (float)(strI_ / strN_), (float)(strQ_ / strN_));
        strI_ = strQ_ = 0; strN_ = 0;
      }
    }
    // Settle phase: data discarded on purpose.
  }

  void finishJob(uint32_t nowMs) {
    float mi = sumN_ ? (float)(sumI_ / sumN_) : NAN;
    float mq = sumN_ ? (float)(sumQ_ / sumN_) : NAN;
    uint8_t f = job_.freq;

    if (job_.kind == Kind::Sweep) {
      bool last = true;
      for (uint8_t k = 0; k < qLen_; k++) if (q_[(qHead_ + k) % kQMax].kind == Kind::Sweep) last = false;
      if (onSweepPoint) onSweepPoint(nowMs, sweepId_, f, last, mi, mq, (uint16_t)min<uint32_t>(sumN_, 65535));
      if (last) sweepQueued_ = false;
    } else if (job_.kind == Kind::CalOffset) {
      // Step 2: offsets in Ohm, converted with the INTENDED measurement current
      // (datasheet step 2.5), even though the drive was at minimum.
      offI_[f] = Max30009::countsToOhm(mi);
      offQ_[f] = Max30009::countsToOhm(mq);
    } else if (job_.kind == Kind::CalInPhase) {
      inI_[f] = Max30009::countsToOhm(mi);
      inQ_[f] = Max30009::countsToOhm(mq);
    } else if (job_.kind == Kind::CalQuad) {
      computeCal(f, Max30009::countsToOhm(mi), Max30009::countsToOhm(mq), nowMs);
    }

    job_ = {Kind::None, 0};
    phase_ = Phase::Idle;
    chip_->stop();
    if (calRunning_ && qLen_ == 0) { calRunning_ = false; saveCal(); log("BioZ: calibration finished"); }
  }

  // Steps 5 and 6 of the datasheet calibration (p. 46-47).
  void computeCal(uint8_t f, float quadI, float quadQ, uint32_t nowMs) {
    const float rcal = chip_->bistOhms();
    const float iCalIn = inI_[f] - offI_[f], qCalIn = inQ_[f] - offQ_[f];
    const float iCalQuad = quadI - offI_[f],  qCalQuad = quadQ - offQ_[f];
    BiozCal &c = cal_[f];
    c.iOff = offI_[f];
    c.qOff = offQ_[f];
    c.iCoef = sqrtf(iCalIn * iCalIn + iCalQuad * iCalQuad) / rcal;
    c.qCoef = sqrtf(qCalIn * qCalIn + qCalQuad * qCalQuad) / rcal;
    // Datasheet formulas, written exactly as printed (arctan of a ratio):
    //   I_phase = arctan(I_cal_quad / I_cal_in)
    //   Q_phase = arctan(-Q_cal_quad / -Q_cal_in)
    c.iPhDeg = atanf(iCalQuad / iCalIn) * 180.0f / PI;
    c.qPhDeg = atanf((-qCalQuad) / (-qCalIn)) * 180.0f / PI;
    c.valid = isfinite(c.iCoef) && isfinite(c.qCoef) && c.iCoef > 0.2f && c.qCoef > 0.2f &&
              c.iCoef < 5.0f && c.qCoef < 5.0f;
    if (!c.valid) {
      // The coefficients compare the measured on-chip resistor with its known
      // value (rcal), so 1.0 is ideal. The electrodes / external load are
      // switched out during calibration and do not affect this check.
      char m[110];
      snprintf(m, sizeof(m), "BioZ cal %.0f kHz out of range: Icoef=%.3f Qcoef=%.3f (ok 0.2-5)",
               Max30009::freqHz(f) / 1000.0f, c.iCoef, c.qCoef);
      log(m);
    }
    if (onCal) onCal(nowMs, f, c, rcal);
  }

  // ------------------------------------------- calibration kept in flash ---
  // The key includes everything that changes the coefficients, so a firmware
  // change of current, gain or frequency table forces a new calibration.
  uint32_t calKey() const {
    uint32_t k = 2166136261u;                              // FNV-1a hash
    auto mix = [&](uint32_t v) { k = (k ^ v) * 16777619u; };
    mix(BIOZ_IDRV_RGE); mix(BIOZ_VDRV_MAG); mix(BIOZ_GAIN_CODE); mix(BIOZ_NUM_FREQS);
    for (uint8_t f = 0; f < BIOZ_NUM_FREQS; f++) {
      const BiozFreqRow &r = BIOZ_FREQS[f];
      mix(r.mdiv); mix(r.kdivCode); mix(r.ndivCode); mix(r.dacOsrCode); mix(r.adcOsrCode); mix(r.ahpfCode);
    }
    return k;
  }
  void saveCal() {
    Preferences p;
    if (!p.begin("bioz", false)) return;
    p.putUInt("key", calKey());
    p.putBytes("cal", cal_, sizeof(BiozCal) * BIOZ_NUM_FREQS);
    p.end();
  }
  void loadCal() {
    Preferences p;
    if (!p.begin("bioz", true)) return;
    if (p.getUInt("key", 0) == calKey() &&
        p.getBytesLength("cal") == sizeof(BiozCal) * BIOZ_NUM_FREQS)
      p.getBytes("cal", cal_, sizeof(BiozCal) * BIOZ_NUM_FREQS);
    p.end();
  }

  void log(const char *m) { if (onLog) onLog(m); }
};
