#include <fcntl.h>
#include <poll.h>
#include <sys/prctl.h>
#include <sys/stat.h>

#include <algorithm>
#include <atomic>
#include <cerrno>
#include <condition_variable>
#include <deque>
#include <filesystem>
#include <map>
#include <mutex>
#include <set>
#include <thread>

#include <openssl/crypto.h>

#include "ros2_pqc_fast/channel.hpp"
#include "ros2_pqc_fast/ring.hpp"
#include "predictor.hpp"
#include "wire.hpp"

namespace pqcf {
namespace {

// Hashes of consecutive commands, signed by the sender.
struct Batch {
  uint64_t first;
  std::vector<Hash> leaves;
  Bytes signature;
};

// One-time keys of consecutive commands, signed by the sender.
struct KeyBatch {
  uint64_t first;
  std::vector<OneTimePublic> keys;
  Bytes signature;
};

struct Record {
  Header header;
  Bytes payload;  // followed by the one-time signature
  size_t len;     // of the payload alone
  Hash leaf;
  int64_t time;
};

struct Session {
  Session(const SessionKeys& secrets, uint64_t session_id)
      : id(session_id), data(secrets.data, false), control(secrets.control, true), audit(secrets.audit, false),
        transcript(secrets.transcript), one_time_id(OneTimeKeys::id_for(transcript)), created(now_ns()) {}
  const uint64_t id;
  PeerId peer;
  Publisher publisher{};
  Bytes peer_key;
  Aead data;     // reader thread
  Aead control;  // worker thread, like the counters below
  Aead audit;
  const Hash transcript;
  const OneTimeKeys::Id one_time_id;
  const int64_t created;
  int64_t clock_offset = 0;  // our clock when we replied minus the sender's clock when it answered
  std::unique_ptr<Ring> ring;
  uint64_t control_counter = 0;
  uint64_t alive_counter = 0;
  int64_t heard = created;  // last sign of life of the sender
  int64_t leaving = 0;      // when the sender said that it is closing down
  bool farewell = false;    // the sender was told that this session is closed
  std::set<uint64_t> audits_seen;  // batches may arrive out of order or more than once
  std::deque<Record> unaudited;
  std::deque<Batch> batches;
  std::deque<KeyBatch> key_batches;  // as long as they may be needed to prove a command
  uint64_t settled = 0;
  void settle_front() {
    settled = unaudited.front().header.counter;
    unaudited.pop_front();
    while (!key_batches.empty() && key_batches.front().first + kKeyBatch <= settled) key_batches.pop_front();
  }

  // Both threads.
  std::mutex keys_mutex;
  std::vector<std::pair<uint64_t, OneTimePublic>> keys = std::vector<std::pair<uint64_t, OneTimePublic>>(2 * kKeySupply);

  uint64_t last_counter = 0;  // reader thread
  std::atomic<bool> started{false};
  Predictor predictor;
  std::atomic<bool> closed{false};
  std::atomic<int64_t> superseded{0};
  // Commands given to the application, and those of them the worker knows about. The session is kept until
  // they are equal, so that evidence is written for every one of them.
  std::atomic<uint64_t> delivered{0};
  uint64_t filed = 0;  // worker thread
};
using SessionPtr = std::shared_ptr<Session>;

struct Pending {
  std::unique_ptr<SessionKeys> keys;
  PeerId peer;
  Bytes peer_key;
  std::unique_ptr<Ring> ring;
  sockaddr_in from{};
  int64_t replied = 0;
};

struct Packet {
  Bytes frame;
  sockaddr_in from;
};

struct Bucket {
  double tokens = 5;
  int64_t time = 0;
  bool take(int64_t now, double rate, double burst) {
    tokens = std::min(burst, tokens + rate * static_cast<double>(now - time) / kSecond);
    time = now;
    if (tokens < 1) return false;
    tokens -= 1;
    return true;
  }
};

std::string hex(const uint8_t* data, size_t len) {
  std::string out;
  for (size_t i = 0; i < len; ++i) {
    out += "0123456789abcdef"[data[i] >> 4];
    out += "0123456789abcdef"[data[i] & 15];
  }
  return out;
}

// Lines of signed evidence. With a limit, a full part is renamed to <path>.<number> and the oldest parts are removed.
// The first line of a part contains the hash of the last line of the part before.
class EvidenceFile {
 public:
  EvidenceFile(std::string path, uint32_t max_mb, const Log& log)
      : path_(std::move(path)), part_bytes_(uint64_t{max_mb} * 1'000'000 / kParts), log_(log) {
    open_file();
    struct stat info;
    if (fstat(fd_, &info) != 0) throw Error("cannot open " + path_);
    if (!S_ISREG(info.st_mode)) return;  // devices may never end
    const auto older = parts();
    if (info.st_size == 0 && !older.empty()) read_last_line(older.back().second);
    if (info.st_size > 0 && !read_last_line(path_)) {
      half_line_ = true;  // after a power cut; the next line must not be appended to it
    }
    bytes_ = static_cast<uint64_t>(info.st_size);
  }
  ~EvidenceFile() {
    if (fd_ >= 0) ::close(fd_);
  }
  EvidenceFile(const EvidenceFile&) = delete;
  EvidenceFile& operator=(const EvidenceFile&) = delete;

  const Hash& previous() const { return previous_; }

