#define OPENSSL_SUPPRESS_DEPRECATED  // the EVP interface costs several times the hash itself on one block
#include "one_time.hpp"

#include <openssl/crypto.h>
#include <openssl/sha.h>

#include <algorithm>
#include <cstring>

namespace pqcf {
namespace {

constexpr size_t kN = kOneTimeHash;
constexpr uint16_t kPublic = 0x8080, kMessage = 0x8181, kRandomizer = 0xfffd;

void put16(uint8_t* out, uint32_t value) {
  out[0] = static_cast<uint8_t>(value >> 8);
  out[1] = static_cast<uint8_t>(value);
}
void put32(uint8_t* out, uint32_t value) {
  put16(out, value >> 16);
  put16(out + 2, value & 0xffff);
}

// One padded SHA-256 block: id (16), q (4), chain (2), step (1), node (24).
class ChainBlock {
 public:
  ChainBlock(const OneTimeKeys::Id& id, uint32_t q) {
    std::memcpy(block_, id.data(), 16);
    put32(block_ + 16, q);
    block_[47] = 0x80;
    put16(block_ + 62, 47 * 8);
  }
  void hash(int chain, int step, uint8_t* node) {
    put16(block_ + 20, static_cast<uint32_t>(chain));
    block_[22] = static_cast<uint8_t>(step);
    std::memcpy(block_ + 23, node, kN);
    SHA256_CTX ctx;
    SHA256_Init(&ctx);
    SHA256_Transform(&ctx, block_);
    for (size_t i = 0; i < kN / 4; ++i) put32(node + 4 * i, ctx.h[i]);
  }

 private:
  uint8_t block_[64]{};
};

// The w-bit digits of the message hash and its checksum.
struct Digits {
  Digits(const OneTimeParameters& p, const OneTimeKeys::Id& id, uint32_t q, const uint8_t* randomizer,
         const OneTimeMessage& message) {
    uint8_t prefix[22 + kN], full[32], digest[kN + 2];
    std::memcpy(prefix, id.data(), 16);
    put32(prefix + 16, q);
    put16(prefix + 20, kMessage);
    std::memcpy(prefix + 22, randomizer, kN);
    SHA256_CTX ctx;
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, prefix, sizeof prefix);
    SHA256_Update(&ctx, message.head, message.head_len);
    SHA256_Update(&ctx, message.body, message.body_len);
    SHA256_Final(full, &ctx);
    std::memcpy(digest, full, kN);
    const int per_byte = 8 / p.w, mask = (1 << p.w) - 1;
    const auto digit = [&](int i) { return digest[i / per_byte] >> (8 - p.w * (i % per_byte + 1)) & mask; };
    uint32_t checksum = 0;
    for (int i = 0; i < static_cast<int>(kN) * per_byte; ++i) checksum += static_cast<uint32_t>(mask - digit(i));
    put16(digest + kN, checksum << p.checksum_shift);
    for (int i = 0; i < p.chains; ++i) value[i] = static_cast<uint8_t>(digit(i));
  }
  uint8_t value[128];
};

class PublicHash {
 public:
  PublicHash(const OneTimeKeys::Id& id, uint32_t q) {
    uint8_t prefix[22];
    std::memcpy(prefix, id.data(), 16);
    put32(prefix + 16, q);
    put16(prefix + 20, kPublic);
    SHA256_Init(&ctx_);
    SHA256_Update(&ctx_, prefix, sizeof prefix);
  }
  OneTimePublic finish(const uint8_t* ends, int chains) {
    uint8_t full[32];
    SHA256_Update(&ctx_, ends, static_cast<size_t>(chains) * kN);
    SHA256_Final(full, &ctx_);
    OneTimePublic out;
    std::memcpy(out.data(), full, kN);
    return out;
  }

 private:
  SHA256_CTX ctx_;
};

}  // namespace

OneTimeKeys::Id OneTimeKeys::id_for(const Hash& transcript) {
  static const char label[] = "ros2-pqc-fast one-time id";
  const auto hash = sha256({{label, sizeof label}, {transcript.data(), transcript.size()}});
  Id id;
  std::memcpy(id.data(), hash.data(), id.size());
  return id;
}

