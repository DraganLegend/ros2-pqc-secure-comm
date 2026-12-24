#pragma once

#include <algorithm>
#include <array>

#include "wire.hpp"

namespace pqcf {

inline void cpu_relax() {
#if defined(__x86_64__)
  __builtin_ia32_pause();
#elif defined(__aarch64__)
  asm volatile("yield");
#endif
}

// After milliseconds of idling, the first pass through the signature and AEAD code costs tens of microseconds in
// cache misses. Whoever polls for the next command runs this now and then to keep that code and its tables
// cached. It uses throwaway keys and never touches session state.
class Rehearsal {
 public:
  enum Side { kSending, kReceiving };
  explicit Rehearsal(Side side) : side_(side), seal_(Key{}, true), open_(Key{}, false), keys_(kOneTimeQuick, Hash{}) {
    keys_.make(1, &table_);
    keys_.sign(1, {aad_, sizeof aad_, plain_, 64}, &table_, plain_ + 64);
    seal_.seal(++counter_, aad_, sizeof aad_, plain_, sizeof plain_, sealed_);
  }
  void run() {
    const int64_t now = now_ns();
    if (now - last_ < (side_ == kSending ? 20'000 : 100'000)) return;
    last_ = now;
    if (side_ == kSending) {
      keys_.sign(1, {aad_, sizeof aad_, plain_, 64}, &table_, plain_ + 64);
      seal_.seal(++counter_, aad_, sizeof aad_, plain_, sizeof plain_, sealed_);
    } else {
      open_.open(counter_, aad_, sizeof aad_, sealed_, sizeof sealed_, plain_);
      one_time_recover(kOneTimeQuick, OneTimeKeys::id_for(Hash{}), 1, {aad_, sizeof aad_, plain_, 64}, plain_ + 64);
    }
  }

 private:
  const Side side_;
  Aead seal_, open_;
  OneTimeKeys keys_;
  OneTimeKeys::Table table_;
  uint64_t counter_ = 0;
  int64_t last_ = 0;
  uint8_t aad_[32]{}, plain_[64 + kMaxOneTimeSignature]{}, sealed_[sizeof plain_ + kTag]{};
};

// Learns the period of a stream and how early to start polling for the next command.
class Predictor {
 public:
  void arrived(int64_t now, bool while_polling, double budget) {
    const int64_t interval = now - last_;
    last_ = now;
    intervals_[count_++ % 8] = interval;
    if (count_ < 9) return;
    auto sorted = intervals_;
    std::nth_element(sorted.begin(), sorted.begin() + 4, sorted.end());
    period_ = sorted[4];
    const auto limit = static_cast<int64_t>(budget * period_);
    if (margin_ < 0) margin_ = limit;
    limit_ = limit;
    // Settles where about 1 in 500 commands is missed, so that the 99th percentile is a polled one.
    margin_ = std::clamp<int64_t>(margin_ + (while_polling ? -400 : 199'600), std::min<int64_t>(20'000, limit), limit);
  }
  // Polling is worthwhile from begin to end; false if the stream is not periodic or has stopped.
  bool window(int64_t now, int64_t& begin, int64_t& end) const {
    if (period_ < 200'000 || period_ > 2 * kSecond || now - last_ > period_ + period_ / 2) return false;
    begin = last_ + period_ - margin_;
    end = last_ + period_ + limit_;  // costs time only when a command is late
    return now < end;
  }

 private:
  std::array<int64_t, 8> intervals_{};
  uint64_t count_ = 0;
  int64_t last_ = 0, period_ = 0, margin_ = -1, limit_ = 0;
};

}  // namespace pqcf