  // Writes the whole line or nothing. On a full disk, the oldest part makes room.
  bool write(const std::string& line) {
    if (part_bytes_ && bytes_ && bytes_ + line.size() >= part_bytes_) next_part();
    while (!append((half_line_ ? "\n" : "") + line + "\n")) {
      if ((errno != ENOSPC && errno != EDQUOT) || !part_bytes_ || !remove_oldest()) return false;
    }
    half_line_ = false;
    bytes_ += line.size() + 1;
    previous_ = sha256({{line.data(), line.size()}});
    return true;
  }

 private:
  static constexpr size_t kParts = 8;

  void open_file() {
    // Root must not be led elsewhere by whoever owns the directory, nor lock that user out with a file of its own.
    const bool root = geteuid() == 0;
    fd_ = open(path_.c_str(), O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NONBLOCK | (root ? O_NOFOLLOW : 0), 0600);
    if (fd_ < 0) throw Error("cannot open " + path_);
    const auto slash = path_.find_last_of('/');
    struct stat file, folder;
    if (root && fstat(fd_, &file) == 0 && S_ISREG(file.st_mode) && file.st_nlink == 1 &&
        stat(slash == std::string::npos ? "." : path_.substr(0, slash + 1).c_str(), &folder) == 0) {
      (void)!fchown(fd_, folder.st_uid, folder.st_gid);
    }
  }
  bool append(const std::string& text) {
    for (size_t done = 0; done < text.size();) {
      const ssize_t n = ::write(fd_, text.data() + done, text.size() - done);
      if (n > 0) {
        done += static_cast<size_t>(n);
      } else if (errno != EINTR) {
        const int reason = errno;
        struct stat info;
        if (done && fstat(fd_, &info) == 0) (void)!ftruncate(fd_, info.st_size - static_cast<off_t>(done));
        errno = reason;
        return false;
      }
    }
    return true;
  }
  // False if the file ends in the middle of a line.
  bool read_last_line(const std::string& path) {
    const int fd = open(path.c_str(), O_RDONLY | O_CLOEXEC | O_NONBLOCK | (geteuid() == 0 ? O_NOFOLLOW : 0));
    struct stat info;
    if (fd < 0 || fstat(fd, &info) != 0 || !S_ISREG(info.st_mode)) {
      if (fd >= 0) ::close(fd);
      throw Error("cannot read " + path);
    }
    std::string line, last;
    char block[65536];
    bool complete = true;
    for (ssize_t n; (n = read(fd, block, sizeof block)) > 0;) {
      for (ssize_t i = 0; i < n; ++i) {
        complete = block[i] == '\n';
        if (complete) last = std::exchange(line, {});
        else line += block[i];
      }
    }
    ::close(fd);
    if (!complete) last = line;
    previous_ = sha256({{last.data(), last.size()}});
    return complete;
  }
  // (number, path) of the full parts, oldest first.
  std::vector<std::pair<uint64_t, std::string>> parts() const {
    const std::filesystem::path path(path_);
    const auto prefix = path.filename().string() + ".";
    std::vector<std::pair<uint64_t, std::string>> out;
    std::error_code error;
    for (const auto& item : std::filesystem::directory_iterator(path.has_parent_path() ? path.parent_path() : ".", error)) {
      const auto name = item.path().filename().string();
      if (name.compare(0, prefix.size(), prefix) != 0 || name.size() == prefix.size() || name.size() > prefix.size() + 18 ||
          name.find_first_not_of("0123456789", prefix.size()) != std::string::npos) continue;
      out.emplace_back(std::stoull(name.substr(prefix.size())), item.path().string());
    }
    std::sort(out.begin(), out.end());
    return out;
  }
  bool remove_oldest() {
    const auto older = parts();
    if (older.empty() || unlink(older.front().second.c_str()) != 0) return false;
    log_(false, "removed the oldest evidence, " + older.front().second + ", to make room");
    return true;
  }
  // If anything here fails, the present part grows further.
  void next_part() {
    const auto older = parts();
    const auto name = path_ + "." + std::to_string(older.empty() ? 1 : older.back().first + 1);
    if (rename(path_.c_str(), name.c_str()) != 0) return;
    const int full = fd_;
    try {
      open_file();
    } catch (const Error&) {
      fd_ = full;
      (void)!rename(name.c_str(), path_.c_str());
      return;
    }
    ::close(full);
    bytes_ = 0;
    half_line_ = false;
    for (size_t n = older.size() + 1; n >= kParts && remove_oldest(); --n) {}
  }

  const std::string path_;
  const uint64_t part_bytes_;
  const Log& log_;
  int fd_ = -1;
  bool half_line_ = false;
  uint64_t bytes_ = 0;
  Hash previous_{};
};

}  // namespace

struct Receiver::Impl {
  Impl(Config c, const std::string& topic, const std::string& type, Log l)
      : config(std::move(c)), log(std::move(l)), trust(config.trust_store),
        context(context_hash(config.scope, topic, type)), names(name_fields(config, topic, type)) {
    if (config.listen.empty()) throw Error("a receiver needs listen");
    if (!trust.error().empty()) throw Error(trust.error());
    const auto address = parse_address(config.listen);
    if (bind(socket.fd, reinterpret_cast<const sockaddr*>(&address), sizeof address) != 0) {
      throw Error("cannot listen on " + config.listen);
    }
    if (!config.audit_log.empty()) evidence = std::make_unique<EvidenceFile>(config.audit_log, config.audit_max_mb, log);
    worker = std::thread([this] { run(); });
  }
  ~Impl() {
    {
      std::lock_guard<std::mutex> lock(mutex);
      stop = true;
    }
    changed.notify_all();
    worker.join();
    // Keep a record of commands that were executed but not signed yet.
    if (last_record.time) records.emplace_back(last_session, std::move(last_record));
    for (auto& item : records) item.first->unaudited.push_back(std::move(item.second));
    for (auto& item : addresses) write_one_time(*item.first);
    if (!unwritten.empty()) log(true, "the evidence of the last commands could not be written: " + config.audit_log);
  }

