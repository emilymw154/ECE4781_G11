// =============================================================================
//  protocol.h  -  Bluetooth LE packet format (device <-> Python GUI)
//
//  The Python side mirrors this file in gui/protocol.py. Change both together.
//
//  One GATT service with two characteristics:
//    DATA  (notify)  device -> GUI   binary packets described below
//    CMD   (write)   GUI -> device   plain ASCII text commands, e.g. "BUF 500"
//                                    BioZ drive: "BIOZ ON" / "BIOZ OFF" (off at boot)
//
//  Every DATA packet starts with the same 8-byte header (little-endian):
//    u8  type      packet type (PKT_* below)
//    u8  version   PROTOCOL_VERSION
//    u16 seq       counts up by one per packet; a jump = packets lost (gap)
//    u32 t_ms      device time in ms since boot (first sample, or "now")
//
//  Samples inside a batch carry a u16 offset in ms from t_ms, so each sample
//  keeps its real sampling time even though it is sent later in a batch.
// =============================================================================
#pragma once
#include <Arduino.h>

#define PROTOCOL_VERSION 1

#define BLE_SERVICE_UUID "6e0a0001-7b3c-4f0e-9c1a-2b5d0c0ffee1"
#define BLE_DATA_UUID    "6e0a0002-7b3c-4f0e-9c1a-2b5d0c0ffee1"
#define BLE_CMD_UUID     "6e0a0003-7b3c-4f0e-9c1a-2b5d0c0ffee1"

enum PacketType : uint8_t {
  PKT_STATUS  = 0x01,  // settings + state, once per second and after every command
  PKT_ACCEL   = 0x02,  // accelerometer batch
  PKT_BIOZ    = 0x03,  // BioZ I/Q stream batch (one frequency)
  PKT_VITALS  = 0x04,  // SEN0344 heart rate / SpO2
  PKT_PPGRAW  = 0x05,  // MAX30102 raw red / IR batch
  PKT_SWEEP   = 0x06,  // one point of a multi-frequency sweep
  PKT_CAL     = 0x07,  // calibration coefficients for one frequency
  PKT_LOG     = 0x08,  // human-readable text message
  PKT_INFO    = 0x09,  // static device info + frequency table
};

#pragma pack(push, 1)
struct PktHeader {
  uint8_t  type;
  uint8_t  version;
  uint16_t seq;
  uint32_t tMs;
};

// Status flag bits (PktStatus.flags)
enum StatusFlags : uint16_t {
  ST_ACCEL_OK      = 1 << 0,
  ST_PPG_OK        = 1 << 1,
  ST_BIOZ_OK       = 1 << 2,
  ST_CAL_VALID     = 1 << 3,
  ST_ACCEL_TRIG    = 1 << 4,   // current recording was started/extended by motion
  ST_BIOZ_RUNNING  = 1 << 5,
  ST_ELECTRODE_OFF = 1 << 6,   // MAX30009 DRV_OOR: a drive electrode looks disconnected
  ST_PPG_RAW       = 1 << 7,   // firmware built with USE_MAX30102_RAW
  ST_MOTION_NOW    = 1 << 8,   // motion RMS above threshold right now
  ST_PPG_RUNNING   = 1 << 9,
  ST_CAL_RUNNING   = 1 << 10,
  ST_SWEEP_RUNNING = 1 << 11,
  ST_EXT_CLOCK     = 1 << 12,  // PLL locked to the EV kit's 32.768 kHz oscillator
  ST_BIOZ_ENABLED  = 1 << 13,  // user turned BioZ ON (command BIOZ ON); off at every boot
};

// Recording state (PktStatus.recState)
enum RecState : uint8_t {
  REC_DEMO      = 0,   // Demo mode: everything always on
  REC_IDLE      = 1,   // Use mode, between recordings (accelerometer only)
  REC_SCHEDULED = 2,   // Use mode, timed 5-min recording
  REC_TRIGGERED = 3,   // Use mode, recording started or extended by motion
};

struct PktStatus {        // 8 + 40 = 48 bytes
  PktHeader h;
  uint8_t  mode;          // 0 demo, 1 use
  uint8_t  recState;      // RecState
  uint16_t flags;         // StatusFlags
  uint16_t bufferMs;
  uint16_t sampleHzSet;   // requested sample rate, Hz
  float    accelHz;       // actual accelerometer output rate
  float    biozHz;        // actual BioZ output rate (after averaging)
  uint16_t motionThrMg;
  uint16_t motionRmsMg;   // live motion RMS
  uint16_t quietS;        // seconds the motion has been below threshold
  uint16_t nextRecS;      // Use mode: seconds until the next scheduled recording
  uint16_t usePeriodMin;
  uint16_t useRecordMin;
  uint16_t useQuietMin;
  uint16_t sweepPeriodS;
  uint16_t motionEvents;  // rising edges of the motion detector since boot
  uint8_t  biozFreqIdx;   // frequency currently streaming (0xFF = none)
  uint8_t  mtu;           // negotiated ATT MTU - 3, capped at 255
};

struct PktAccelSample { uint16_t dtMs; int16_t x, y, z; };          // milli-g
struct PktBiozSample  { uint16_t dtMs; float i, q; };              // mean ADC counts
struct PktPpgSample   { uint16_t dtMs; uint32_t red, ir; };        // raw 18-bit counts

struct PktVitals {
  PktHeader h;
  int16_t hrBpm;          // -1 = no valid reading
  int16_t spo2Pct;        // -1 = no valid reading
};

struct PktSweep {
  PktHeader h;
  uint16_t sweepId;       // all points of one sweep share this id
  uint8_t  freqIdx;
  uint8_t  last;          // 1 on the final point of the sweep
  float    freqHz;
  float    i, q;          // mean ADC counts
  uint16_t nAvg;          // number of I/Q pairs averaged
};

struct PktCal {           // calibration result for one frequency (datasheet p. 46-47)
  PktHeader h;
  uint8_t  freqIdx;
  uint8_t  ok;
  float    freqHz;
  float    rcalOhm;       // actual on-chip resistor value used
  float    iOff, qOff;    // offsets, Ohm
  float    iCoef, qCoef;  // magnitude coefficients (dimensionless)
  float    iPhDeg, qPhDeg;// phase coefficients, degrees
};

struct PktInfoFreq { float freqHz; float srHz; };
struct PktInfo {
  PktHeader h;
  char     fw[8];
  uint8_t  partId;        // MAX30009 part ID (0x42 expected, 0 = not found)
  int8_t   bistErr;       // register 0x44
  uint8_t  numFreqs;
  uint8_t  primaryIdx;
  float    ipkA;          // drive current, A peak
  float    gainVV;
  float    vrefV;
  PktInfoFreq freqs[8];
};
#pragma pack(pop)
