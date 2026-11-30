// =============================================================================
//  ble_link.h  -  Bluetooth LE link to the Python GUI
//
//  Uses the BLE library that ships with the ESP32 Arduino core (no install):
//    core 4.x : new API  (#include <BLE.h>)
//    core 3.x : classic API (#include <BLEDevice.h>)
//  The right one is picked automatically at compile time.
//
//  Batching ("buffer time" on the Home tab)
//    Samples are queued here and sent every bufferMs milliseconds as few,
//    large notifications. A longer buffer means fewer radio packets (more
//    reliable, less power) but a longer delay before the GUI sees the data.
//    Every sample keeps its own device timestamp, so batching never changes
//    the timing of the recorded data, only the display delay.
//
//  Disconnects
//    While no GUI is connected, data is dropped on purpose (short project,
//    battery is not a concern). The GUI writes a "gap" row in the CSV for the
//    missing time, and the packet sequence number exposes any lost packets.
// =============================================================================
#pragma once
#include <Arduino.h>
#include "protocol.h"

#if defined(ESP_ARDUINO_VERSION_MAJOR) && ESP_ARDUINO_VERSION_MAJOR >= 4
#define BLE_NEW_API 1
#include <BLE.h>
#else
#define BLE_NEW_API 0
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLE2902.h>
#endif

class BleLink {
 public:
  // ------------------------------------------------------------- setup ---
  bool begin(const char *name) {
#if BLE_NEW_API
    if (!BLE.begin(name)) return false;
    BLE.setMTU(247);
    BLEServer server = BLE.createServer();
    if (!server) return false;
    server.onConnect([](BLEServer &, const BLEConnInfo &c) {
      self()->connected_ = true; self()->mtu_ = c.getMTU(); self()->helloPending_ = true;
    });
    server.onDisconnect([](BLEServer &, const BLEConnInfo &, uint8_t) {
      self()->connected_ = false; self()->mtu_ = 23; BLE.startAdvertising();
    });
    server.onMtuChanged([](BLEServer &, const BLEConnInfo &, uint16_t m) { self()->mtu_ = m; });
    BLEService svc = server.createService(BLEUUID(BLE_SERVICE_UUID));
    data_ = svc.createCharacteristic(BLEUUID(BLE_DATA_UUID), BLEProperty::Notify | BLEProperty::Read,
                                     BLEPermission::ReadOpen);
    cmd_ = svc.createCharacteristic(BLEUUID(BLE_CMD_UUID), BLEProperty::Write | BLEProperty::WriteNR,
                                    BLEPermission::WriteOpen);
    cmd_.onWrite([](BLECharacteristic &chr, const BLEConnInfo &) {
      size_t len = 0;
      const uint8_t *d = chr.getValue(&len);
      self()->queueCommand((const char *)d, len);
    });
    if (!server.start()) return false;
    BLEAdvertising adv = BLE.getAdvertising();
    adv.addServiceUUID(BLEUUID(BLE_SERVICE_UUID));
    if (!adv.start()) return false;
#else
    BLEDevice::init(name);
    BLEDevice::setMTU(247);
    server_ = BLEDevice::createServer();
    server_->setCallbacks(new ServerCb());
    BLEService *svc = server_->createService(BLE_SERVICE_UUID);
    data_ = svc->createCharacteristic(BLE_DATA_UUID, BLECharacteristic::PROPERTY_NOTIFY | BLECharacteristic::PROPERTY_READ);
    data_->addDescriptor(new BLE2902());
    BLECharacteristic *cmd = svc->createCharacteristic(
        BLE_CMD_UUID, BLECharacteristic::PROPERTY_WRITE | BLECharacteristic::PROPERTY_WRITE_NR);
    cmd->setCallbacks(new CmdCb());
    svc->start();
    BLEAdvertising *adv = BLEDevice::getAdvertising();
    adv->addServiceUUID(BLE_SERVICE_UUID);
    adv->setScanResponse(true);
    BLEDevice::startAdvertising();
#endif
    started_ = true;
    return true;
  }