  // ---- reader thread ----

  bool receive(uint8_t* out, size_t capacity, Received& info, int timeout_ms, const std::function<void()>& rehearse) {
    if (fork_generation() != opened_in) throw Error("channel was opened before fork(); open it in the child");
    std::lock_guard<std::mutex> one_reader(reader_mutex);
    if (last_record.time) {
      // Hashing for the audit happens here, after the command was already delivered.
      last_record.leaf = sha256({{&last_record.header, sizeof(Header)}, {last_record.payload.data(), last_record.len}});
      std::lock_guard<std::mutex> lock(mutex);
      records.emplace_back(last_session, std::move(last_record));
      last_record = Record{};
      last_session.reset();
    }
    prctl(PR_SET_TIMERSLACK, 1, 0, 0, 0);
    const int64_t deadline = now_ns() + timeout_ms * kMs;
    bool polling = config.wait == Wait::kSpin;
    for (unsigned round = 0;; ++round) {
      if (dirty.exchange(false, std::memory_order_acquire)) adopt_sessions();
      for (size_t i = 0; i < active.size(); ++i) {
        const size_t at = (turn + i) % active.size();
        auto& s = active[at];
        if (!s->ring) continue;
        const size_t len = s->ring->read(frame.data());
        if (len && accept(len, s, polling, out, capacity, info)) {
          turn = at + 1;  // a busy node must not keep the commands of the others waiting
          return true;
        }
        if (s->ring->broken()) close(s, "shared memory was corrupted");
      }
      // With shared memory the socket only carries handshakes, so look at it less often.
      if (!polling || round % (udp_data ? 1 : 64) == 0) {
        sockaddr_in from{};
        socklen_t from_len = sizeof from;
        const ssize_t len = recvfrom(socket.fd, frame.data(), frame.size(), 0, reinterpret_cast<sockaddr*>(&from), &from_len);
        if (len >= static_cast<ssize_t>(sizeof(Header)) && frame[1] == kVersion) {
          if (frame[0] == kData) {
            if (accept(static_cast<size_t>(len), nullptr, polling, out, capacity, info)) return true;
          } else {
            forward(static_cast<size_t>(len), from);
          }
        }
        if (len >= 0) {
          if (now_ns() >= deadline) return false;  // also while a flood keeps the socket readable
          continue;
        }
      }

      const int64_t now = now_ns();
      if (now >= deadline) return false;
      int64_t sleep_until = deadline;
      polling = config.wait == Wait::kSpin;
      if (config.wait == Wait::kPredict) {
        for (const auto& s : active) {
          int64_t begin, end;
          if (!s->predictor.window(now, begin, end)) continue;
          if (now >= begin) polling = true;
          else sleep_until = std::min(sleep_until, begin);
        }
      }
      if (polling) {
        rehearsal.run();
        if (rehearse && now - last_rehearsal > 50'000) {
          rehearse();
          last_rehearsal = now_ns();
        }
        cpu_relax();
        continue;
      }
      sleep(sleep_until - now);
    }
  }

  void sleep(int64_t duration) {
    // Announce it first, then look once more, so that a frame written in between is not missed.
    bool waiting = false;
    for (auto& s : active) {
      if (s->ring) s->ring->set_sleeping(true);
    }
    for (auto& s : active) waiting = waiting || (s->ring && s->ring->readable());
    if (!waiting) {
      duration = std::min(duration, 50 * kMs);
      const timespec wait{duration / kSecond, duration % kSecond};
      pollfd fd{socket.fd, POLLIN, 0};
      ppoll(&fd, 1, &wait, nullptr);
    }
    for (auto& s : active) {
      if (s->ring) s->ring->set_sleeping(false);
    }
  }

  void adopt_sessions() {
    std::lock_guard<std::mutex> lock(mutex);
    active.clear();
    udp_data = false;
    for (const auto& s : sessions) {
      if (s->closed || s->superseded) continue;
      active.push_back(s);
      if (!s->ring) udp_data = true;
    }
  }