OneTimeKeys::OneTimeKeys(const OneTimeParameters& parameters, const Hash& transcript)
    : parameters_(parameters), id_(id_for(transcript)) {
  random_bytes(secret_.data(), secret_.size());
}

// H(id, q, chain, 0xff, secret), as in RFC 8554 appendix A.
void OneTimeKeys::start(uint32_t q, int chain, uint8_t* node) const {
  uint8_t input[23 + 32], full[32];
  std::memcpy(input, id_.data(), 16);
  put32(input + 16, q);
  put16(input + 20, static_cast<uint32_t>(chain));
  input[22] = 0xff;
  std::memcpy(input + 23, secret_.data(), secret_.size());
  SHA256_CTX ctx;
  SHA256_Init(&ctx);
  SHA256_Update(&ctx, input, sizeof input);
  SHA256_Final(full, &ctx);
  OPENSSL_cleanse(&ctx, sizeof ctx);
  std::memcpy(node, full, kN);
  OPENSSL_cleanse(input, sizeof input);
}

OneTimePublic OneTimeKeys::make(uint32_t q, Table* table) const {
  const int steps = (1 << parameters_.w) - 1;
  uint8_t ends[kMaxOneTimeSignature];
  if (table) {
    table->q = q;
    start(q, kRandomizer, table->randomizer.data());
    table->nodes.resize(static_cast<size_t>(parameters_.chains) * (static_cast<size_t>(steps) + 1) * kN);
  }
  ChainBlock block(id_, q);
  uint8_t* out = table ? table->nodes.data() : nullptr;
  for (int chain = 0; chain < parameters_.chains; ++chain) {
    uint8_t* node = ends + static_cast<size_t>(chain) * kN;
    start(q, chain, node);
    for (int step = 0;; ++step) {
      if (out) out = std::copy(node, node + kN, out);
      if (step == steps) break;
      block.hash(chain, step, node);
    }
  }
  return PublicHash(id_, q).finish(ends, parameters_.chains);
}

void OneTimeKeys::sign(uint32_t q, const OneTimeMessage& message, const Table* table, uint8_t* signature) const {
  const bool prepared = table && table->q == q && !table->nodes.empty();
  if (prepared) std::copy(table->randomizer.begin(), table->randomizer.end(), signature);
  else start(q, kRandomizer, signature);
  const Digits digits(parameters_, id_, q, signature, message);
  ChainBlock block(id_, q);
  const size_t per_chain = (size_t{1} << parameters_.w) * kN;
  for (int chain = 0; chain < parameters_.chains; ++chain) {
    uint8_t* node = signature + static_cast<size_t>(chain + 1) * kN;
    const int digit = digits.value[chain];
    if (prepared) {
      std::memcpy(node, table->nodes.data() + static_cast<size_t>(chain) * per_chain + static_cast<size_t>(digit) * kN, kN);
      continue;
    }
    start(q, chain, node);
    for (int step = 0; step < digit; ++step) block.hash(chain, step, node);
  }
}

void OneTimeKeys::Table::touch() const {
  volatile uint8_t sink = 0;
  for (size_t i = 0; i < nodes.size(); i += 64) sink = nodes[i];
  (void)sink;
}

OneTimePublic one_time_recover(const OneTimeParameters& parameters, const OneTimeKeys::Id& id, uint32_t q,
                               const OneTimeMessage& message, const uint8_t* signature) {
  const Digits digits(parameters, id, q, signature, message);
  uint8_t ends[kMaxOneTimeSignature];
  std::memcpy(ends, signature + kN, static_cast<size_t>(parameters.chains) * kN);
  ChainBlock block(id, q);
  for (int chain = 0; chain < parameters.chains; ++chain) {
    for (int step = digits.value[chain]; step < (1 << parameters.w) - 1; ++step) {
      block.hash(chain, step, ends + static_cast<size_t>(chain) * kN);
    }
  }
  return PublicHash(id, q).finish(ends, parameters.chains);
}

}  // namespace pqcf
