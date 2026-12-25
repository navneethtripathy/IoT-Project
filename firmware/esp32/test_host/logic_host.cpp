// Host-side driver for node_logic.h. Reads commands on stdin, prints results; see
// tests/test_firmware_logic.py.
#include <iostream>
#include <string>

#include "../src/node_config.h"
#include "../src/node_logic.h"

using namespace civictwin;

int main() {
  AlertMachine machine(WARN_THRESHOLD_PCT, CRIT_THRESHOLD_PCT, HYSTERESIS_PCT, MAX_CONSECUTIVE_FAULTS);
  RingBuffer<int, 4> ring;
  std::string cmd;
  while (std::cin >> cmd) {
    if (cmd == "config") {
      std::cout << NODE_ID << ' ' << ZONE_ID << ' ' << CONTAINER_HEIGHT_CM << ' ' << MOUNT_HEIGHT_CM << ' '
                << SENSOR_MIN_CM << ' ' << SENSOR_MAX_CM << ' ' << READING_BUFFER_SIZE << '\n';
    } else if (cmd == "alert") {
      int valid;
      float pct;
      std::cin >> valid >> pct;
      std::cout << alertName(machine.update(valid != 0, pct)) << '\n';
    } else if (cmd == "level") {
      float d;
      std::cin >> d;
      Level l = levelFromDistance(d, MOUNT_HEIGHT_CM, CONTAINER_HEIGHT_CM, SENSOR_MIN_CM, SENSOR_MAX_CM);
      std::cout << l.valid << ' ' << l.cm << ' ' << l.pct << '\n';
    } else if (cmd == "median") {
      int n;
      std::cin >> n;
      float v[16];
      for (int i = 0; i < n; i++) std::cin >> v[i];
      std::cout << medianOf(v, n) << '\n';
    } else if (cmd == "echo") {
      unsigned long us;
      float t;
      std::cin >> us >> t;
      std::cout << echoToDistanceCm(us, t) << '\n';
    } else if (cmd == "push") {
      int x;
      std::cin >> x;
      ring.push(x);
      std::cout << ring.size() << ' ' << ring.front() << ' ' << ring.dropped() << '\n';
    } else if (cmd == "pop") {
      ring.pop();
      std::cout << ring.size() << '\n';
    } else if (cmd == "epoch") {
      long long nowEpoch;
      uint32_t nowMs, takenMs;
      std::cin >> nowEpoch >> nowMs >> takenMs;
      std::cout << readingEpoch(nowEpoch, nowMs, takenMs) << '\n';
    }
  }
}