  // Checks one record in frame[0, len). The command is copied out only if every check passes.
  bool accept(size_t len, SessionPtr from_ring, bool polling, uint8_t* out, size_t capacity, Received& info) {
    if (len < sizeof(Header) + kTag) return count(&Stats::forged);
    Header header;
    std::memcpy(&header, frame.data(), sizeof header);
    if (header.type != kData || header.version != kVersion) return count(&Stats::forged);
    SessionPtr s;
    for (const auto& candidate : active) {
      if (candidate->id == header.session) s = candidate;
    }
    if (!s || (from_ring && s != from_ring) || s->closed || s->superseded) return count(&Stats::unknown_session);
    const int64_t now = now_ns();
    if (now - s->created > config.rekey_limit()) return count(&Stats::unknown_session);
    if (header.counter <= s->last_counter) return count(&Stats::replayed);
    plain.resize(len - sizeof(Header) - kTag);
    if (!s->data.open(header.counter, frame.data(), sizeof header, frame.data() + sizeof header, len - sizeof header,
                      plain.data())) {
      return count(&Stats::forged);
    }
    s->last_counter = header.counter;  // used up, even if the checks below fail

    // The peer chose the stamp and the clock reading; wrap around instead of overflowing.
    auto age = static_cast<int64_t>(static_cast<uint64_t>(now) - static_cast<uint64_t>(header.stamp) -
                                    static_cast<uint64_t>(s->clock_offset));
    const int64_t ttl = static_cast<int64_t>(std::min(header.ttl_ms, config.ttl_ms)) * kMs;
    if (age > ttl || age < -kClockTolerance) return count(&Stats::expired);
    // The sender's own signature. Whoever holds only the session keys, such as this host, cannot make it.
    const auto& parameters = one_time_parameters(s->ring != nullptr);
    if (plain.size() < parameters.signature_size()) return count(&Stats::unsigned_commands);
    const size_t body = plain.size() - parameters.signature_size();
    if (body > capacity) return count(&Stats::forged);
    std::pair<uint64_t, OneTimePublic> expected;
    {
      std::lock_guard<std::mutex> lock(s->keys_mutex);
      expected = s->keys[header.counter % s->keys.size()];
    }
    if (expected.first != header.counter ||
        one_time_recover(parameters, s->one_time_id, static_cast<uint32_t>(header.counter),
                         {&header, sizeof header, plain.data(), body}, plain.data() + body) != expected.second) {
      return count(&Stats::unsigned_commands);
    }

    // The checks took time, and this thread may have been held up.
    age += now_ns() - now;
    if (age > ttl) return count(&Stats::expired);
    // Either the worker sees this command before it drops the session, or we see that the session is closed.
    ++s->delivered;
    if (s->closed) {
      --s->delivered;
      return count(&Stats::unknown_session);
    }

    if (body) std::memcpy(out, plain.data(), body);
    s->predictor.arrived(now, polling, config.spin_budget);
    info.source = s->peer;
    info.counter = header.counter;
    info.age_ns = std::max<int64_t>(0, age);
    info.len = body;
    count(&Stats::accepted);
    last_record.header = header;
    last_record.payload.swap(plain);
    last_record.len = body;
    last_record.time = now;
    last_session = s;
    if (!s->started) supersede_earlier(s);
    return true;
  }

  void supersede_earlier(const SessionPtr& current) {
    // From now on nothing sealed under an earlier session of this publisher is accepted. Other nodes of the same host
    // keep theirs: they may be the ones that stop the robot.
    current->started = true;
    for (auto& s : active) {
      if (s->created < current->created && s->peer == current->peer && s->publisher == current->publisher) {
        s->superseded = now_ns();
      }
    }
    adopt_sessions();
  }

  bool count(uint64_t Stats::*field) {
    std::lock_guard<std::mutex> lock(stats_mutex);
    ++(counters.*field);
    return false;
  }

  void forward(size_t len, const sockaddr_in& from) {
    if (frame[0] != kInit && frame[0] != kAuth && frame[0] != kAudit && frame[0] != kKeys && frame[0] != kAlive) return;
    std::lock_guard<std::mutex> lock(mutex);
    // Unauthenticated requests must not push out messages of live sessions.
    if (packets.size() >= (frame[0] == kInit ? 64 : 256)) return;
    packets.push_back({Bytes(frame.begin(), frame.begin() + static_cast<ptrdiff_t>(len)), from});
    changed.notify_one();
  }

  // ---- worker thread ----

  void run() {
    int64_t next_keepalive = 0, next_trust_check = 0;
    for (;;) {
      std::deque<Packet> work;
      std::vector<std::pair<SessionPtr, Record>> hashed;
      {
        std::unique_lock<std::mutex> lock(mutex);
        changed.wait_for(lock, std::chrono::milliseconds(50), [this] { return stop || !packets.empty(); });
        if (stop) return;
        work.swap(packets);
        hashed.swap(records);
      }
      for (auto& item : hashed) {
        item.second.time = now_ns();
        ++item.first->filed;
        item.first->unaudited.push_back(std::move(item.second));
      }
      for (const auto& packet : work) {
        try {
          if (packet.frame[0] == kInit) on_init(packet);
          else if (packet.frame[0] == kAuth) on_auth(packet);
          else on_audit(packet);
        } catch (const std::exception& exc) {
          count(&Stats::handshakes_refused);
          report(std::string("refused: ") + exc.what());
        }
      }
      const int64_t now = now_ns();
      if (now >= next_keepalive) {
        next_keepalive = now + kKeepalive;
        for (auto& item : addresses) control(*item.first, item.second, 0);
      }
      if (now >= next_trust_check) {
        next_trust_check = now + kSecond;
        check_trust();
        if (evidence_failed && flush_evidence()) log(false, "the audit log can be written again; commands are accepted");
      }
      expire(now);
    }
  }

  void report(const std::string& text) {
    const int64_t now = now_ns();
    if (now - last_report < kSecond) return;
    last_report = now;
    log(true, text);
  }

  void check_trust() {
    if (!trust.reload_if_changed()) return;
    if (!trust.error().empty()) log(true, trust.error());
    for (auto& item : addresses) {
      if (trust.find_commander(item.first->peer) != item.first->peer_key) {
        close(item.first, "key is no longer trusted");
      }
    }
    pending.clear();
  }

  void close(const SessionPtr& s, const std::string& why) {
    if (s->closed.exchange(true)) return;
    dirty = true;
    log(true, "session of " + s->peer.first + " closed: " + why);
  }

