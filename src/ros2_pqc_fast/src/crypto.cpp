#include "ros2_pqc_fast/crypto.hpp"

#include <pthread.h>

#include <atomic>
#include <cstring>

#include <openssl/core_names.h>
#include <openssl/crypto.h>
#include <openssl/kdf.h>
#include <openssl/params.h>
#include <openssl/rand.h>
#include <openssl/sha.h>
#include <oqs/oqs.h>

#include "wire.hpp"

namespace pqcf {
namespace {

void check(bool ok, const char* what) {
  if (!ok) throw Error(std::string("crypto failure: ") + what);
}

Bytes x25519(EVP_PKEY* own, const uint8_t* peer) {
  std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)> pub(
      EVP_PKEY_new_raw_public_key(EVP_PKEY_X25519, nullptr, peer, 32), EVP_PKEY_free);
  check(pub != nullptr, "x25519 public key");
  std::unique_ptr<EVP_PKEY_CTX, decltype(&EVP_PKEY_CTX_free)> ctx(EVP_PKEY_CTX_new(own, nullptr), EVP_PKEY_CTX_free);
  Bytes out(32);
  size_t len = out.size();
  // OpenSSL rejects an all-zero result, which a low-order peer key would give.
  check(ctx && EVP_PKEY_derive_init(ctx.get()) == 1 && EVP_PKEY_derive_set_peer(ctx.get(), pub.get()) == 1 &&
            EVP_PKEY_derive(ctx.get(), out.data(), &len) == 1 && len == 32,
        "x25519 derive");
  return out;
}

EVP_PKEY* x25519_generate(std::array<uint8_t, 32>& pub) {
  EVP_PKEY* key = EVP_PKEY_Q_keygen(nullptr, nullptr, "X25519");
  size_t len = pub.size();
  check(key && EVP_PKEY_get_raw_public_key(key, pub.data(), &len) == 1 && len == 32, "x25519 keygen");
  return key;
}

Bytes labelled(const std::string& label, const Bytes& message) {
  Bytes out(label.begin(), label.end());
  out.push_back(0);
  out.insert(out.end(), message.begin(), message.end());
  return out;
}

void nonce(uint64_t counter, uint8_t out[12]) {
  std::memset(out, 0, 4);
  std::memcpy(out + 4, &counter, 8);
}

}  // namespace

unsigned fork_generation() {
  static std::atomic<unsigned> generation{0};
  static const int registered = pthread_atfork(nullptr, nullptr, [] { ++generation; });
  if (registered != 0) throw Error("cannot watch for fork()");
  return generation.load(std::memory_order_relaxed);
}

void random_bytes(uint8_t* out, size_t len) { check(RAND_bytes(out, static_cast<int>(len)) == 1, "random"); }
void wipe(void* data, size_t len) { OPENSSL_cleanse(data, len); }

Hash sha256(std::initializer_list<std::pair<const void*, size_t>> parts) {
  // Called for every record by the audit path; reuse the context.
  thread_local std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx(EVP_MD_CTX_new(), EVP_MD_CTX_free);
  Hash out;
  check(EVP_DigestInit_ex(ctx.get(), EVP_sha256(), nullptr) == 1, "sha256");
  for (const auto& part : parts) check(EVP_DigestUpdate(ctx.get(), part.first, part.second) == 1, "sha256");
  check(EVP_DigestFinal_ex(ctx.get(), out.data(), nullptr) == 1, "sha256");
  return out;
}

Key hkdf(const Bytes& secret, const Hash& salt, const std::string& label) {
  std::unique_ptr<EVP_KDF, decltype(&EVP_KDF_free)> kdf(EVP_KDF_fetch(nullptr, "HKDF", nullptr), EVP_KDF_free);
  std::unique_ptr<EVP_KDF_CTX, decltype(&EVP_KDF_CTX_free)> ctx(EVP_KDF_CTX_new(kdf.get()), EVP_KDF_CTX_free);
  char digest[] = "SHA256";
  OSSL_PARAM params[] = {
      OSSL_PARAM_construct_utf8_string(OSSL_KDF_PARAM_DIGEST, digest, 0),
      OSSL_PARAM_construct_octet_string(OSSL_KDF_PARAM_KEY, const_cast<uint8_t*>(secret.data()), secret.size()),
      OSSL_PARAM_construct_octet_string(OSSL_KDF_PARAM_SALT, const_cast<uint8_t*>(salt.data()), salt.size()),
      OSSL_PARAM_construct_octet_string(OSSL_KDF_PARAM_INFO, const_cast<char*>(label.data()), label.size()),
      OSSL_PARAM_construct_end()};
  Key out;
  check(ctx && EVP_KDF_derive(ctx.get(), out.data(), out.size(), params) == 1, "hkdf");
  return out;
}

Aead::Aead(const Key& key, bool encrypt) : ctx_(EVP_CIPHER_CTX_new()) {
  check(ctx_ && EVP_CipherInit_ex(ctx_, EVP_aes_256_gcm(), nullptr, key.data(), nullptr, encrypt) == 1, "aead init");
}
Aead::~Aead() { EVP_CIPHER_CTX_free(ctx_); }

