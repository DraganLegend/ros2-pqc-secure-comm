// Message layout and helpers shared by both ends. Integers are little-endian.
#pragma once

#include <arpa/inet.h>
#include <netdb.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <cstring>
#include <string>

#include "one_time.hpp"
#include "ros2_pqc_fast/crypto.hpp"

namespace pqcf {

static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "big-endian hosts are not supported");

enum Type : uint8_t { kInit = 1, kResponse = 2, kAuth = 3, kControl = 4, kData = 5, kAudit = 6, kWake = 7, kCookie = 8, kKeys = 9,
                      kAlive = 10 };
constexpr uint8_t kVersion = 3;
constexpr int64_t kMs = 1'000'000;
constexpr int64_t kSecond = 1'000'000'000;
constexpr int64_t kHandshakeTimeout = 500 * kMs;
constexpr int64_t kPendingLifetime = kSecond;
constexpr int64_t kKeepalive = 100 * kMs;
constexpr int64_t kPeerTimeout = 500 * kMs;
constexpr int64_t kSenderTimeout = 5 * kSecond;   // the receiver drops the session of a sender that is gone
constexpr int64_t kAuditTimeout = 5 * kSecond;    // later the receiver keeps the one-time signatures instead
constexpr int64_t kClockTolerance = 20 * kMs;     // drift between the two clocks within one session
constexpr size_t kMaxBatch = 256;
constexpr size_t kKeyBatch = 64;     // one-time keys announced together
constexpr size_t kKeySupply = 512;   // one-time keys the sender keeps announced
constexpr uint64_t kLeaving = 1;       // in ALIVE: the sender is closing down
constexpr size_t kMaxPublishers = 32;  // of one identity on one topic at the same time
constexpr size_t kCookieBytes = 16;
constexpr size_t kCookieOffset = 12;  // in INIT, after type, version, reserved and the sender's id

// Chosen at random by each Sender. The nodes of a host share one identity, so the identity alone cannot tell whether a
// session replaces an earlier one or belongs to another node.
using Publisher = std::array<uint8_t, 16>;

// Sent in clear, authenticated as AEAD associated data.
struct __attribute__((packed)) Header {
  uint8_t type;
  uint8_t version;
  uint16_t reserved;
  uint64_t session;
  uint64_t counter;
  int64_t stamp;     // sender's CLOCK_BOOTTIME
  uint32_t ttl_ms;
};
static_assert(sizeof(Header) == 32, "wire format");

// CLOCK_BOOTTIME never steps and keeps running during suspend.
inline int64_t now_ns() {
  timespec t;
  clock_gettime(CLOCK_BOOTTIME, &t);
  return t.tv_sec * kSecond + t.tv_nsec;
}

// Changes in a child process after fork(). A copied channel would seal different commands with the same nonces.
unsigned fork_generation();

// For logging names that a peer sent.
inline std::string printable(const std::string& text) {
  std::string out;
  for (const char c : text.substr(0, 64)) out += (c >= ' ' && c <= '~') ? c : '?';
  return out;
}

class Writer {
 public:
  template <typename T>
  Writer& number(T value) {
    return raw(&value, sizeof value);
  }
  Writer& raw(const void* data, size_t len) {
    const auto* bytes = static_cast<const uint8_t*>(data);
    out.insert(out.end(), bytes, bytes + len);
    return *this;
  }
  Writer& text(const std::string& value) {
    number(static_cast<uint32_t>(value.size()));
    return raw(value.data(), value.size());
  }
  Bytes out;
};

class Reader {
 public:
  Reader(const uint8_t* data, size_t len) : data_(data), left_(len) {}
  const uint8_t* raw(size_t len) {
    if (len > left_) throw Error("truncated message");
    const auto* out = data_;
    data_ += len;
    left_ -= len;
    return out;
  }
  template <typename T>
  T number() {
    T value;
    std::memcpy(&value, raw(sizeof value), sizeof value);
    return value;
  }
  std::string text() {
    const auto len = number<uint32_t>();
    if (len > 255) throw Error("text is too long");
    const auto* bytes = raw(len);
    return {reinterpret_cast<const char*>(bytes), len};
  }
  void end() const {
    if (left_ != 0) throw Error("trailing bytes");
  }

