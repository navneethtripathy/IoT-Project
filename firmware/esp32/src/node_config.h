// CivicTwin-R: per-node geometry, pins and timing.
// Geometry must match digital_twin/tanks.json; tests/test_firmware_logic.py fails if it does not.
#pragma once

// 1 = node_01 / tank_01, 2 = node_02 / tank_02
#ifndef NODE_SELECT
#define NODE_SELECT 1
#endif

// 1 = JSN-SR04T waterproof probe (20 cm blind zone), 0 = HC-SR04 (2 cm blind zone, Wokwi)
#ifndef USE_JSN_SR04T
#define USE_JSN_SR04T 1
#endif

// MOUNT_HEIGHT_CM is the distance from the tank floor to the probe face. It has to exceed the tank
// height by at least the blind zone: a probe at the rim of a 50 cm tank cannot see the top 20 cm,
// so the 70 % and 85 % alarms could never fire.
#if NODE_SELECT == 1
#define NODE_ID "node_01"
#define ZONE_ID "zone_01"
constexpr float CONTAINER_HEIGHT_CM = 50.0f;
#ifndef MOUNT_HEIGHT_CM
#define MOUNT_HEIGHT_CM 75.0f
#endif
#elif NODE_SELECT == 2
#define NODE_ID "node_02"
#define ZONE_ID "zone_02"
constexpr float CONTAINER_HEIGHT_CM = 60.0f;
#ifndef MOUNT_HEIGHT_CM
#define MOUNT_HEIGHT_CM 85.0f
#endif
#else
#error "NODE_SELECT must be 1 or 2"
#endif

#if USE_JSN_SR04T
constexpr float SENSOR_MIN_CM = 20.0f;
#define SENSOR_TYPE_TAG "JSN-SR04T"
#else
constexpr float SENSOR_MIN_CM = 2.0f;
#define SENSOR_TYPE_TAG "HC-SR04"
#endif
constexpr float SENSOR_MAX_CM = 400.0f;

static_assert(MOUNT_HEIGHT_CM - CONTAINER_HEIGHT_CM >= SENSOR_MIN_CM,
              "Probe is mounted inside its own blind zone: raise MOUNT_HEIGHT_CM");

// Provenance tag sent with every reading. Build with WOKWI_SIMULATED for the simulator.
#ifndef DATA_SOURCE
#define DATA_SOURCE "OBSERVED"
#endif

// The speed of sound changes by 0.17 % per degree. At 75 cm, assuming 20 C on a 32 C day is an error
// of about 1.5 cm, so set this to the air temperature above the water.
#ifndef AIR_TEMPERATURE_C
#define AIR_TEMPERATURE_C 28.0f
#endif

constexpr int TRIG_PIN = 5;
constexpr int ECHO_PIN = 18;  // through the 5 V to 3 V divider, see README
constexpr int LED_PIN = 2;
constexpr int RAIN_SENSOR_PIN = 36;
constexpr int RAIN_ADC_MAX = 4095;

constexpr int FILTER_READINGS = 5;
constexpr unsigned long PING_SPACING_MS = 60;  // lets the previous echo die away
constexpr unsigned long ECHO_TIMEOUT_US = 25000;
constexpr unsigned long READ_INTERVAL_MS = 5000;
constexpr unsigned long STATUS_INTERVAL_MS = 30000;
constexpr unsigned long WIFI_RETRY_MS = 15000;
constexpr unsigned long MQTT_RETRY_MS = 5000;
constexpr unsigned long CLOCK_GRACE_MS = 60000;  // how long to hold readings while waiting for NTP

constexpr float WARN_THRESHOLD_PCT = 70.0f;
constexpr float CRIT_THRESHOLD_PCT = 85.0f;
constexpr float HYSTERESIS_PCT = 3.0f;
constexpr int MAX_CONSECUTIVE_FAULTS = 5;

// Ten minutes of readings are kept through a WiFi or broker outage.
constexpr int READING_BUFFER_SIZE = 120;
