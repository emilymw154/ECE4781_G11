// =============================================================================
//  scheduler.h  -  decides when BioZ and PPG run (Demo mode vs Use mode)
//
//  Demo mode   everything runs nonstop; a frequency sweep every sweep period.
//
//  Use mode    saves power for an overnight recording:
//              IDLE       accelerometer only.
//              SCHEDULED  every usePeriod minutes, BioZ + PPG record for
//                         useRecord minutes (5 of every 30 by default).
//              TRIGGERED  motion above the threshold wakes BioZ + PPG at once
//                         (and upgrades a scheduled recording). Recording
//                         continues until motion has stayed below the
//                         threshold for useQuiet minutes (2 by default), then
//                         returns to the timer schedule.
//              Every recording starts with a sweep, then sweeps every sweep
//              period. The CSV marks TRIGGERED data with accel_triggered = 1.
// =============================================================================
#pragma once
#include <Arduino.h>
#include "protocol.h"

struct Settings {
  uint8_t  mode = DEFAULT_MODE;            // 0 demo, 1 use
  uint16_t bufferMs = DEFAULT_BUFFER_MS;
  uint16_t sampleHz = DEFAULT_SAMPLE_HZ;
  uint16_t motionThrMg = DEFAULT_MOTION_THR_MG;
  uint16_t usePeriodMin = DEFAULT_USE_PERIOD_MIN;
  uint16_t useRecordMin = DEFAULT_USE_RECORD_MIN;
  uint16_t useQuietMin = DEFAULT_USE_QUIET_MIN;
  uint16_t sweepPeriodS = DEFAULT_SWEEP_PERIOD_S;
};

class Scheduler {
 public:
  // Outputs read by the main loop
  bool wantBioz() const { return state_ != REC_IDLE; }
  bool wantPpg() const  { return state_ != REC_IDLE; }
  bool wantSweep() { bool w = sweepDue_; sweepDue_ = false; return w; }
  // Drop a pending sweep and restart the sweep-period timer (used on BIOZ ON).
  void clearSweep(uint32_t nowMs) { sweepDue_ = false; lastSweepMs_ = nowMs; }
  RecState state() const { return state_; }
  bool accelTriggered() const { return state_ == REC_TRIGGERED; }

  uint16_t nextRecS(uint32_t nowMs) const {
    if (state_ != REC_IDLE) return 0;
    int32_t s = (int32_t)(nextSchedMs_ - nowMs) / 1000;
    return (uint16_t)constrain(s, 0, 65535);
  }

  // Call when the mode changes (also at boot).
  void reset(const Settings &s, uint32_t nowMs) {
    if (s.mode == 0) { enter(REC_DEMO, nowMs); return; }
    nextSchedMs_ = nowMs;                    // first scheduled recording starts now
    enter(REC_IDLE, nowMs);
  }

  void update(const Settings &s, bool motion, uint32_t quietS, uint32_t nowMs) {
    const uint32_t recMs = (uint32_t)s.useRecordMin * 60000UL;
    const uint32_t perMs = (uint32_t)s.usePeriodMin * 60000UL;
    const uint32_t quietNeedS = (uint32_t)s.useQuietMin * 60UL;

    switch (state_) {
      case REC_DEMO:
        break;
      case REC_IDLE:
        if (motion) enter(REC_TRIGGERED, nowMs);
        else if ((int32_t)(nowMs - nextSchedMs_) >= 0) {
          schedEndMs_ = nowMs + recMs;
          nextSchedMs_ += perMs;
          if ((int32_t)(nowMs - nextSchedMs_) >= 0) nextSchedMs_ = nowMs + perMs;  // catch up
          enter(REC_SCHEDULED, nowMs);
        }
        break;
      case REC_SCHEDULED:
        if (motion) enter(REC_TRIGGERED, nowMs);
        else if ((int32_t)(nowMs - schedEndMs_) >= 0) enter(REC_IDLE, nowMs);
        break;
      case REC_TRIGGERED:
        if (!motion && quietS >= quietNeedS) {
          // Back to the timer schedule: finish a scheduled window if one is open.
          if ((int32_t)(nowMs - schedEndMs_) < 0) enter(REC_SCHEDULED, nowMs);
          else enter(REC_IDLE, nowMs);
        }
        break;
    }

    // Sweeps: at the start of each recording, then every sweep period.
    if (state_ != REC_IDLE && s.sweepPeriodS > 0 &&
        nowMs - lastSweepMs_ >= (uint32_t)s.sweepPeriodS * 1000UL) {
      sweepDue_ = true;
      lastSweepMs_ = nowMs;
    }
  }

 private:
  RecState state_ = REC_DEMO;
  uint32_t nextSchedMs_ = 0, schedEndMs_ = 0, lastSweepMs_ = 0;
  bool sweepDue_ = false;

  void enter(RecState s, uint32_t nowMs) {
    bool starting = (state_ == REC_IDLE || s == REC_DEMO) && s != REC_IDLE;
    state_ = s;
    if (starting) { sweepDue_ = true; lastSweepMs_ = nowMs; }
  }
};