  void on_init(const Packet& packet) {
    const int64_t now = now_ns();
    Reader r(packet.frame.data(), packet.frame.size());
    r.raw(4);
    const auto their_id = r.raw(8);
    const auto* cookie = r.raw(kCookieBytes);
    r.raw(32);
    if (std::memcmp(r.raw(32), context.data(), 32) != 0) throw Error("different topic, type, scope or algorithms");
    const auto* peer_x = r.raw(32);
    const auto* kem_public = r.raw(kKemPublic);
    const PeerId peer{r.text(), r.text()};
    if (r.text() != config.identity.first) throw Error("handshake is meant for another receiver");
    r.end();
    const auto peer_key = trust.find_commander(peer);
    if (peer_key.empty()) {
      throw Error(std::string(trust.find(peer).empty() ? "key not trusted" : "not trusted to send commands") + ": (" +
                  printable(peer.first) + ", " + printable(peer.second) + ")");
    }
    if (evidence_failed) throw Error("no command is accepted until the audit log can be written again");
    // The sender is not authenticated yet: bound the work and memory it can cause.
    // It must first show that it receives what is sent to its address, so that forged addresses cost nothing.
    if (now - cookie_secret_time > 120 * kSecond) {
      previous_cookie_secret = cookie_secret;
      random_bytes(cookie_secret.data(), cookie_secret.size());
      cookie_secret_time = now;
    }
    const auto expected = cookie_for(cookie_secret, packet.from);
    if (CRYPTO_memcmp(cookie, expected.data(), kCookieBytes) != 0 &&
        CRYPTO_memcmp(cookie, cookie_for(previous_cookie_secret, packet.from).data(), kCookieBytes) != 0) {
      Writer w;
      w.number<uint8_t>(kCookie).number(kVersion).number<uint16_t>(0).raw(their_id, 8).raw(expected.data(), kCookieBytes);
      sendto(socket.fd, w.out.data(), w.out.size(), 0, reinterpret_cast<const sockaddr*>(&packet.from), sizeof packet.from);
      return;
    }
    if (buckets.size() > 1024) buckets.clear();
    if (!buckets[packet.from.sin_addr.s_addr].take(now, 10, 10) || !total.take(now, 100, 100) || pending.size() >= 100) {
      throw Error("too many handshakes");
    }

    auto exchange = encapsulate(peer_x, kem_public);
    uint64_t session_id;
    uint8_t nonce[32];
    random_bytes(reinterpret_cast<uint8_t*>(&session_id), sizeof session_id);
    random_bytes(nonce, sizeof nonce);
    Writer w;
    w.number<uint8_t>(kResponse).number(kVersion).number<uint16_t>(0).raw(their_id, 8).number(session_id);
    w.raw(nonce, sizeof nonce).raw(exchange.x_public.data(), 32).raw(exchange.ciphertext.data(), kKemCiphertext);
    const size_t clear = w.out.size();
    const SessionKeys first(exchange.secret,
                            sha256({{packet.frame.data(), packet.frame.size()}, {w.out.data(), clear}}));
    Pending p;
    const bool local = (ntohl(packet.from.sin_addr.s_addr) >> 24) == 127;
    if (local && config.shared_memory) p.ring = Ring::create();
    const std::string ring_name = p.ring ? p.ring->name() : "";
    Writer body;
    body.text(config.identity.first).text(config.identity.second).text(ring_name);
    Writer to_sign;
    to_sign.raw(first.transcript.data(), 32).raw(body.out.data(), body.out.size());
    const auto signature = sign(config.private_key, "ros2-pqc-fast responder", to_sign.out);
    body.raw(signature.data(), signature.size());
    Bytes reply(clear + body.out.size() + kTag);
    std::memcpy(reply.data(), w.out.data(), clear);
    Aead(first.response, true).seal(0, reply.data(), clear, body.out.data(), body.out.size(), reply.data() + clear);

    p.keys = std::make_unique<SessionKeys>(
        exchange.secret, sha256({{first.transcript.data(), 32}, {reply.data(), reply.size()}}));
    wipe(exchange.secret.data(), exchange.secret.size());
    p.peer = peer;
    p.from = packet.from;
    p.peer_key = peer_key;
    p.replied = now_ns();  // before sending, so the sender's clock reading is certainly later
    pending[session_id] = std::move(p);
    sendto(socket.fd, reply.data(), reply.size(), 0, reinterpret_cast<const sockaddr*>(&packet.from), sizeof packet.from);
  }

  static Hash cookie_for(const Hash& secret, const sockaddr_in& from) {
    return sha256({{secret.data(), secret.size()}, {&from.sin_addr, sizeof from.sin_addr}, {&from.sin_port, sizeof from.sin_port}});
  }

