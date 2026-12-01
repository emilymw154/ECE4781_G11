// =============================================================================
//  motion.h  -  turns accelerometer samples into "is the wearer moving?"
//
//  Method
//    1) Gravity tracker: a first-order low-pass filter (exponential moving
//       average, time constant MOTION_GRAVITY_TAU_S) follows the slow gravity
//       vector, which only changes when posture changes.
//    2) Dynamic acceleration = sample - gravity estimate. This is movement.
//    3) Motion RMS (root-mean-square, the typical size of the movement) is
//       sqrt( EMA of |dynamic|^2 ) with time constant MOTION_RMS_TAU_S.
//    4) Motion is "on" while RMS > threshold. The threshold is the Home-tab
//       setting in milli-g: a HIGHER number needs MORE movement to trigger.
//
//  Why a threshold at all: a still accelerometer still reports a few milli-g
//  of electronic noise plus breathing and heartbeat wobble (the MMA8452Q noise
//  density is 99 ug/sqrt(Hz) in low-noise mode, datasheet), so "any motion"
//  would always be true.
// =============================================================================
#pragma once
#include <Arduino.h>
#include "config.h"

class MotionDetector {
 public:
  void setThresholdMg(float mg) { thrMg_ = mg; }
  float thresholdMg() const { return thrMg_; }

  // dtS: time since the previous sample in seconds
  void update(float xMg, float yMg, float zMg, float dtS, uint32_t nowMs) {
    if (!init_) { gx_ = xMg; gy_ = yMg; gz_ = zMg; init_ = true; lastAboveMs_ = nowMs - 3600000UL; }
    const float ag = 1.0f - expf(-dtS / MOTION_GRAVITY_TAU_S);   // EMA weight
    gx_ += ag * (xMg - gx_);
    gy_ += ag * (yMg - gy_);
    gz_ += ag * (zMg - gz_);
    const float dx = xMg - gx_, dy = yMg - gy_, dz = zMg - gz_;
    const float ar = 1.0f - expf(-dtS / MOTION_RMS_TAU_S);
    ms_ += ar * ((dx * dx + dy * dy + dz * dz) - ms_);
    rmsMg_ = sqrtf(max(ms_, 0.0f));

    const bool above = rmsMg_ > thrMg_;
    if (above) {
      if (!active_) events_++;                // rising edge = one motion event
      lastAboveMs_ = nowMs;
    }
    active_ = above;
  }

  bool active() const { return active_; }
  float rmsMg() const { return rmsMg_; }
  uint16_t events() const { return events_; }
  // Seconds since the motion RMS was last above the threshold.
  uint32_t quietS(uint32_t nowMs) const { return (nowMs - lastAboveMs_) / 1000; }

 private:
  bool init_ = false, active_ = false;
  float gx_ = 0, gy_ = 0, gz_ = 0, ms_ = 0, rmsMg_ = 0, thrMg_ = DEFAULT_MOTION_THR_MG;
  uint32_t lastAboveMs_ = 0;
  uint16_t events_ = 0;
};
