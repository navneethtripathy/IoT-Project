// Copy to secrets.h (ignored by git) and fill in the network and broker for your bench.
#pragma once

#define WIFI_SSID "your-network"
#define WIFI_PASSWORD "your-password"
#define MQTT_BROKER "192.168.1.10"  // LAN address of the machine running Mosquitto, not localhost
#define MQTT_PORT 1883
#define MQTT_USER "node_01"  // the login created for this node, see docs/SETUP.md
#define MQTT_PASS "your-broker-password"
