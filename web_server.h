// =============================================================================
//  web_server.h  -  Wi-Fi + the three web addresses the dashboard uses
//    GET  /              the dashboard page
//    GET  /data?a=N&z=M  new samples since N (accel) and M (BioZ), as JSON
//    POST /bioz?on=1|0   start / stop a BioZ reading
//    POST /bioz?cal=1    calibrate against the on-board resistor
// =============================================================================
#pragma once
#include <Arduino.h>
#include <WiFi.h>
#include <WebServer.h>
#include "config.h"
#include "app_state.h"
#include "dashboard_page.h"

class Dashboard {
 public:
  typedef bool (*BiozSwitchFn)(bool on);
  typedef bool (*BiozCalFn)();

  void begin(AppState &state, BiozSwitchFn biozSwitch, BiozCalFn biozCal,
             float biozPointHz, float biozStimulusHz, float (*biozCalScale)()) {
    state_ = &state;
    biozSwitch_ = biozSwitch;
    biozCal_ = biozCal;
    biozHz_ = biozPointHz;
    biozStimHz_ = biozStimulusHz;
    biozCalScale_ = biozCalScale;
    startWifi();
    server_.on("/", HTTP_GET, [this]() { server_.send_P(200, "text/html", DASHBOARD_HTML); });
    server_.on("/data", HTTP_GET, [this]() { sendData(); });
    server_.on("/bioz", HTTP_POST, [this]() { handleBioz(); });
    server_.begin();
  }

  void handle() { server_.handleClient(); }

 private:
  void startWifi() {
    if (strlen(WIFI_SSID) > 0) {
      WiFi.mode(WIFI_STA);
      WiFi.begin(WIFI_SSID, WIFI_PASS);
      Serial.printf("Joining Wi-Fi \"%s\"", WIFI_SSID);
      const uint32_t t0 = millis();
      while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) { delay(300); Serial.print('.'); }
      Serial.println();
      if (WiFi.status() == WL_CONNECTED) {
        Serial.printf("Dashboard: http://%s\n", WiFi.localIP().toString().c_str());
        return;
      }
      Serial.println("Could not join; starting own network instead.");
    }
    WiFi.mode(WIFI_AP);
    WiFi.softAP(AP_SSID, AP_PASS);
    Serial.printf("Wi-Fi network \"%s\" (password \"%s\")\n", AP_SSID, AP_PASS);
    Serial.printf("Dashboard: http://%s\n", WiFi.softAPIP().toString().c_str());
  }

  // JSON has no NAN, so missing values are sent as null.
  static String num(float v, uint8_t digits) { return isnan(v) ? String("null") : String(v, (unsigned int)digits); }

  void sendData() {
    AppState &s = *state_;
    uint32_t a = server_.arg("a").toInt();
    uint32_t z = server_.arg("z").toInt();
    if (a > s.accel.head || a < s.accel.oldest()) a = s.accel.oldest();
    if (z > s.bioz.head || z < s.bioz.oldest()) z = s.bioz.oldest();

    String ax, ay, az, zm;
    for (uint32_t i = a; i < s.accel.head; i++) {
      const AccelSample &p = s.accel.at(i);
      const char *sep = (i == a) ? "" : ",";
      ax += sep; ax += p.x;
      ay += sep; ay += p.y;
      az += sep; az += p.z;
    }
    for (uint32_t i = z; i < s.bioz.head; i++) {
      if (i != z) zm += ',';
      zm += String(s.bioz.at(i).magnitude, 2);
    }
    const uint32_t biozSeconds =
        s.biozPoints ? (uint32_t)lroundf(s.biozPoints / (biozHz_ > 0 ? biozHz_ : 1)) : 0;

    String j;
    j.reserve(512 + ax.length() + ay.length() + az.length() + zm.length());
    j += "{\"accelOk\":";  j += s.accelOk ? "true" : "false";
    j += ",\"ppgOk\":";    j += s.ppgOk ? "true" : "false";
    j += ",\"biozOk\":";   j += s.biozOk ? "true" : "false";
    j += ",\"biozOn\":";   j += s.biozOn ? "true" : "false";
    j += ",\"aNext\":";    j += s.accel.head;
    j += ",\"zNext\":";    j += s.bioz.head;
    j += ",\"ax\":[" + ax + "],\"ay\":[" + ay + "],\"az\":[" + az + "],\"zm\":[" + zm + "]";
    j += ",\"hr\":" + num(s.heartRate, 0);
    j += ",\"spo2\":" + num(s.spo2, 0);
    j += ",\"hrAvg\":" + num(s.heartRateAvg, 0);
    j += ",\"spo2Avg\":" + num(s.spo2Avg, 0);
    j += ",\"avgWindow\":"; j += VITALS_AVG_S;
    j += ",\"br\":" + num(s.breathsPerMin, 1);
    j += ",\"brSrc\":\"";  j += s.breathSource; j += "\"";
    j += ",\"zMean\":" + num(s.biozMeanMag(), 2);
    j += ",\"zPhase\":" + num(s.biozMeanPhase(), 2);
    j += ",\"zSeconds\":"; j += biozSeconds;
    j += ",\"zFreq\":" + String(biozStimHz_, 0);
    j += ",\"zCal\":" + String(biozCalScale_ ? biozCalScale_() : 1.0f, 4);
    j += "}";
    server_.sendHeader("Cache-Control", "no-store");
    server_.send(200, "application/json", j);
  }

  void handleBioz() {
    bool ok = false;
    if (server_.hasArg("cal")) ok = biozCal_ && biozCal_();
    else if (server_.hasArg("on")) ok = biozSwitch_ && biozSwitch_(server_.arg("on") == "1");
    server_.send(ok ? 200 : 409, "text/plain", ok ? "ok" : "failed");
  }

  WebServer server_{80};
  AppState *state_ = nullptr;
  BiozSwitchFn biozSwitch_ = nullptr;
  BiozCalFn biozCal_ = nullptr;
  float (*biozCalScale_)() = nullptr;
  float biozHz_ = 1, biozStimHz_ = 0;
};
