// CivicTwin-R: ESP32 water-level node.
//
// Measures a tank with an ultrasonic probe, runs the local alarm, and publishes telemetry over MQTT.
// Sensing and the alarm never wait for the network: readings taken while WiFi or the broker is away
// are buffered with their own timestamps and sent, oldest first, when the link returns.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <time.h>

#include "node_config.h"
#include "node_logic.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
// Wokwi's open simulator network. A physical node needs secrets.h, see secrets.example.h.
#define WIFI_SSID "Wokwi-GUEST"
#define WIFI_PASSWORD ""
#define MQTT_BROKER "host.wokwi.internal"
#define MQTT_PORT 1883
#define MQTT_USER ""
#define MQTT_PASS ""
#endif

using namespace civictwin;

#define NODE_TOPIC(leaf) "civictwin/v1/nodes/" NODE_ID leaf
#define ZONE_TOPIC(leaf) "civictwin/v1/zones/" ZONE_ID leaf

// Delivered by the broker if this node vanishes without disconnecting.
#define LAST_WILL "{\"device_id\":\"" NODE_ID "\",\"node_id\":\"" NODE_ID "\",\"wifi\":false,\"mqtt\":false}"

constexpr time_t CLOCK_VALID_AFTER = 1700000000;  // any later epoch means NTP has answered

struct Reading {
  uint32_t takenMs;
  uint32_t sequence;
  float distanceCm;
  float levelCm;
  float levelPct;
  uint16_t rainRaw;
  bool valid;
  Alert alert;
};

WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
AlertMachine alarmState(WARN_THRESHOLD_PCT, CRIT_THRESHOLD_PCT, HYSTERESIS_PCT, MAX_CONSECUTIVE_FAULTS);
RingBuffer<Reading, READING_BUFFER_SIZE> outbox;

uint32_t sequenceNo = 0;
uint32_t lastReadMs = 0;
uint32_t lastStatusMs = 0;
uint32_t lastWifiTryMs = 0;
uint32_t lastMqttTryMs = 0;
Alert lastPublishedAlert = Alert::Normal;

// ── Sensing ─────────────────────────────────────────────────────────

void serviceLed() { digitalWrite(LED_PIN, ledOn(alarmState.state(), millis()) ? HIGH : LOW); }

float pingCm() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);
  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);
  return echoToDistanceCm(pulseIn(ECHO_PIN, HIGH, ECHO_TIMEOUT_US), AIR_TEMPERATURE_C);
}

float medianDistanceCm() {
  float samples[FILTER_READINGS];
  int n = 0;
  for (int i = 0; i < FILTER_READINGS; i++) {
    float d = pingCm();
    if (d > 0) samples[n++] = d;
    serviceLed();
    delay(PING_SPACING_MS);
  }
  // One or two stray echoes out of five are not a measurement.
  return n * 2 > FILTER_READINGS ? medianOf(samples, n) : -1.0f;
}

void takeReading() {
  Reading r{};
  r.takenMs = millis();
  r.sequence = ++sequenceNo;
  r.distanceCm = medianDistanceCm();
  Level level = levelFromDistance(r.distanceCm, MOUNT_HEIGHT_CM, CONTAINER_HEIGHT_CM, SENSOR_MIN_CM, SENSOR_MAX_CM);
  r.valid = level.valid;
  r.levelCm = level.cm;
  r.levelPct = level.pct;
  r.rainRaw = constrain(analogRead(RAIN_SENSOR_PIN), 0, RAIN_ADC_MAX);
  r.alert = alarmState.update(level.valid, level.pct);
  outbox.push(r);

  if (r.valid) {
    Serial.printf("[READ] seq=%u distance=%.1f cm level=%.1f cm (%.1f%%) %s\n", r.sequence, r.distanceCm,
                  r.levelCm, r.levelPct, alertName(r.alert));
  } else {
    Serial.printf("[READ] seq=%u no usable echo (%d in a row)\n", r.sequence, alarmState.consecutiveFaults());
  }
}

// ── Time ────────────────────────────────────────────────────────────

bool clockIsSet() { return time(nullptr) > CLOCK_VALID_AFTER; }

void formatUtc(int64_t epoch, char *out, size_t len) {
  time_t t = static_cast<time_t>(epoch);
  struct tm tm;
  gmtime_r(&t, &tm);
  strftime(out, len, "%Y-%m-%dT%H:%M:%SZ", &tm);
}

// ── Publishing ──────────────────────────────────────────────────────

// PubSubClient publishes at QoS 0, so success means "handed to the TCP connection".
bool publishBoth(const char *nodeTopic, const char *zoneTopic, const JsonDocument &doc) {
  char payload[640];
  size_t n = serializeJson(doc, payload, sizeof(payload));
  if (n == 0 || n >= sizeof(payload)) return false;
  if (!mqtt.publish(nodeTopic, payload)) return false;
  mqtt.publish(zoneTopic, payload);  // the backend drops the copy
  return true;
}

void addIdentity(JsonDocument &doc) {
  doc["device_id"] = NODE_ID;
  doc["node_id"] = NODE_ID;
  doc["zone_id"] = ZONE_ID;
}