 private:
  const uint8_t* data_;
  size_t left_;
};

inline Hash context_hash(const std::string& scope, const std::string& topic, const std::string& type) {
  Writer w;
  w.text("ros2-pqc-fast v3 X25519+ML-KEM-768 ML-DSA-44 LM-OTS-SHA256/192 AES-256-GCM").text(scope).text(topic).text(type);
  return sha256({{w.out.data(), w.out.size()}});
}

struct SessionKeys {
  Key response, auth, control, data, audit;
  Hash transcript;
  SessionKeys(const Bytes& secret, const Hash& hash)
      : response(hkdf(secret, hash, "response")), auth(hkdf(secret, hash, "auth")),
        control(hkdf(secret, hash, "control")), data(hkdf(secret, hash, "data")),
        audit(hkdf(secret, hash, "audit")), transcript(hash) {}
  ~SessionKeys() {
    for (Key* key : {&response, &auth, &control, &data, &audit}) wipe(key->data(), key->size());
  }
};

inline Bytes seal_message(const Key& key, const Header& header, const Bytes& body) {
  Bytes frame(sizeof header + body.size() + kTag);
  std::memcpy(frame.data(), &header, sizeof header);
  Aead(key, true).seal(header.counter, frame.data(), sizeof header, body.data(), body.size(),
                       frame.data() + sizeof header);
  return frame;
}
inline bool open_message(const Key& key, const Header& header, const Bytes& frame, Bytes& body) {
  if (frame.size() < sizeof header + kTag) return false;
  body.resize(frame.size() - sizeof header - kTag);
  return Aead(key, false).open(header.counter, frame.data(), sizeof header, frame.data() + sizeof header,
                               frame.size() - sizeof header, body.data());
}

inline Bytes audit_message(const Hash& context, const Hash& transcript, uint64_t first, const Hash* leaves, size_t n) {
  Writer w;
  w.raw(context.data(), 32).raw(transcript.data(), 32).number(first).raw(leaves, n * sizeof(Hash));
  return w.out;
}

// What the ML-DSA signature over a batch of one-time keys covers.
inline Bytes keys_message(const Hash& context, const Hash& transcript, int w, uint64_t first, const OneTimePublic* keys,
                          size_t n) {
  Writer out;
  out.raw(context.data(), 32).raw(transcript.data(), 32).number(static_cast<uint8_t>(w)).number(first);
  return out.raw(keys, n * sizeof(OneTimePublic)).out;
}

inline const OneTimeParameters& one_time_parameters(bool shared_memory) {
  return shared_memory ? kOneTimeQuick : kOneTimeCompact;
}

inline sockaddr_in parse_address(const std::string& text) {
  const auto colon = text.rfind(':');
  if (colon == std::string::npos) throw Error("address must be host:port, got '" + text + "'");
  addrinfo hints{}, *found = nullptr;
  hints.ai_family = AF_INET;
  hints.ai_socktype = SOCK_DGRAM;
  if (getaddrinfo(text.substr(0, colon).c_str(), text.substr(colon + 1).c_str(), &hints, &found) != 0 || !found) {
    throw Error("cannot resolve address " + text);
  }
  sockaddr_in out;
  std::memcpy(&out, found->ai_addr, sizeof out);
  freeaddrinfo(found);
  return out;
}

struct Socket {
  Socket() : fd(socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0)) {
    if (fd < 0) throw Error("cannot create socket");
  }
  ~Socket() { close(fd); }
  Socket(const Socket&) = delete;
  Socket& operator=(const Socket&) = delete;
  int fd;
};

}  // namespace pqcf
