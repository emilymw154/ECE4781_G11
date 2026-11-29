// =============================================================================
//  resp_rate.h  -  breathing rate from any slowly "breathing" signal
//  (accelerometer axis in g, or impedance in ohms).
//
//  Method: band-pass the signal to roughly 0.03-0.4 Hz, count upward zero
//  crossings (with hysteresis so noise is not counted), and average the time
//  between the last few breaths.
// =============================================================================
#pragma once
#include <Arduino.h>
#include "config.h"

class RespRate {
 public:
  // sampleHz: how often update() is called.  noiseFloor: signal (same unit as
  // the input) below which nothing is counted.
  void begin(float sampleHz, float noiseFloor) {
    const float dt = 1.0f / sampleHz;
    aFast_ = dt / (0.4f + dt);     // low-pass,  ~0.4 Hz
    aSlow_ = dt / (5.0f + dt);     // baseline,  ~0.03 Hz
    aPow_  = dt / (10.0f + dt);    // signal-strength tracker
    floor_ = noiseFloor;
    reset();
  }

  void reset() {
    primed_ = armed_ = false;
    power_ = 0; count_ = 0; lastBreathMs_ = 0;
  }

  void update(float x, uint32_t nowMs) {
    if (!primed_) { fast_ = slow_ = x; primed_ = true; }
    fast_ += aFast_ * (x - fast_);
    slow_ += aSlow_ * (x - slow_);
    const float bp = fast_ - slow_;                 // band-passed signal
    power_ += aPow_ * (bp * bp - power_);

    const float rms = sqrtf(power_);
    if (rms < floor_) return;                       // too small to be breathing
    const float thr = 0.3f * rms;
    if (bp < -thr) {
      armed_ = true;
    } else if (armed_ && bp > thr) {                // one breath completed
      armed_ = false;
      onBreath(nowMs);
    }
  }

  // Breaths per minute, or NAN when there is no steady breathing signal.
  float bpm(uint32_t nowMs) const {
    if (count_ < 3 || nowMs - lastBreathMs_ > 15000) return NAN;
    uint32_t sum = 0;
    for (uint8_t i = 0; i < count_; i++) sum += interval_[i];
    return 60000.0f * count_ / sum;
  }

  float power() const { return power_; }            // used to pick the best axis

 private:
  void onBreath(uint32_t nowMs) {
    if (lastBreathMs_ != 0) {
      const uint32_t dtMs = nowMs - lastBreathMs_;
      if (dtMs >= 60000UL / RESP_MAX_BPM && dtMs <= 60000UL / RESP_MIN_BPM) {
        interval_[next_] = dtMs;
        next_ = (next_ + 1) % kKeep;
        if (count_ < kKeep) count_++;
      } else {
        count_ = 0;                                 // implausible gap: start over
      }
    }
    lastBreathMs_ = nowMs;
  }

  static const uint8_t kKeep = 6;                   // breaths averaged
  float aFast_ = 0, aSlow_ = 0, aPow_ = 0, floor_ = 0;
  float fast_ = 0, slow_ = 0, power_ = 0;
  bool primed_ = false, armed_ = false;
  uint32_t interval_[kKeep] = {0};
  uint8_t count_ = 0, next_ = 0;
  uint32_t lastBreathMs_ = 0;
};