  bool connected() const { return connected_; }
  uint16_t payloadMax() const { return (uint16_t)constrain((int)mtu_ - 3, 20, (int)kPktMax); }
  bool takeHello() { bool h = helloPending_; helloPending_ = false; return h; }

  // Commands arrive on the BLE task; the main loop collects them here.
  bool popCommand(String &out) {
    portENTER_CRITICAL(&mux_);
    bool have = cmdReady_;
    if (have) { out = String(cmdBuf_); cmdReady_ = false; }
    portEXIT_CRITICAL(&mux_);
    return have;
  }

  // ------------------------------------------------------ sample queues ---
  void setBufferMs(uint16_t ms) { bufferMs_ = ms; }

  void pushAccel(uint32_t t, int16_t x, int16_t y, int16_t z) {
    if (!connected_) return;
    if (nA_ == kQ) flushAccel();
    if (nA_ == 0) t0A_ = t;
    if (t - t0A_ > 60000) { flushAccel(); t0A_ = t; }
    qa_[nA_++] = {(uint16_t)(t - t0A_), x, y, z};
  }
  void pushBioz(uint32_t t, uint8_t freqIdx, float i, float q) {
    if (!connected_) return;
    if (nB_ == kQ || (nB_ > 0 && freqIdx != fB_)) flushBioz();
    if (nB_ == 0) { t0B_ = t; fB_ = freqIdx; }
    if (t - t0B_ > 60000) { flushBioz(); t0B_ = t; }
    qb_[nB_++] = {(uint16_t)(t - t0B_), i, q};
  }
  void pushPpgRaw(uint32_t t, uint32_t red, uint32_t ir) {
    if (!connected_) return;
    if (nP_ == kQ) flushPpg();
    if (nP_ == 0) t0P_ = t;
    if (t - t0P_ > 60000) { flushPpg(); t0P_ = t; }
    qp_[nP_++] = {(uint16_t)(t - t0P_), red, ir};
  }

  // Call every loop: sends the batches once the buffer time has passed.
  void service(uint32_t nowMs) {
    if (!connected_) { nA_ = nB_ = nP_ = 0; return; }
    if (nowMs - lastFlush_ >= bufferMs_) {
      lastFlush_ = nowMs;
      flushAccel(); flushBioz(); flushPpg();
    }
  }

  // ---------------------------------------------------- one-off packets ---
  template <typename T> void sendStruct(T &pkt, PacketType type, uint32_t tMs) {
    fillHeader(pkt.h, type, tMs);
    send((const uint8_t *)&pkt, sizeof(T));
  }
  void sendLog(uint32_t tMs, const char *msg) {
    uint8_t buf[kPktMax];
    PktHeader h; fillHeader(h, PKT_LOG, tMs);
    memcpy(buf, &h, sizeof(h));
    size_t n = min(strlen(msg), (size_t)(payloadMax() - sizeof(h)));
    memcpy(buf + sizeof(h), msg, n);
    send(buf, sizeof(h) + n);
  }

 private:
  static constexpr uint16_t kPktMax = 244;
  static constexpr uint16_t kQ = 128;

  bool started_ = false;
  volatile bool connected_ = false, helloPending_ = false;
  volatile uint16_t mtu_ = 23;
  uint16_t seq_ = 0, bufferMs_ = DEFAULT_BUFFER_MS;
  uint32_t lastFlush_ = 0;

  PktAccelSample qa_[kQ]; uint16_t nA_ = 0; uint32_t t0A_ = 0;
  PktBiozSample  qb_[kQ]; uint16_t nB_ = 0; uint32_t t0B_ = 0; uint8_t fB_ = 0;
  PktPpgSample   qp_[kQ]; uint16_t nP_ = 0; uint32_t t0P_ = 0;