void Aead::seal(uint64_t counter, const uint8_t* aad, size_t aad_len, const uint8_t* in, size_t len, uint8_t* out) {
  check(counter >= next_ && counter != UINT64_MAX, "nonce reuse");
  next_ = counter + 1;
  uint8_t iv[12];
  nonce(counter, iv);
  int n = 0;
  check(EVP_EncryptInit_ex(ctx_, nullptr, nullptr, nullptr, iv) == 1 &&
            EVP_EncryptUpdate(ctx_, nullptr, &n, aad, static_cast<int>(aad_len)) == 1 &&
            EVP_EncryptUpdate(ctx_, out, &n, in, static_cast<int>(len)) == 1 &&
            EVP_EncryptFinal_ex(ctx_, out + len, &n) == 1 &&
            EVP_CIPHER_CTX_ctrl(ctx_, EVP_CTRL_GCM_GET_TAG, kTag, out + len) == 1,
        "seal");
}

bool Aead::open(uint64_t counter, const uint8_t* aad, size_t aad_len, const uint8_t* in, size_t len, uint8_t* out) {
  if (len < kTag) return false;
  uint8_t iv[12];
  nonce(counter, iv);
  const size_t body = len - kTag;
  int n = 0;
  return EVP_DecryptInit_ex(ctx_, nullptr, nullptr, nullptr, iv) == 1 &&
         EVP_DecryptUpdate(ctx_, nullptr, &n, aad, static_cast<int>(aad_len)) == 1 &&
         EVP_DecryptUpdate(ctx_, out, &n, in, static_cast<int>(body)) == 1 &&
         EVP_CIPHER_CTX_ctrl(ctx_, EVP_CTRL_GCM_SET_TAG, kTag, const_cast<uint8_t*>(in + body)) == 1 &&
         EVP_DecryptFinal_ex(ctx_, out + body, &n) == 1;
}

EphemeralInitiator::EphemeralInitiator()
    : kem_public(kKemPublic), x_(x25519_generate(x_public)), kem_secret_(OQS_KEM_ml_kem_768_length_secret_key) {
  check(OQS_KEM_ml_kem_768_keypair(kem_public.data(), kem_secret_.data()) == OQS_SUCCESS, "ml-kem keygen");
}
EphemeralInitiator::~EphemeralInitiator() {
  EVP_PKEY_free(x_);
  wipe(kem_secret_.data(), kem_secret_.size());
}

Bytes EphemeralInitiator::finish(const uint8_t* peer_x, const uint8_t* ciphertext) const {
  Bytes secret = x25519(x_, peer_x);
  secret.resize(64);
  check(OQS_KEM_ml_kem_768_decaps(secret.data() + 32, ciphertext, kem_secret_.data()) == OQS_SUCCESS, "ml-kem decaps");
  return secret;
}

Encapsulated encapsulate(const uint8_t* peer_x, const uint8_t* kem_public) {
  Encapsulated out;
  std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)> own(x25519_generate(out.x_public), EVP_PKEY_free);
  out.secret = x25519(own.get(), peer_x);
  out.secret.resize(64);
  out.ciphertext.resize(kKemCiphertext);
  check(OQS_KEM_ml_kem_768_encaps(out.ciphertext.data(), out.secret.data() + 32, kem_public) == OQS_SUCCESS,
        "ml-kem encaps");
  return out;
}

SigningKey generate_signing_key() {
  SigningKey out{Bytes(kSigPublic), Bytes(kSigSecret)};
  check(OQS_SIG_ml_dsa_44_keypair(out.public_key.data(), out.secret.data()) == OQS_SUCCESS, "ml-dsa keygen");
  return out;
}

Bytes sign_raw(const Bytes& secret, const Bytes& message) {
  if (secret.size() != kSigSecret) throw Error("ML-DSA-44 private key has the wrong length");
  Bytes sig(kSignature);
  size_t len = 0;
  check(OQS_SIG_ml_dsa_44_sign(sig.data(), &len, message.data(), message.size(), secret.data()) == OQS_SUCCESS &&
            len == kSignature,
        "ml-dsa sign");
  return sig;
}

bool verify_raw(const Bytes& public_key, const Bytes& message, const uint8_t* sig, size_t len) {
  if (public_key.size() != kSigPublic || len != kSignature) return false;
  return OQS_SIG_ml_dsa_44_verify(message.data(), message.size(), sig, len, public_key.data()) == OQS_SUCCESS;
}

Bytes sign(const Bytes& secret, const std::string& label, const Bytes& message) {
  return sign_raw(secret, labelled(label, message));
}

bool verify(const Bytes& public_key, const std::string& label, const Bytes& message, const uint8_t* sig, size_t len) {
  return verify_raw(public_key, labelled(label, message), sig, len);
}

}  // namespace pqcf