bool publishReading(const Reading &r) {
  char stamp[32];
  formatUtc(readingEpoch(time(nullptr), millis(), r.takenMs), stamp, sizeof(stamp));

  JsonDocument doc;
  doc["schema_version"] = "1.0";
  addIdentity(doc);
  doc["sequence"] = r.sequence;
  doc["timestamp"] = stamp;
  if (r.valid) {
    doc["distance_cm"] = serialized(String(r.distanceCm, 2));
    doc["water_level_cm"] = serialized(String(r.levelCm, 2));
    doc["water_level_pct"] = serialized(String(r.levelPct, 2));
  } else {
    doc["distance_cm"] = nullptr;
    doc["water_level_cm"] = nullptr;
    doc["water_level_pct"] = nullptr;
  }
  doc["rain_sensor_raw"] = r.rainRaw;
  doc["rain_indicator_pct"] = serialized(String(100.0f * r.rainRaw / RAIN_ADC_MAX, 2));
  doc["sensor_status"] = r.valid ? "valid" : "invalid";
  doc["source"] = DATA_SOURCE;
  JsonArray flags = doc["quality_flags"].to<JsonArray>();
  if (!r.valid) flags.add("sensor_no_echo_or_out_of_range");
  if (!publishBoth(NODE_TOPIC("/telemetry"), ZONE_TOPIC("/telemetry"), doc)) return false;

  if (r.alert != lastPublishedAlert) {
    lastPublishedAlert = r.alert;
    if (r.alert == Alert::Warning || r.alert == Alert::Critical) {
      JsonDocument alert;
      addIdentity(alert);
      alert["alert_level"] = alertName(r.alert);
      alert["water_pct"] = serialized(String(r.levelPct, 2));
      alert["threshold"] = r.alert == Alert::Critical ? CRIT_THRESHOLD_PCT : WARN_THRESHOLD_PCT;
      alert["timestamp"] = stamp;
      alert["source"] = DATA_SOURCE;
      publishBoth(NODE_TOPIC("/alerts"), ZONE_TOPIC("/alerts"), alert);
    }
  }
  return true;
}

void flushOutbox() {
  // Without a clock the backend would have to guess when a reading was taken. Wait for NTP for a
  // while, then send anyway: the backend recognises a 1970 stamp and uses the arrival time.
  if (outbox.empty() || !mqtt.connected()) return;
  if (!clockIsSet() && !elapsed(millis(), outbox.front().takenMs, CLOCK_GRACE_MS)) return;
  for (int i = 0; i < 10 && !outbox.empty(); i++) {  // small batches keep the alarm responsive
    if (!publishReading(outbox.front())) return;
    outbox.pop();
    mqtt.loop();
  }
}

void publishStatus() {
  JsonDocument doc;
  addIdentity(doc);
  doc["wifi"] = WiFi.status() == WL_CONNECTED;
  doc["mqtt"] = true;
  doc["uptime_sec"] = millis() / 1000;
  doc["sequence"] = sequenceNo;
  doc["alert_state"] = alertName(alarmState.state());
  doc["heap_free"] = ESP.getFreeHeap();
  doc["rssi_dbm"] = WiFi.RSSI();
  doc["buffered"] = outbox.size();
  doc["dropped"] = outbox.dropped();
  doc["sensor"] = SENSOR_TYPE_TAG;
  doc["source"] = DATA_SOURCE;
  if (clockIsSet()) {
    char stamp[32];
    formatUtc(time(nullptr), stamp, sizeof(stamp));
    doc["timestamp"] = stamp;
  }
  publishBoth(NODE_TOPIC("/status"), ZONE_TOPIC("/status"), doc);
}

// ── Connectivity ────────────────────────────────────────────────────

void serviceNetwork() {
  uint32_t now = millis();
  if (WiFi.status() != WL_CONNECTED) {
    if (elapsed(now, lastWifiTryMs, WIFI_RETRY_MS)) {
      lastWifiTryMs = now;
      Serial.println("[WIFI] connecting");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);  // returns at once; checked on later passes
    }
    return;
  }
  if (!mqtt.connected() && elapsed(now, lastMqttTryMs, MQTT_RETRY_MS)) {
    lastMqttTryMs = now;
    bool ok = mqtt.connect("civictwin_" NODE_ID, strlen(MQTT_USER) ? MQTT_USER : nullptr,
                           strlen(MQTT_PASS) ? MQTT_PASS : nullptr, NODE_TOPIC("/status"), 1, false, LAST_WILL);
    Serial.printf("[MQTT] %s (state %d, %u buffered)\n", ok ? "connected" : "connection failed", mqtt.state(),
                  static_cast<unsigned>(outbox.size()));
    if (ok) publishStatus();
  }
  mqtt.loop();
}

void setup() {
  Serial.begin(115200);
  Serial.printf("CivicTwin-R %s, probe %s at %.0f cm\n", NODE_ID, SENSOR_TYPE_TAG, MOUNT_HEIGHT_CM);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(LED_PIN, OUTPUT);

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiTryMs = millis();
  lastMqttTryMs = millis() - MQTT_RETRY_MS;
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  mqtt.setServer(MQTT_BROKER, MQTT_PORT);
  mqtt.setBufferSize(768);
  mqtt.setSocketTimeout(3);  // a dead broker may stall the loop for at most this many seconds
  lastReadMs = millis() - READ_INTERVAL_MS;
}

void loop() {
  if (elapsed(millis(), lastReadMs, READ_INTERVAL_MS)) {
    lastReadMs = millis();
    takeReading();
  }
  serviceLed();
  serviceNetwork();
  flushOutbox();
  if (mqtt.connected() && elapsed(millis(), lastStatusMs, STATUS_INTERVAL_MS)) {
    lastStatusMs = millis();
    publishStatus();
  }
  delay(5);
}
