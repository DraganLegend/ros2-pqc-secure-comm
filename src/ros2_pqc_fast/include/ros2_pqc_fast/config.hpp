#pragma once

#include <map>
#include <string>
#include <utility>

#include "ros2_pqc_fast/crypto.hpp"

namespace pqcf {

using PeerId = std::pair<std::string, std::string>;  // (source_id, key_id)

// Same file format and strictness as ros2_pqc_crypto.key_store.TrustStore, with two more optional fields per entry:
//   not_after: seconds since 1970; the key is not trusted from then on
//   commands:  false for a peer that we send commands to but do not take any from
class TrustStore {
 public:
  explicit TrustStore(std::string path);
  // Reads the file again if it changed. While it is missing or invalid no key is trusted.
  // Returns true if the set of keys may have changed.
  bool reload_if_changed();
  // Empty if not trusted.
  Bytes find(const PeerId& id) const;
  // The same for a peer that wants to send commands to us.
  Bytes find_commander(const PeerId& id) const;
  const std::string& error() const { return error_; }

 private:
  void parse();
  std::string path_;
  std::string version_;
  std::string error_;
  struct Entry {
    Bytes key;
    int64_t not_after;
    bool commands;
  };
  std::map<PeerId, Entry> keys_;
  std::vector<std::string> key_files_;
};

// How a receiver waits for the next command.
//   block:   sleep until woken; no extra CPU
//   predict: sleep, but busy-poll shortly before the next command of a periodic stream is due
//   spin:    busy-poll all the time; uses one CPU core
enum class Wait { kBlock, kPredict, kSpin };

struct Config {
  // Reads the YAML file, or $ROS2_PQC_CONFIG, or /etc/ros2_pqc/fast.yaml if path is empty.
  static Config load(const std::string& path, const std::string& topic);

  PeerId identity;
  Bytes private_key;
  // Tells the installations on one machine apart, also if their names are equal. Stays the same when keys are replaced.
  std::string installation;
  std::string trust_store;
  std::string scope;            // for example the robot's namespace
  std::string receiver_id;      // source_id of the only receiver a sender will talk to
  std::string address;          // sender: where the receiver listens
  std::string interface;        // sender: use only this network device, for example the one of a VPN
  std::string listen;           // receiver
  uint32_t ttl_ms = 500;        // sender: stamped on records. receiver: upper limit
  Wait wait = Wait::kPredict;
  double spin_budget = 0.2;     // predict: largest share of the period spent polling before the due time
  bool shared_memory = true;    // used when both ends can open the same segment, otherwise UDP
  uint32_t rekey_s = 120;
  uint32_t audit_period_ms = 1000;
  std::string audit_log;        // receiver: append signed evidence here
  uint32_t audit_max_mb = 0;    // disk space for the audit log; the oldest part is removed. 0: no limit

  // No session is used longer than this, even if replacing it keeps failing.
  int64_t rekey_limit() const { return (static_cast<int64_t>(rekey_s) + 60) * 1'000'000'000; }
};

}  // namespace pqcf