  portMUX_TYPE mux_ = portMUX_INITIALIZER_UNLOCKED;
  char cmdBuf_[64];
  volatile bool cmdReady_ = false;

#if BLE_NEW_API
  BLECharacteristic data_, cmd_;
#else
  BLEServer *server_ = nullptr;
  BLECharacteristic *data_ = nullptr;
  struct ServerCb : public BLEServerCallbacks {
    void onConnect(BLEServer *s) override {
      self()->connected_ = true; self()->helloPending_ = true;
      self()->mtu_ = s->getPeerMTU(s->getConnId());
    }
    void onDisconnect(BLEServer *) override {
      self()->connected_ = false; self()->mtu_ = 23; BLEDevice::startAdvertising();
    }
#if defined(CONFIG_NIMBLE_ENABLED)
    void onMtuChanged(BLEServer *, ble_gap_conn_desc *, uint16_t m) override { self()->mtu_ = m; }
#elif defined(CONFIG_BLUEDROID_ENABLED)
    void onMtuChanged(BLEServer *, esp_ble_gatts_cb_param_t *p) override { self()->mtu_ = p->mtu.mtu; }
#endif
  };
  struct CmdCb : public BLECharacteristicCallbacks {
    void onWrite(BLECharacteristic *c) override {
      String v = c->getValue();
      self()->queueCommand(v.c_str(), v.length());
    }
  };
#endif

  static BleLink *&selfRef() { static BleLink *p = nullptr; return p; }
  static BleLink *self() { return selfRef(); }
 public:
  BleLink() { selfRef() = this; }
 private:

  void queueCommand(const char *d, size_t len) {
    portENTER_CRITICAL(&mux_);
    len = min(len, sizeof(cmdBuf_) - 1);
    memcpy(cmdBuf_, d, len);
    cmdBuf_[len] = 0;
    cmdReady_ = true;
    portEXIT_CRITICAL(&mux_);
  }

  void fillHeader(PktHeader &h, PacketType type, uint32_t tMs) {
    h.type = type; h.version = PROTOCOL_VERSION; h.seq = seq_++; h.tMs = tMs;
  }

  void send(const uint8_t *d, size_t n) {
    if (!connected_) return;
#if BLE_NEW_API
    data_.notify(d, n);
#else
    data_->setValue((uint8_t *)d, n);
    data_->notify();
#endif
    delay(2);   // give the BLE stack time to queue the packet; prevents drops in bursts
  }

  // Batch layout: header (t_ms = first sample) | u8 n | [u8 freqIdx] | samples
  template <typename S>
  void flushQueue(PacketType type, S *q, uint16_t &n, uint32_t t0, int extra) {
    uint16_t done = 0;
    while (done < n) {
      const uint16_t room = (payloadMax() - sizeof(PktHeader) - 1 - (extra >= 0 ? 1 : 0)) / sizeof(S);
      const uint16_t k = min<uint16_t>(room, n - done);
      uint8_t buf[kPktMax];
      PktHeader h;
      const uint32_t tFirst = t0 + q[done].dtMs;
      fillHeader(h, type, tFirst);
      size_t p = 0;
      memcpy(buf, &h, sizeof(h)); p += sizeof(h);
      buf[p++] = (uint8_t)k;
      if (extra >= 0) buf[p++] = (uint8_t)extra;
      for (uint16_t j = 0; j < k; j++) {
        S s = q[done + j];
        s.dtMs = (uint16_t)(t0 + s.dtMs - tFirst);   // re-base on this packet's first sample
        memcpy(buf + p, &s, sizeof(S)); p += sizeof(S);
      }
      send(buf, p);
      done += k;
    }
    n = 0;
  }
  void flushAccel() { if (nA_) flushQueue(PKT_ACCEL, qa_, nA_, t0A_, -1); }
  void flushBioz()  { if (nB_) flushQueue(PKT_BIOZ, qb_, nB_, t0B_, fB_); }
  void flushPpg()   { if (nP_) flushQueue(PKT_PPGRAW, qp_, nP_, t0P_, -1); }
};
