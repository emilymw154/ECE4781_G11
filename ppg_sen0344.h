// =============================================================================
//  ppg_sen0344.h  -  DFRobot SEN0344 V2.0 (MAX30102 + on-board MCU)
//
//  The board's own processor runs the heart-rate / SpO2 algorithm and reports
//  finished numbers every 4 seconds. It does NOT expose the raw light waveform.
//
//  Needs the Arduino library "DFRobot_BloodOxygen_S" (Library Manager).
// =============================================================================
#pragma once
#include <Arduino.h>
#include <Wire.h>
#include "config.h"

#if ENABLE_PPG
#include <DFRobot_BloodOxygen_S.h>
#endif

class PpgSensor {
 public:
  bool begin() {
#if ENABLE_PPG
    if (!dev_.begin()) return false;
    dev_.sensorStartCollect();
    return true;
#else
    return false;
#endif
  }

  // Latest values; NAN while the board has no valid reading (no finger/skin
  // contact, or still settling).
  void read(float &heartRate, float &spo2) {
    heartRate = spo2 = NAN;
#if ENABLE_PPG
    dev_.getHeartbeatSPO2();
    if (dev_._sHeartbeatSPO2.Heartbeat > 0) heartRate = dev_._sHeartbeatSPO2.Heartbeat;
    if (dev_._sHeartbeatSPO2.SPO2 > 0)      spo2      = dev_._sHeartbeatSPO2.SPO2;
#endif
  }

 private:
#if ENABLE_PPG
  DFRobot_BloodOxygen_S_I2C dev_{&Wire, PPG_I2C_ADDR};
#endif
};
