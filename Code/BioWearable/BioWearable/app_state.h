// =============================================================================
//  app_state.h  -  the data shared between the sensors and the web dashboard
// =============================================================================
#pragma once
#include <Arduino.h>

// Fixed-size history. Every sample gets a running number ("sequence") so the
// web page can ask for "everything after sample N".
template <typename T, size_t N>
struct Ring {
  T items[N];
  uint32_t head = 0;                                   // sequence of the NEXT sample
  void push(const T &v) { items[head % N] = v; head++; }
  uint32_t oldest() const { return head > N ? head - N : 0; }
  const T &at(uint32_t seq) const { return items[seq % N]; }
};

// Average of the last N readings, ignoring missing (NAN) ones.
template <size_t N>
struct RollingAvg {
  float items[N];
  size_t next = 0;
  RollingAvg() { for (size_t i = 0; i < N; i++) items[i] = NAN; }
  void add(float v) { items[next] = v; next = (next + 1) % N; }
  float mean() const {
    float sum = 0; size_t n = 0;
    for (size_t i = 0; i < N; i++) if (!isnan(items[i])) { sum += items[i]; n++; }
    return n ? sum / n : NAN;
  }
};

struct AccelSample { int16_t x, y, z; };               // milli-g
struct BiozPoint   { float magnitude, phase; };        // ohms, degrees

struct AppState {
  // Which parts were found at start-up
  bool accelOk = false, ppgOk = false, biozOk = false;

  // Waveform histories for the graphs
  Ring<AccelSample, 128> accel;                        // ~5 s at 25 Hz
  Ring<BiozPoint, 256>   bioz;                         // ~20 s at 12 Hz

  // Heart rate / SpO2: latest reading and rolling average
  float heartRate = NAN, spo2 = NAN;
  float heartRateAvg = NAN, spo2Avg = NAN;

  // Breathing rate and where it came from ("accel", "bioz" or "none")
  float breathsPerMin = NAN;
  const char *breathSource = "none";

  // BioZ: averages over the current (or most recent) reading
  bool biozOn = false;
  double biozSumMag = 0, biozSumPhase = 0;
  uint32_t biozPoints = 0;
  uint32_t biozStartedMs = 0;
  float biozMeanMag() const   { return biozPoints ? biozSumMag / biozPoints : NAN; }
  float biozMeanPhase() const { return biozPoints ? biozSumPhase / biozPoints : NAN; }
};
