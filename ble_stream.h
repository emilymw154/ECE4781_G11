// =============================================================================
//  ble_stream.h  -  streams accelerometer + MAX30102 samples over Bluetooth LE
//
//  Needs the library "NimBLE-Arduino" by h2zero, version 2.x
//  (Arduino IDE: Sketch > Include Library > Manage Libraries > search NimBLE).
//  One service, one NOTIFY characteristic. Every notification is a small
//  binary packet (little-endian):
//
//   type 0  config   [0][flags][ppgHz u16][accelHz u16][t_ms u32]      10 bytes
//                    flags: bit0 = accelerometer found, bit1 = PPG sensor found,
//                           bit2 = raw red/IR waveform available (bare MAX30102)
//   type 1  PPG      [1][n][t_ms u32 of first sample] + n * [red u24][ir u24]
//   type 3  vitals   [3][hr u16 bpm][spo2 u16 %][t_ms u32]            9 bytes
//                    (SEN0344 module output; hr/spo2 <= 0 means "no valid reading")
//   type 2  accel    [2][n][t_ms u32 of first sample] + n * [x i16][y i16][z i16]
//                    (accel values in milli-g)
//
//  Samples inside a packet are evenly spaced (1000/Hz ms apart).
//  BLE_MAX_PAYLOAD 20 is safe on any link (2 samples per packet). If the
//  Python monitor reports a large MTU (say 100+), raising this to
//  (MTU - 3) sends bigger, fewer packets and is more reliable.
// =============================================================================
#pragma once
#include <Arduino.h>
#include <NimBLEDevice.h>

// ESP32-C6 builds of NimBLE-Arduino use "extended advertising" (a different class).
#if (defined(CONFIG_BT_NIMBLE_EXT_ADV) && CONFIG_BT_NIMBLE_EXT_ADV) || \
    (defined(MYNEWT_VAL_BLE_EXT_ADV) && MYNEWT_VAL_BLE_EXT_ADV)
#define BLE_STREAM_EXT_ADV 1
#else
#define BLE_STREAM_EXT_ADV 0
#endif

#ifndef BLE_MAX_PAYLOAD
#define BLE_MAX_PAYLOAD 20
#endif

#define BLE_SERVICE_UUID "b10a3e00-0001-4c6f-9b0f-5a1e0b10be11"
#define BLE_CHAR_UUID    "b10a3e00-0002-4c6f-9b0f-5a1e0b10be11"

class BleStream : public NimBLEServerCallbacks {
public:
  void begin(const char *name) {
    NimBLEDevice::init(name);
    NimBLEDevice::setMTU(247);            // ask for big packets; the PC reports what it got
    server_ = NimBLEDevice::createServer();
    server_->setCallbacks(this, false);   // we restart advertising ourselves (see onDisconnect)
    NimBLEService *svc = server_->createService(BLE_SERVICE_UUID);
    chr_ = svc->createCharacteristic(BLE_CHAR_UUID, NIMBLE_PROPERTY::NOTIFY);
    svc->start();                         // (deprecated but harmless in newer versions)
#if BLE_STREAM_EXT_ADV
    // Extended-advertising API. Legacy mode = classic 31-byte advert,
    // visible to any PC / adapter.
    adv_ = NimBLEDevice::getAdvertising();
    NimBLEExtAdvertisement ext;
    ext.setLegacyAdvertising(true);
    ext.setConnectable(true);
    ext.setScannable(true);
    ext.setFlags(0x06);                   // general discoverable, BR/EDR unsupported
    ext.addServiceUUID(BLE_SERVICE_UUID);
    adv_->setInstanceData(0, ext);
    adv_->start(0);
#else
    adv_ = NimBLEDevice::getAdvertising();
    adv_->addServiceUUID(BLE_SERVICE_UUID);
    adv_->enableScanResponse(true);
    adv_->start();
#endif
    started_ = true;
  }

  // Called from the sensor code, once per sample.
  void pushPpg(uint32_t t, uint32_t red, uint32_t ir) {
    if (!started_) return;
    if (ppgCount_ == PPG_BUF) { ppgHead_ = (ppgHead_ + 1) % PPG_BUF; ppgCount_--; }
    ppg_[(ppgHead_ + ppgCount_) % PPG_BUF] = {t, red, ir};
    ppgCount_++;
  }

  void pushAccel(uint32_t t, int16_t x, int16_t y, int16_t z) {
    if (!started_) return;
    if (accCount_ == ACC_BUF) { accHead_ = (accHead_ + 1) % ACC_BUF; accCount_--; }
    acc_[(accHead_ + accCount_) % ACC_BUF] = {t, x, y, z};
    accCount_++;
  }

  // Call every ~50 ms from loop(): sends whatever has been collected.
  // Heart rate / SpO2 as reported by the SEN0344 module (a few seconds apart).
  void pushVitals(uint32_t t, float hr, float spo2) {
    if (!started_) return;
    vT_ = t;
    vHr_ = hr > 0 ? (uint16_t)(hr + 0.5f) : 0;
    vSp_ = spo2 > 0 ? (uint16_t)(spo2 + 0.5f) : 0;
    vPending_ = true;
  }