  void on_auth(const Packet& packet) {
    Header header;
    std::memcpy(&header, packet.frame.data(), sizeof header);
    const auto found = pending.find(header.session);
    if (found == pending.end()) return;  // a repeat of one already handled, or expired
    auto& p = found->second;
    // Replies must keep going to the address that asked, not to whoever repeats this message first.
    if (packet.from.sin_addr.s_addr != p.from.sin_addr.s_addr || packet.from.sin_port != p.from.sin_port) return;
    Bytes body;
    if (header.counter != 0 || !open_message(p.keys->auth, header, packet.frame, body)) {
      throw Error("handshake authentication failed");
    }
    Reader r(body.data(), body.size());
    const auto clock = r.number<int64_t>();
    const auto use_ring = r.number<uint8_t>();
    Publisher publisher;
    std::memcpy(publisher.data(), r.raw(publisher.size()), publisher.size());
    const auto* signature = r.raw(kSignature);
    r.end();
    Writer signed_part;
    signed_part.raw(p.keys->transcript.data(), 32).number(clock).number(use_ring).raw(publisher.data(), publisher.size());
    if (!verify(p.peer_key, "ros2-pqc-fast initiator", signed_part.out, signature, kSignature)) {
      throw Error("signature of " + p.peer.first + " is wrong");
    }
    if (others(p.peer, publisher) >= kMaxPublishers) {
      const auto name = p.peer.first;
      pending.erase(found);
      throw Error("more than " + std::to_string(kMaxPublishers) + " publishers of " + name + " on one topic");
    }
    auto s = std::make_shared<Session>(*p.keys, uint64_t{header.session});
    s->peer = p.peer;
    s->publisher = publisher;
    s->peer_key = p.peer_key;
    // `clock` was read after we replied, so ages computed with this offset are never too small.
    s->clock_offset = static_cast<int64_t>(static_cast<uint64_t>(p.replied) - static_cast<uint64_t>(clock));
    if (use_ring && p.ring) {
      p.ring->detach_name();
      s->ring = std::move(p.ring);
    }
    pending.erase(found);
    drop_unused(*s);
    addresses.emplace_back(s, packet.from);
    {
      std::lock_guard<std::mutex> lock(mutex);
      sessions.push_back(s);
    }
    dirty = true;
    wake_reader();
    count(&Stats::handshakes);
    log(false, "session with " + s->peer.first + " established, " + (s->ring ? "shared memory" : "UDP"));
    control(*s, packet.from, 0);
  }

  // A sender that never sees our acceptance keeps opening sessions. Keep the latest unused one.
  void drop_unused(const Session& latest) {
    bool newest = true;
    for (auto it = addresses.rbegin(); it != addresses.rend(); ++it) {
      auto& s = *it->first;
      if (s.peer != latest.peer || s.publisher != latest.publisher || s.started || s.closed) continue;
      if (!newest) s.closed = true;
      newest = false;
    }
  }

  // How many other publishers of this identity have a session.
  size_t others(const PeerId& peer, const Publisher& publisher) const {
    std::set<Publisher> found;
    for (const auto& item : addresses) {
      const auto& s = *item.first;
      if (s.peer == peer && s.publisher != publisher && !s.closed && !s.superseded && !s.leaving) found.insert(s.publisher);
    }
    return found.size();
  }

  void wake_reader() {
    sockaddr_in self{};
    socklen_t len = sizeof self;
    getsockname(socket.fd, reinterpret_cast<sockaddr*>(&self), &len);
    if (self.sin_addr.s_addr == htonl(INADDR_ANY)) self.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    const uint8_t wake = kWake;
    sendto(socket.fd, &wake, 1, 0, reinterpret_cast<sockaddr*>(&self), sizeof self);
  }

  // Sent all the time while the session is good, and once when it is not any more.
  void control(Session& s, const sockaddr_in& to, uint64_t acknowledged, bool closing = false) {
    if (s.closed != closing) return;
    Header header{kControl, kVersion, 0, s.id, ++s.control_counter, 0, 0};
    uint8_t body[9];
    std::memcpy(body, &acknowledged, 8);
    body[8] = closing;
    uint8_t out[sizeof header + sizeof body + kTag];
    std::memcpy(out, &header, sizeof header);
    s.control.seal(header.counter, out, sizeof header, body, sizeof body, out + sizeof header);
    sendto(socket.fd, out, sizeof out, 0, reinterpret_cast<const sockaddr*>(&to), sizeof to);
  }

  void on_audit(const Packet& packet) {
    Header header;
    std::memcpy(&header, packet.frame.data(), sizeof header);
    for (auto& item : addresses) {
      auto& s = *item.first;
      if (s.id != header.session || packet.frame.size() < sizeof header + kTag) continue;
      Bytes body(packet.frame.size() - sizeof header - kTag);
      if (!s.audit.open(header.counter, packet.frame.data(), sizeof header, packet.frame.data() + sizeof header,
                        packet.frame.size() - sizeof header, body.data())) {
        throw Error("forged audit message");
      }
      Reader r(body.data(), body.size());
      const auto id = r.number<uint64_t>();
      if (header.type == kAlive) {
        if (header.counter <= s.alive_counter) return;
        s.alive_counter = header.counter;
        s.heard = now_ns();
        if (id == kLeaving && !s.leaving) s.leaving = s.heard;
        return;
      }
      if (!s.audits_seen.count(header.counter)) s.heard = now_ns();
      if (!s.audits_seen.count(header.counter) && header.type == kKeys) {
        if (!on_keys(s, r)) return close(item.first, "signature of the one-time keys is wrong");
        s.audits_seen.insert(header.counter);
      } else if (!s.audits_seen.count(header.counter)) {
        const auto first = r.number<uint64_t>();
        const auto n = r.number<uint32_t>();
        if (n == 0 || n > kMaxBatch) throw Error("bad audit batch");
        std::vector<Hash> leaves(n);
        std::memcpy(leaves.data(), r.raw(n * sizeof(Hash)), n * sizeof(Hash));
        const auto* signature = r.raw(kSignature);
        r.end();
        if (!verify(s.peer_key, "ros2-pqc-fast audit",
                    audit_message(context, s.transcript, first, leaves.data(), n), signature, kSignature)) {
          close(item.first, "audit signature is wrong");
          return;
        }
        s.audits_seen.insert(header.counter);
        s.batches.push_back({first, std::move(leaves), Bytes(signature, signature + kSignature)});
        if (s.batches.size() > 256) s.batches.pop_front();
      }
      control(s, item.second, id);
      return;
    }
  }

