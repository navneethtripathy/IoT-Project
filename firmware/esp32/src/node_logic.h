// CivicTwin-R: measurement and alarm logic with no Arduino dependency.
// Compiled on a PC by tests/test_firmware_logic.py and checked against digital_twin/edge_warning.py.
#pragma once

#include <math.h>
#include <stddef.h>
#include <stdint.h>

namespace civictwin {

// ── Measurement ─────────────────────────────────────────────────────

inline float soundSpeedCmPerUs(float airTempC) {
  return (331.3f + 0.606f * airTempC) * 1e-4f;
}

inline float echoToDistanceCm(unsigned long echoUs, float airTempC) {
  return echoUs == 0 ? -1.0f : echoUs * soundSpeedCmPerUs(airTempC) / 2.0f;
}

// Sorts in place and returns the median, or -1 when there is nothing to use.
inline float medianOf(float *v, int n) {
  if (n <= 0) return -1.0f;
  for (int i = 1; i < n; i++) {
    float key = v[i];
    int j = i - 1;
    while (j >= 0 && v[j] > key) {
      v[j + 1] = v[j];
      j--;
    }
    v[j + 1] = key;
  }
  return v[n / 2];
}

struct Level {
  bool valid;
  float cm;
  float pct;
};

// A distance outside the sensor range, or one that puts the water more than tolCm outside the tank,
// is a fault. Clamping it would turn a bad echo into a believable level.
inline Level levelFromDistance(float distCm, float mountCm, float heightCm, float minCm, float maxCm,
                               float tolCm = 2.0f) {
  Level out{false, 0.0f, 0.0f};
  if (distCm < minCm || distCm > maxCm) return out;
  float level = mountCm - distCm;
  if (level < -tolCm || level > heightCm + tolCm) return out;
  if (level < 0.0f) level = 0.0f;
  if (level > heightCm) level = heightCm;
  return Level{true, level, 100.0f * level / heightCm};
}

// ── Alarm state machine ─────────────────────────────────────────────

enum class Alert : uint8_t { Normal, Warning, Critical, Fault };

inline const char *alertName(Alert a) {
  switch (a) {
    case Alert::Warning: return "warning";
    case Alert::Critical: return "critical";
    case Alert::Fault: return "fault";
    default: return "normal";
  }
}

class AlertMachine {
 public:
  AlertMachine(float warnPct, float critPct, float hystPct, int maxFaults)
      : warn_(warnPct), crit_(critPct), hyst_(hystPct), maxFaults_(maxFaults) {}

  Alert update(bool valid, float pct) {
    if (!valid) {
      faults_++;
      if (faults_ >= maxFaults_) state_ = Alert::Fault;
      return state_;  // brief dropouts hold the last state
    }
    faults_ = 0;
    if (pct >= crit_ || (state_ == Alert::Critical && pct >= crit_ - hyst_)) {
      state_ = Alert::Critical;
    } else if (pct >= warn_ || (state_ == Alert::Warning && pct >= warn_ - hyst_)) {
      state_ = Alert::Warning;
    } else {
      state_ = Alert::Normal;
    }
    return state_;
  }

  Alert state() const { return state_; }
  int consecutiveFaults() const { return faults_; }

 private:
  float warn_, crit_, hyst_;
  int maxFaults_;
  int faults_ = 0;
  Alert state_ = Alert::Normal;
};

// Critical: steady. Warning: 1 Hz. Sensor fault: 5 Hz strobe.
inline bool ledOn(Alert a, unsigned long nowMs) {
  switch (a) {
    case Alert::Critical: return true;
    case Alert::Warning: return (nowMs / 500) % 2 == 0;
    case Alert::Fault: return (nowMs / 100) % 2 == 0;
    default: return false;
  }
}

// ── Outage buffer ───────────────────────────────────────────────────

// Fixed-size FIFO. When full, the oldest reading makes room for the newest.
template <typename T, size_t N>
class RingBuffer {
 public:
  bool empty() const { return count_ == 0; }
  size_t size() const { return count_; }
  uint32_t dropped() const { return dropped_; }
  const T &front() const { return items_[head_]; }

  void push(const T &item) {
    if (count_ == N) {
      head_ = (head_ + 1) % N;
      count_--;
      dropped_++;
    }
    items_[(head_ + count_) % N] = item;
    count_++;
  }

  void pop() {
    if (count_ == 0) return;
    head_ = (head_ + 1) % N;
    count_--;
  }

 private:
  T items_[N];
  size_t head_ = 0, count_ = 0;
  uint32_t dropped_ = 0;
};

// Wall-clock second at which a reading was taken, from the age of its millis() stamp. Unsigned
// subtraction stays correct when millis() wraps after 49.7 days.
inline int64_t readingEpoch(int64_t nowEpoch, uint32_t nowMs, uint32_t takenMs) {
  return nowEpoch - static_cast<int64_t>(static_cast<uint32_t>(nowMs - takenMs) / 1000u);
}

// False once `sinceMs` is less than `intervalMs` in the past; safe across millis() wrap.
inline bool elapsed(uint32_t nowMs, uint32_t sinceMs, uint32_t intervalMs) {
  return static_cast<uint32_t>(nowMs - sinceMs) >= intervalMs;
}

}  // namespace civictwin