  void service(uint32_t now, bool accelOk, bool ppgOk, uint16_t ppgHz, uint16_t accelHz,
               bool rawPpg = false) {
    if (!started_) return;
    if (needAdv_) {                       // a PC disconnected: advertise again
      needAdv_ = false;
#if BLE_STREAM_EXT_ADV
      adv_->start(0);
#else
      adv_->start();
#endif
    }
    if (now - lastCfg_ >= 1000) {         // config repeats every second
      lastCfg_ = now;
      uint8_t p[10];
      p[0] = 0;
      p[1] = (accelOk ? 1 : 0) | (ppgOk ? 2 : 0) | (rawPpg ? 4 : 0);
      put16(p + 2, ppgHz);
      put16(p + 4, accelHz);
      put32(p + 6, now);
      send(p, sizeof(p));
    }
    if (vPending_) {
      vPending_ = false;
      uint8_t p[9];
      p[0] = 3;
      put16(p + 1, vHr_);
      put16(p + 3, vSp_);
      put32(p + 5, vT_);
      send(p, sizeof(p));
    }
    flushPpg();
    flushAccel();
  }

  // Called by the library when the PC disconnects (signature from NimBLE-Arduino 2.x)
  void onDisconnect(NimBLEServer *, NimBLEConnInfo &, int) override { needAdv_ = true; }

private:
  static constexpr uint16_t PPG_BUF = 128;
  static constexpr uint16_t ACC_BUF = 64;
  struct PpgS { uint32_t t, red, ir; };
  struct AccS { uint32_t t; int16_t x, y, z; };

  NimBLEServer *server_ = nullptr;
  NimBLECharacteristic *chr_ = nullptr;
#if BLE_STREAM_EXT_ADV
  NimBLEExtAdvertising *adv_ = nullptr;
#else
  NimBLEAdvertising *adv_ = nullptr;
#endif
  volatile bool needAdv_ = false;
  bool vPending_ = false;
  uint16_t vHr_ = 0, vSp_ = 0;
  uint32_t vT_ = 0;
  bool started_ = false;
  uint32_t lastCfg_ = 0;
  PpgS ppg_[PPG_BUF];
  AccS acc_[ACC_BUF];
  uint16_t ppgHead_ = 0, ppgCount_ = 0, accHead_ = 0, accCount_ = 0;

  static constexpr uint8_t MAX_PER_PACKET = (BLE_MAX_PAYLOAD - 6) / 6;
  static constexpr uint8_t MAX_PACKETS_PER_CALL = 8;

  static void put16(uint8_t *p, uint16_t v) { p[0] = v; p[1] = v >> 8; }
  static void put32(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; p[3] = v >> 24; }
  static void put24(uint8_t *p, uint32_t v) { p[0] = v; p[1] = v >> 8; p[2] = v >> 16; }

  void send(const uint8_t *data, size_t len) {
    chr_->setValue(data, len);
    chr_->notify();
  }

  void flushPpg() {
    uint8_t budget = MAX_PACKETS_PER_CALL;
    while (ppgCount_ > 0 && budget--) {
      const uint8_t n = ppgCount_ < MAX_PER_PACKET ? (uint8_t)ppgCount_ : MAX_PER_PACKET;
      uint8_t buf[BLE_MAX_PAYLOAD];
      buf[0] = 1;
      buf[1] = n;
      put32(buf + 2, ppg_[ppgHead_].t);
      for (uint8_t i = 0; i < n; i++) {
        const PpgS &s = ppg_[(ppgHead_ + i) % PPG_BUF];
        put24(buf + 6 + 6 * i, s.red);
        put24(buf + 9 + 6 * i, s.ir);
      }
      send(buf, 6 + 6 * n);
      ppgHead_ = (ppgHead_ + n) % PPG_BUF;
      ppgCount_ -= n;
    }
  }

  void flushAccel() {
    uint8_t budget = MAX_PACKETS_PER_CALL;
    while (accCount_ > 0 && budget--) {
      const uint8_t n = accCount_ < MAX_PER_PACKET ? (uint8_t)accCount_ : MAX_PER_PACKET;
      uint8_t buf[BLE_MAX_PAYLOAD];
      buf[0] = 2;
      buf[1] = n;
      put32(buf + 2, acc_[accHead_].t);
      for (uint8_t i = 0; i < n; i++) {
        const AccS &s = acc_[(accHead_ + i) % ACC_BUF];
        put16(buf + 6 + 6 * i, (uint16_t)s.x);
        put16(buf + 8 + 6 * i, (uint16_t)s.y);
        put16(buf + 10 + 6 * i, (uint16_t)s.z);
      }
      send(buf, 6 + 6 * n);
      accHead_ = (accHead_ + n) % ACC_BUF;
      accCount_ -= n;
    }
  }
};
