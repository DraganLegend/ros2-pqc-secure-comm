// Thin wrappers over OpenSSL 3 and liboqs. Every failure throws; nothing falls back.
#pragma once

#include <array>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include <openssl/evp.h>

namespace pqcf {

using Bytes = std::vector<uint8_t>;
using Key = std::array<uint8_t, 32>;
using Hash = std::array<uint8_t, 32>;

struct Error : std::runtime_error {
  using std::runtime_error::runtime_error;
};

constexpr size_t kTag = 16;

void random_bytes(uint8_t* out, size_t len);
void wipe(void* data, size_t len);
Hash sha256(std::initializer_list<std::pair<const void*, size_t>> parts);
// HKDF-SHA256, extract and expand to one 32-byte key.
Key hkdf(const Bytes& secret, const Hash& salt, const std::string& label);

// AES-256-GCM with a counter nonce. One object per key and direction; the key schedule is reused.
// seal() refuses to reuse or go back in the counter, so a nonce can never repeat under one key.
class Aead {
 public:
  Aead(const Key& key, bool encrypt);
  ~Aead();
  Aead(const Aead&) = delete;
  Aead& operator=(const Aead&) = delete;

  // out must hold len + kTag bytes.
  void seal(uint64_t counter, const uint8_t* aad, size_t aad_len, const uint8_t* in, size_t len, uint8_t* out);
  // Returns false if authentication fails. out must hold len - kTag bytes.
  bool open(uint64_t counter, const uint8_t* aad, size_t aad_len, const uint8_t* in, size_t len, uint8_t* out);

 private:
  EVP_CIPHER_CTX* ctx_;
  uint64_t next_ = 0;
};

// Ephemeral X25519 + ML-KEM-768. Secrets are wiped on destruction.
struct EphemeralInitiator {
  EphemeralInitiator();
  ~EphemeralInitiator();
  EphemeralInitiator(const EphemeralInitiator&) = delete;
  EphemeralInitiator& operator=(const EphemeralInitiator&) = delete;

  std::array<uint8_t, 32> x_public;
  Bytes kem_public;
  // Concatenation of both shared secrets.
  Bytes finish(const uint8_t* peer_x, const uint8_t* ciphertext) const;

 private:
  EVP_PKEY* x_;
  Bytes kem_secret_;
};
constexpr size_t kKemPublic = 1184;
constexpr size_t kKemCiphertext = 1088;

struct Encapsulated {
  std::array<uint8_t, 32> x_public;
  Bytes ciphertext;
  Bytes secret;
};
Encapsulated encapsulate(const uint8_t* peer_x, const uint8_t* kem_public);

constexpr size_t kSigPublic = 1312;   // ML-DSA-44, FIPS 204
constexpr size_t kSigSecret = 2560;
constexpr size_t kSignature = 2420;
struct SigningKey {
  Bytes public_key, secret;
};
SigningKey generate_signing_key();
// The message as it is. The caller must make sure that a message for one purpose cannot be taken for another.
Bytes sign_raw(const Bytes& secret, const Bytes& message);
bool verify_raw(const Bytes& public_key, const Bytes& message, const uint8_t* sig, size_t len);
Bytes sign(const Bytes& secret, const std::string& label, const Bytes& message);
bool verify(const Bytes& public_key, const std::string& label, const Bytes& message, const uint8_t* sig, size_t len);

}  // namespace pqcf
