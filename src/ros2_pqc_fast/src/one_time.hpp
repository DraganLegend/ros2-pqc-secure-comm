// LM-OTS one-time signatures (RFC 8554, with the SHA-256/192 parameters of NIST SP 800-208).
//
// Every command carries one, so the receiver holds proof of who sent it before it acts. The public keys are
// made ahead of time and vouched for by an ML-DSA-44 signature over a batch of them; what is left to do per
// command is a few hundred hashes at most. Key number q signs command number q of a session and nothing else.
#pragma once

#include <array>

#include "ros2_pqc_fast/crypto.hpp"

namespace pqcf {

constexpr size_t kOneTimeHash = 24;
using OneTimePublic = std::array<uint8_t, kOneTimeHash>;

// w bits are signed per hash chain. More bits: shorter signature, more hashing.
struct OneTimeParameters {
  int w, chains, checksum_shift;
  size_t signature_size() const { return kOneTimeHash * (static_cast<size_t>(chains) + 1); }
};
constexpr OneTimeParameters kOneTimeQuick{2, 101, 6};    // 2448 bytes, for shared memory
constexpr OneTimeParameters kOneTimeCompact{4, 51, 4};   // 1248 bytes, a Twist fits one network packet
constexpr size_t kMaxOneTimeSignature = 2448;

struct OneTimeMessage {
  const void* head;
  size_t head_len;
  const void* body;
  size_t body_len;
};

class OneTimeKeys {
 public:
  using Id = std::array<uint8_t, 16>;
  OneTimeKeys(const OneTimeParameters& parameters, const Hash& transcript);  // with a random secret
  ~OneTimeKeys() { wipe(secret_.data(), secret_.size()); }
  OneTimeKeys(const OneTimeKeys&) = delete;
  OneTimeKeys& operator=(const OneTimeKeys&) = delete;

  // All chain values of one key. With it signing is only copying.
  struct Table {
    uint32_t q = 0;
    std::array<uint8_t, kOneTimeHash> randomizer;
    Bytes nodes;
    void touch() const;  // keeps it in the CPU cache
  };
  OneTimePublic make(uint32_t q, Table* table = nullptr) const;
  void sign(uint32_t q, const OneTimeMessage& message, const Table* table, uint8_t* signature) const;

  static Id id_for(const Hash& transcript);

 private:
  void start(uint32_t q, int chain, uint8_t* node) const;
  const OneTimeParameters parameters_;
  const Id id_;
  Key secret_;
};

// The public key for which this signature is valid. The caller compares it with the expected one.
OneTimePublic one_time_recover(const OneTimeParameters& parameters, const OneTimeKeys::Id& id, uint32_t q,
                               const OneTimeMessage& message, const uint8_t* signature);

}  // namespace pqcf