  bool on_keys(Session& s, Reader& r) {
    KeyBatch batch;
    batch.first = r.number<uint64_t>();
    batch.keys.resize(kKeyBatch);
    std::memcpy(batch.keys.data(), r.raw(kKeyBatch * sizeof(OneTimePublic)), kKeyBatch * sizeof(OneTimePublic));
    const auto* signature = r.raw(kSignature);
    r.end();
    if (batch.first == 0 || batch.first > UINT32_MAX - kKeyBatch ||
        !verify(s.peer_key, "ros2-pqc-fast one-time keys",
                keys_message(context, s.transcript, one_time_parameters(s.ring != nullptr).w, batch.first,
                             batch.keys.data(), batch.keys.size()),
                signature, kSignature)) {
      return false;
    }
    batch.signature.assign(signature, signature + kSignature);
    // Fixed, separate ranges: exactly one batch can vouch for a command.
    if (batch.first % kKeyBatch != 1 || std::any_of(s.key_batches.begin(), s.key_batches.end(),
                                                    [&](const KeyBatch& k) { return k.first == batch.first; })) {
      throw Error("bad range of one-time keys");
    }
    // Forgetting an old batch could leave a command without proof, so refuse new ones instead.
    if (s.key_batches.size() >= 1024) throw Error("too many one-time keys");
    {
      std::lock_guard<std::mutex> lock(s.keys_mutex);
      for (size_t i = 0; i < batch.keys.size(); ++i) {
        auto& slot = s.keys[(batch.first + i) % s.keys.size()];
        // The first announcement counts; a sender cannot swap a key after using it.
        if (slot.first < batch.first + i) slot = {batch.first + i, batch.keys[i]};
      }
    }
    s.key_batches.insert(std::upper_bound(s.key_batches.begin(), s.key_batches.end(), batch.first,
                                          [](uint64_t first, const KeyBatch& k) { return first < k.first; }),
                         std::move(batch));
    return true;
  }

  // Match the commands that were accepted with the hashes the sender signed.
  void settle(const SessionPtr& s) {
    for (const auto& batch : s->batches) {
      std::string entries;
      uint64_t matched = 0;
      for (; !s->unaudited.empty(); s->settle_front(), ++matched) {
        const auto& record = s->unaudited.front();
        const uint64_t counter = record.header.counter;
        if (counter < batch.first || counter - batch.first >= batch.leaves.size()) break;
        if (batch.leaves[counter - batch.first] != record.leaf) {
          close(s, "sender did not sign command " + std::to_string(counter));
          break;
        }
        if (evidence) {
          entries += (entries.empty() ? "" : ",") + describe(record);
        }
      }
      if (!matched) continue;
      {
        std::lock_guard<std::mutex> lock(stats_mutex);
        counters.audited += matched;
      }
      if (evidence && !write_evidence(*s, &batch, nullptr, entries)) return close(s, "cannot write the audit log");
      if (s->closed) return;
    }
  }

  static std::string describe(const Record& record, bool with_signature = false) {
    std::string out = "{\"header\":\"" + hex(reinterpret_cast<const uint8_t*>(&record.header), sizeof(Header)) +
                      "\",\"payload\":\"" + hex(record.payload.data(), record.len) + "\"";
    if (with_signature) {
      out += ",\"one_time_signature\":\"" + hex(record.payload.data() + record.len, record.payload.size() - record.len) + "\"";
    }
    return out + "}";
  }

  // For commands that no batch signature covers: their one-time signatures and the signed one-time keys.
  void write_one_time(Session& s) {
    while (!s.unaudited.empty()) {
      const uint64_t counter = s.unaudited.front().header.counter;
      const auto found = std::find_if(s.key_batches.begin(), s.key_batches.end(), [&](const KeyBatch& k) {
        return counter >= k.first && counter < k.first + k.keys.size();
      });
      // accept() only takes commands whose keys are stored here, so this must not happen.
      const bool missing = found == s.key_batches.end();
      if (missing) log(true, "one-time keys of an accepted command are missing");
      const KeyBatch keys = missing ? KeyBatch{} : *found;  // settling may drop it
      std::string entries;
      uint64_t n = 0;
      for (; !s.unaudited.empty(); s.settle_front(), ++n) {
        const auto& record = s.unaudited.front();
        if (n && (missing || record.header.counter >= keys.first + keys.keys.size())) break;
        if (evidence) entries += (n ? "," : "") + describe(record, true);
      }
      {
        std::lock_guard<std::mutex> lock(stats_mutex);
        counters.one_time_only += n;
      }
      if (evidence) write_evidence(s, nullptr, missing ? nullptr : &keys, entries);
    }
  }

  static std::string text_hex(const std::string& value) {
    return hex(reinterpret_cast<const uint8_t*>(value.data()), value.size());
  }
  // What `context` is the hash of, so that a third party can tell which topic a command was for.
  static std::string name_fields(const Config& c, const std::string& topic, const std::string& type) {
    return "\"receiver_id_hex\":\"" + text_hex(c.identity.first) + "\",\"scope_hex\":\"" + text_hex(c.scope) +
           "\",\"topic_hex\":\"" + text_hex(topic) + "\",\"type_hex\":\"" + text_hex(type) + "\"";
  }

