// Authenticated and encrypted one-way channel for commands. See docs/fast_channel_zh.md.
#pragma once

#include <functional>
#include <memory>
#include <string>

#include "ros2_pqc_fast/config.hpp"

namespace pqcf {

using Log = std::function<void(bool error, const std::string&)>;

struct Stats {
  uint64_t accepted = 0, replayed = 0, expired = 0, forged = 0, unknown_session = 0;
  uint64_t unsigned_commands = 0, handshakes = 0, handshakes_refused = 0, audited = 0, one_time_only = 0;
};

struct Received {
  PeerId source;
  uint64_t counter = 0;
  int64_t age_ns = 0;  // upper bound, independent of wall clocks
  size_t len = 0;
};

class Sender {
 public:
  Sender(Config config, const std::string& topic, const std::string& type, Log log);
  ~Sender();
  // False if there is no live session, or no signing key is left after a long burst. Nothing is queued and nothing is ever sent unprotected.
  bool send(const uint8_t* data, size_t len);
  bool ready() const;
  bool wait_ready(int timeout_ms) const;
  bool uses_shared_memory() const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

class Receiver {
 public:
  Receiver(Config config, const std::string& topic, const std::string& type, Log log);
  ~Receiver();
  // Waits up to timeout_ms for the next accepted command. Call it continuously from one thread:
  // it also takes in the handshake traffic.
  // While polling, `rehearse` is called every 50 us or so. Use it to keep the code that will handle the
  // command in the CPU caches; it must be quick and have no side effects.
  bool receive(uint8_t* out, size_t capacity, Received& info, int timeout_ms,
               const std::function<void()>& rehearse = nullptr);
  Stats stats() const;

 private:
  struct Impl;
  std::unique_ptr<Impl> impl_;
};

constexpr size_t kMaxPayload = 60000;

}  // namespace pqcf