  // One JSON object per line. Each line contains the hash of the line before, so that removing or
  // changing lines in the middle shows.
  bool write_evidence(const Session& s, const Batch* batch, const KeyBatch* keys, const std::string& entries) {
    timespec wall;
    clock_gettime(CLOCK_REALTIME, &wall);
    std::string line = "\"time\":" + std::to_string(wall.tv_sec) + "," + names + ",\"source_id_hex\":\"" +
                       text_hex(s.peer.first) + "\",\"key_id_hex\":\"" + text_hex(s.peer.second) + "\",\"context\":\"" +
                       hex(context.data(), 32) + "\",\"transcript\":\"" + hex(s.transcript.data(), 32) + "\"";
    if (batch) {
      line += ",\"first\":" + std::to_string(batch->first) + ",\"leaves\":\"" +
              hex(batch->leaves[0].data(), batch->leaves.size() * sizeof(Hash)) + "\",\"signature\":\"" +
              hex(batch->signature.data(), batch->signature.size()) + "\"";
    } else if (keys) {
      line += ",\"w\":" + std::to_string(one_time_parameters(s.ring != nullptr).w) + ",\"first\":" +
              std::to_string(keys->first) + ",\"one_time_keys\":\"" +
              hex(keys->keys[0].data(), keys->keys.size() * sizeof(OneTimePublic)) + "\",\"signature\":\"" +
              hex(keys->signature.data(), keys->signature.size()) + "\"";
    }
    unwritten.push_back(line + ",\"records\":[" + entries + "]}");
    return flush_evidence();
  }

  // What cannot be written is kept and tried again. Until then every session is closed, so it does not grow.
  bool flush_evidence() {
    for (; !unwritten.empty(); unwritten.pop_front()) {
      evidence_failed = !evidence->write("{\"previous\":\"" + hex(evidence->previous().data(), 32) + "\"," + unwritten.front());
      if (evidence_failed) return false;
    }
    return true;
  }

  void expire(int64_t now) {
    for (auto it = pending.begin(); it != pending.end();) {
      it = now - it->second.replied > kPendingLifetime ? pending.erase(it) : std::next(it);
    }
    for (size_t i = 0; i < addresses.size();) {
      const auto s = addresses[i].first;
      settle(s);
      const bool late = !s->unaudited.empty() && now - s->unaudited.front().time > kAuditTimeout;
      if (late) write_one_time(*s);
      if (evidence_failed) close(s, "cannot write the audit log");
      const bool finished = s->closed || (s->superseded && now - s->superseded > kAuditTimeout) ||
                            now - s->heard > kSenderTimeout ||
                            (s->leaving && now - s->leaving > kSecond + config.ttl_ms * kMs) ||  // its last commands count
                            now - s->created > config.rekey_limit() + kAuditTimeout;
      if (!finished) {
        ++i;
        continue;
      }
      s->closed = true;
      if (!s->farewell) {
        s->farewell = true;
        control(*s, addresses[i].second, 0, true);
      }
      if (s->delivered != s->filed) {  // handed over by the next receive() or by the destructor
        ++i;
        continue;
      }
      write_one_time(*s);
      addresses.erase(addresses.begin() + static_cast<ptrdiff_t>(i));
      std::lock_guard<std::mutex> lock(mutex);
      sessions.erase(std::find(sessions.begin(), sessions.end(), s));
      dirty = true;
    }
  }

  const Config config;
  const Log log;
  TrustStore trust;
  const Hash context;
  const std::string names;
  const unsigned opened_in = fork_generation();
  Socket socket;
  std::unique_ptr<EvidenceFile> evidence;

  std::mutex mutex;  // sessions, packets, records, stop
  std::condition_variable changed;
  std::vector<SessionPtr> sessions;
  std::deque<Packet> packets;
  std::vector<std::pair<SessionPtr, Record>> records;
  bool stop = false;
  std::atomic<bool> dirty{false};
  mutable std::mutex stats_mutex;
  Stats counters;

  // Reader thread only.
  std::mutex reader_mutex;
  std::vector<SessionPtr> active;
  size_t turn = 0;  // where to look first in `active`
  bool udp_data = false;
  Rehearsal rehearsal{Rehearsal::kReceiving};
  int64_t last_rehearsal = 0;
  Bytes frame = Bytes(65536);
  Bytes plain;
  Record last_record{};
  SessionPtr last_session;

  // Worker thread only.
  std::map<uint64_t, Pending> pending;
  std::vector<std::pair<SessionPtr, sockaddr_in>> addresses;
  std::map<uint64_t, Bucket> buckets;
  Bucket total;
  Hash cookie_secret{}, previous_cookie_secret{};
  int64_t cookie_secret_time = -1000 * kSecond;
  bool evidence_failed = false;
  std::deque<std::string> unwritten;  // evidence that is not in the file yet
  int64_t last_report = 0;
  std::thread worker;
};

Receiver::Receiver(Config config, const std::string& topic, const std::string& type, Log log)
    : impl_(std::make_unique<Impl>(std::move(config), topic, type, std::move(log))) {}
Receiver::~Receiver() {
  if (fork_generation() != impl_->opened_in) (void)impl_.release();  // see ~Sender
}
bool Receiver::receive(uint8_t* out, size_t capacity, Received& info, int timeout_ms,
                       const std::function<void()>& rehearse) {
  return impl_->receive(out, capacity, info, timeout_ms, rehearse);
}
Stats Receiver::stats() const {
  std::lock_guard<std::mutex> lock(impl_->stats_mutex);
  return impl_->counters;
}

}  // namespace pqcf
