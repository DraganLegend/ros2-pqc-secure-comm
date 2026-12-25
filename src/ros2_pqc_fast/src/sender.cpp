#include <poll.h>
#include <sys/prctl.h>

#include <atomic>
#include <condition_variable>
#include <deque>
#include <mutex>
#include <thread>

#include "ros2_pqc_fast/channel.hpp"
#include "ros2_pqc_fast/ring.hpp"
#include "predictor.hpp"
#include "wire.hpp"

namespace pqcf {
namespace {

constexpr size_t kMaxLeaves = 64 * kMaxBatch;

struct Session {
  Session(const SessionKeys& secrets, uint64_t session_id)
      : id(session_id), data(secrets.data, true), control(secrets.control, false), audit(secrets.audit, true),
        transcript(secrets.transcript), created(now_ns()), last_control(created) {}
  const uint64_t id;
  Aead data;
  Aead control;
  Aead audit;
  const Hash transcript;
  const int64_t created;
  std::atomic<int64_t> last_control;
  uint64_t control_counter = 0;
  uint64_t audit_counter = 0;
  std::unique_ptr<Ring> ring;
  // Guarded by Impl::mutex.
  uint64_t counter = 0;
  uint64_t first_leaf = 1;
  std::vector<Hash> leaves;
  uint64_t keys_ready = 0;  // the receiver holds the one-time keys of all commands up to this one
  // Set once the receiver has accepted the session.
  std::unique_ptr<OneTimeKeys> keys;
  bool accepted = false;  // worker thread only, like the next one
  uint64_t keys_made = 0;
};

struct Batch {
  uint64_t id;
  uint64_t first_key;  // 0 for a batch of command hashes
  Bytes frame;
  std::shared_ptr<Session> session;  // its keys are still needed to read the acknowledgement
  int64_t created;
  int64_t sent;
};

}  // namespace

struct Sender::Impl {
  Impl(Config c, const std::string& topic, const std::string& type, Log l)
      : config(std::move(c)), log(std::move(l)), trust(config.trust_store),
        context(context_hash(config.scope, topic, type)) {
    if (config.receiver_id.empty() || config.address.empty()) throw Error("a sender needs receiver_id and address");
    if (!trust.error().empty()) throw Error(trust.error());
    peer = parse_address(config.address);
    // Routing alone would send to the ordinary network while a VPN is down.
    if (!config.interface.empty() && setsockopt(socket.fd, SOL_SOCKET, SO_BINDTODEVICE, config.interface.c_str(),
                                                static_cast<socklen_t>(config.interface.size() + 1)) != 0) {
      throw Error("cannot use only the network device " + config.interface + "; start the VPN before this node");
    }
    if (connect(socket.fd, reinterpret_cast<sockaddr*>(&peer), sizeof peer) != 0) throw Error("cannot use address");
    worker = std::thread([this] { run(); });
    if (config.wait != Wait::kBlock) helper = std::thread([this] { help(); });
  }
  ~Impl() {
    stop = true;
    worker.join();
    if (helper.joinable()) helper.join();
    alive_step(now_ns(), kLeaving);
  }

  std::shared_ptr<Session> live() const {
    auto s = session;
    const int64_t now = now_ns();
    const bool ok = s && now - s->created < config.rekey_limit() &&
                    now - s->last_control.load(std::memory_order_relaxed) < kPeerTimeout &&
                    !(s->ring && large_payloads.load(std::memory_order_relaxed));
    return ok ? s : nullptr;
  }

  bool send(const uint8_t* data, size_t len) {
    if (fork_generation() != opened_in) throw Error("channel was opened before fork(); open it in the child");
    if (len > kMaxPayload) throw Error("payload is too large");
    const int64_t stamp = now_ns();
    if (stamp >= live_until.load(std::memory_order_relaxed)) return false;
    std::lock_guard<std::mutex> one_caller(caller_mutex);
    if (len <= sizeof mailbox.data && mailbox.watched.load(std::memory_order_relaxed) &&
        budget.load(std::memory_order_acquire) > 0 && !mailbox.full.load(std::memory_order_acquire)) {
      // The helper is polling with warm caches; handing over is quicker than sealing here.
      std::memcpy(mailbox.data, data, len);
      mailbox.len = len;
      mailbox.stamp = stamp;
      mailbox.full.store(true, std::memory_order_release);
      std::atomic_thread_fence(std::memory_order_seq_cst);  // pairs with the one in help()
      if (mailbox.watched.load(std::memory_order_relaxed)) return true;
      std::lock_guard<std::mutex> lock(mutex);
      return empty_mailbox(false);
    }
    std::lock_guard<std::mutex> lock(mutex);
    empty_mailbox(false);  // keep the order
    return transmit(data, len, stamp, false);
  }

  // The functions below need `mutex`.
  bool empty_mailbox(bool while_polling) {
    if (!mailbox.full.load(std::memory_order_acquire)) return true;
    const bool sent = transmit(mailbox.data, mailbox.len, mailbox.stamp, while_polling);
    mailbox.full.store(false, std::memory_order_release);
    return sent;
  }

  bool transmit(const uint8_t* data, size_t len, int64_t stamp, bool while_polling) {
    const auto s = live();
    // One path per session keeps the order.
    const size_t signature_size = s ? one_time_parameters(s->ring != nullptr).signature_size() : 0;
    if (s && s->ring && sizeof(Header) + len + signature_size + kTag > Ring::kMaxFrame) {
      large_payloads = true;  // datagrams take them; the worker replaces the session
      live_until = 0;
      return false;
    }
    // Refuse rather than outrun the signatures over what was sent.
    if (!s || s->leaves.size() >= kMaxLeaves || s->counter >= s->keys_ready) return false;
    Header header{kData, kVersion, 0, s->id, ++s->counter, stamp, config.ttl_ms};
    const auto q = static_cast<uint32_t>(header.counter);
    signed_command.resize(len + signature_size);
    std::copy(data, data + len, signed_command.begin());
    s->keys->sign(q, {&header, sizeof header, data, len}, table_owner == s ? &table : nullptr,
                  signed_command.data() + len);
    buffer.resize(signed_command.size() + kTag);
    s->data.seal(header.counter, reinterpret_cast<uint8_t*>(&header), sizeof header, signed_command.data(),
                 signed_command.size(), buffer.data());
    if (s->ring) {
      if (s->ring->write(reinterpret_cast<uint8_t*>(&header), sizeof header, buffer.data(), buffer.size())) {
        const uint8_t wake = kWake;
        (void)!::send(socket.fd, &wake, 1, 0);
      }
    } else {
      iovec parts[2] = {{&header, sizeof header}, {buffer.data(), buffer.size()}};
      msghdr message{};
      message.msg_iov = parts;
      message.msg_iovlen = 2;
      (void)!sendmsg(socket.fd, &message, 0);
    }
    s->leaves.push_back(sha256({{&header, sizeof header}, {data, len}}));
    predictor.arrived(stamp, while_polling, config.spin_budget);
    refresh_budget();
    return true;
  }

  // How many commands transmit() will take. Only then may send() leave one in the mailbox and report success.
  void refresh_budget() {
    const auto& s = session;
    budget = !s || s->leaves.size() >= kMaxLeaves || s->counter >= s->keys_ready
                 ? 0
                 : std::min<uint64_t>(s->keys_ready - s->counter, kMaxLeaves - s->leaves.size());
  }

  // Helper thread: polls the mailbox while the next command of a periodic stream is due.
  void help() {
    prctl(PR_SET_TIMERSLACK, 1, 0, 0, 0);
    Rehearsal rehearsal(Rehearsal::kSending);
    OneTimeKeys::Table spare;
    while (!stop) {
      prepare_table(spare);
      int64_t now = now_ns(), begin = 0, end = 0;
      bool expected = true;
      if (config.wait == Wait::kPredict) {
        std::lock_guard<std::mutex> lock(mutex);
        expected = predictor.window(now, begin, end);
      } else {
        begin = now;
        end = now + 10 * kMs;
      }
      if (!expected || begin > now) {
        const int64_t duration = expected ? std::min(begin - now, 50 * kMs) : 5 * kMs;
        const timespec wait{duration / kSecond, duration % kSecond};
        nanosleep(&wait, nullptr);
        if (!expected || begin > now_ns()) continue;
      }
      mailbox.watched.store(true, std::memory_order_seq_cst);
      while (!stop && now_ns() < end && !mailbox.full.load(std::memory_order_acquire)) {
        rehearsal.run();
        if (now_ns() - now > 10'000) {
          now = now_ns();
          table.touch();  // only this thread replaces it
        }
        cpu_relax();
      }
      if (!mailbox.full.load(std::memory_order_acquire)) mailbox.watched.store(false, std::memory_order_seq_cst);
      std::atomic_thread_fence(std::memory_order_seq_cst);
      std::lock_guard<std::mutex> lock(mutex);
      empty_mailbox(true);
      mailbox.watched.store(false, std::memory_order_seq_cst);
      std::atomic_thread_fence(std::memory_order_seq_cst);
      empty_mailbox(false);
    }
    std::lock_guard<std::mutex> lock(mutex);
    empty_mailbox(false);
  }

  // Works out the next one-time signature as far as possible before the command is known.
  void prepare_table(OneTimeKeys::Table& spare) {
    std::shared_ptr<Session> s;
    uint32_t q;
    {
      std::lock_guard<std::mutex> lock(mutex);
      s = session;
      if (!s || (table_owner == s && table.q == s->counter + 1)) return;
      q = static_cast<uint32_t>(s->counter + 1);
    }
    s->keys->make(q, &spare);
    std::lock_guard<std::mutex> lock(mutex);
    std::swap(table, spare);
    table_owner = s;
  }

  // Everything below runs on the worker thread.
  void run() {
    Bytes frame(65536);
    int64_t next_trust_check = 0;
    while (!stop) {
      pollfd fd{socket.fd, POLLIN, 0};
      poll(&fd, 1, 20);
      for (;;) {
        const ssize_t len = recv(socket.fd, frame.data(), frame.size(), 0);
        if (len < 0) break;
        try {
          handle(Bytes(frame.begin(), frame.begin() + len));
        } catch (const std::exception& exc) {
          report(std::string("ignored handshake message: ") + exc.what());
        }
      }
      try {
        const int64_t now = now_ns();
        if (now >= next_trust_check) {
          next_trust_check = now + kSecond;
          check_trust();
        }
        handshake_step(now);
        if (pending && pending->accepted) announce_keys(pending);
        if (session) announce_keys(session);
        alive_step(now);
        audit_step(now);
      } catch (const std::exception& exc) {
        report(exc.what());
      }
    }
  }

  void report(const std::string& text) {
    const int64_t now = now_ns();
    if (text == last_report && now - last_report_time < 5 * kSecond) return;
    last_report = text;
    last_report_time = now;
    log(true, text);
  }

  void check_trust() {
    if (!trust.reload_if_changed()) return;
    if (!trust.error().empty()) report(trust.error());
    // A handshake in progress was checked against the previous contents.
    ephemeral.reset();
    pending.reset();
    if (session && trust.find(receiver) != receiver_key) {
      live_until = 0;
      std::lock_guard<std::mutex> lock(mutex);
      session.reset();
      refresh_budget();
      log(true, "receiver key is no longer trusted; session closed");
    }
  }

  void handshake_step(int64_t now) {
    if (ephemeral || pending) {
      if (now - started > kHandshakeTimeout) {
        report("no valid handshake reply from " + config.receiver_id + " at " + config.address);
        ephemeral.reset();
        pending.reset();
      } else if (pending && now - last_auth > 50 * kMs) {
        last_auth = now;
        (void)!::send(socket.fd, auth_frame.data(), auth_frame.size(), 0);
      }
      return;
    }
    if (large_payloads && session && session->ring) {
      flush_audit(session, true);
      std::lock_guard<std::mutex> lock(mutex);
      session.reset();
      refresh_budget();
    }
    const auto s = session;
    if (s && now - s->created < config.rekey_s * kSecond && now - s->last_control < kPeerTimeout) return;
    if (now - started < 100 * kMs) return;
    started = now;
    ephemeral = std::make_unique<EphemeralInitiator>();
    uint8_t nonce[32];
    random_bytes(nonce, sizeof nonce);
    random_bytes(reinterpret_cast<uint8_t*>(&local_id), sizeof local_id);
    Writer w;
    w.number<uint8_t>(kInit).number(kVersion).number<uint16_t>(0).number(local_id);
    w.raw(cookie.data(), cookie.size()).raw(nonce, sizeof nonce);
    w.raw(context.data(), 32).raw(ephemeral->x_public.data(), 32).raw(ephemeral->kem_public.data(), kKemPublic);
    w.text(config.identity.first).text(config.identity.second).text(config.receiver_id);
    init_frame = std::move(w.out);
    cookies_used = 0;
    send_init();
  }

  void send_init() {
    init_sent = now_ns();
    (void)!::send(socket.fd, init_frame.data(), init_frame.size(), 0);
  }

  // The receiver wants proof that we can read what is sent to our address before it does any work.
  void on_cookie(const Bytes& frame) {
    if (frame.size() != 12 + kCookieBytes || std::memcmp(frame.data() + 4, &local_id, 8) != 0 || ++cookies_used > 3) return;
    std::copy(frame.begin() + 12, frame.end(), cookie.begin());
    std::copy(cookie.begin(), cookie.end(), init_frame.begin() + kCookieOffset);
    send_init();
  }

  void handle(const Bytes& frame) {
    if (frame.size() >= 12 && frame[0] == kCookie && frame[1] == kVersion && ephemeral) return on_cookie(frame);
    if (frame.size() < sizeof(Header) || frame[1] != kVersion) return;
    if (frame[0] == kResponse && ephemeral) return on_response(frame);
    if (frame[0] == kControl) return on_control(frame);
  }

  // Response: type, version, 0, our id, their id, nonce, X25519 key, ML-KEM ciphertext, sealed{identity, ring, signature}
  void on_response(const Bytes& frame) {
    Reader r(frame.data(), frame.size());
    r.raw(4);
    if (r.number<uint64_t>() != local_id) return;
    const auto session_id = r.number<uint64_t>();
    r.raw(32);
    const auto* peer_x = r.raw(32);
    const auto* ciphertext = r.raw(kKemCiphertext);
    const size_t clear = 4 + 8 + 8 + 32 + 32 + kKemCiphertext;
    Bytes secret = ephemeral->finish(peer_x, ciphertext);
    const SessionKeys first(secret, sha256({{init_frame.data(), init_frame.size()}, {frame.data(), clear}}));
    if (frame.size() < clear + kTag) throw Error("truncated response");
    Bytes body(frame.size() - clear - kTag);
    if (!Aead(first.response, false).open(0, frame.data(), clear, frame.data() + clear, frame.size() - clear, body.data())) {
      wipe(secret.data(), secret.size());
      return;  // not from whoever holds the matching secret; keep waiting for the real reply
    }
    Reader b(body.data(), body.size());
    const PeerId id{b.text(), b.text()};
    const auto ring_name = b.text();
    const auto* signature = b.raw(kSignature);
    b.end();
    if (id.first != config.receiver_id) throw Error("reply came from " + printable(id.first));
    const auto key = trust.find(id);
    Writer signed_part;
    signed_part.raw(first.transcript.data(), 32).text(id.first).text(id.second).text(ring_name);
    if (key.empty() || !verify(key, "ros2-pqc-fast responder", signed_part.out, signature, kSignature)) {
      throw Error("receiver (" + printable(id.first) + ", " + printable(id.second) + ") is not trusted or its signature is wrong");
    }

    // This delay counts towards the age of every command of the session, so start over if it was long.
    if (now_ns() - init_sent > config.ttl_ms * kMs / 4) {
      ephemeral.reset();
      throw Error("handshake reply took too long for the configured ttl_ms");
    }

    // Session keys depend on the complete exchange so far.
    const SessionKeys keys(secret, sha256({{first.transcript.data(), 32}, {frame.data(), frame.size()}}));
    wipe(secret.data(), secret.size());
    ephemeral.reset();
    pending = std::make_shared<Session>(keys, session_id);
    pending->leaves.reserve(1024);
    pending_receiver = id;
    pending_key = key;
    if (!ring_name.empty() && config.shared_memory && !large_payloads) pending->ring = Ring::attach(ring_name);

    // The receiver learns that our clock read `clock` some time after it had sent its reply.
    const int64_t clock = now_ns();
    Writer to_sign;
    to_sign.raw(keys.transcript.data(), 32).number(clock).number<uint8_t>(pending->ring != nullptr);
    to_sign.raw(publisher.data(), publisher.size());
    Writer auth;
    auth.number(clock).number<uint8_t>(pending->ring != nullptr).raw(publisher.data(), publisher.size());
    const auto own = sign(config.private_key, "ros2-pqc-fast initiator", to_sign.out);
    auth.raw(own.data(), own.size());
    auth_frame = seal_message(keys.auth, Header{kAuth, kVersion, 0, session_id, 0, 0, 0}, auth.out);
    last_auth = clock;
    (void)!::send(socket.fd, auth_frame.data(), auth_frame.size(), 0);
  }

  void on_control(const Bytes& frame) {
    Header header;
    std::memcpy(&header, frame.data(), sizeof header);
    std::shared_ptr<Session> s;
    for (const auto& batch : outbox) {
      if (batch.session->id == header.session) s = batch.session;
    }
    for (const auto& candidate : {pending, session}) {
      if (candidate && candidate->id == header.session) s = candidate;
    }
    if (!s || header.session != s->id || header.counter <= s->control_counter || frame.size() < sizeof header + kTag) {
      return;
    }
    Bytes body(frame.size() - sizeof header - kTag);
    if (!s->control.open(header.counter, frame.data(), sizeof header, frame.data() + sizeof header,
                         frame.size() - sizeof header, body.data())) {
      return;
    }
    s->control_counter = header.counter;
    s->last_control = now_ns();
    Reader r(body.data(), body.size());
    const auto acknowledged = r.number<uint64_t>();
    if (r.number<uint8_t>()) return on_closed(s);
    outbox.erase(std::remove_if(outbox.begin(), outbox.end(), [&](const Batch& b) { return b.id == acknowledged; }),
                 outbox.end());
    if (s != pending && s != session) return;
    if (!s->accepted) {
      // First authenticated message from the receiver under the new keys: it accepted us.
      s->accepted = true;
      s->keys = std::make_unique<OneTimeKeys>(one_time_parameters(s->ring != nullptr), s->transcript);
      announce_keys(s);
    }
    uint64_t ready = s->keys_made;
    for (const auto& b : outbox) {
      if (b.first_key && b.session == s) ready = std::min(ready, b.first_key - 1);
    }
    {
      std::lock_guard<std::mutex> lock(mutex);
      s->keys_ready = ready;
      refresh_budget();
    }
    if (!ready) return;  // cannot sign commands yet
    live_until = std::min(s->created + config.rekey_limit(), s->last_control + kPeerTimeout);
    if (s == pending) {
      {
        std::lock_guard<std::mutex> lock(mutex);
        std::swap(session, pending);
        refresh_budget();
      }
      if (pending) flush_audit(pending, true);
      pending.reset();
      receiver = pending_receiver;
      receiver_key = pending_key;
      std::lock_guard<std::mutex> lock(ready_mutex);
      ready_changed.notify_all();
    }
  }

  // The receiver takes nothing more under this session. Without this message send() would report success until the
  // keepalives are missed.
  void on_closed(const std::shared_ptr<Session>& s) {
    if (s == pending) pending.reset();
    if (s != session) return;
    live_until = 0;
    {
      std::lock_guard<std::mutex> lock(mutex);
      session.reset();
      refresh_budget();
    }
    report(config.receiver_id + " closed the session; asking for a new one");
  }

  // The receiver forgets a publisher that it does not hear for some seconds.
  void alive_step(int64_t now, uint64_t leaving = 0) {
    if (now - last_alive < kSecond && !leaving) return;
    last_alive = now;
    for (const auto& s : {pending, session}) {
      if (!s || !s->accepted) continue;
      const Header header{kAlive, kVersion, 0, s->id, ++s->audit_counter, 0, 0};
      uint8_t frame[sizeof header + sizeof leaving + kTag];
      std::memcpy(frame, &header, sizeof header);
      s->audit.seal(header.counter, frame, sizeof header, reinterpret_cast<const uint8_t*>(&leaving), sizeof leaving,
                    frame + sizeof header);
      (void)!::send(socket.fd, frame, sizeof frame, 0);
    }
  }

  // Keeps enough one-time keys at the receiver, each batch signed with the identity key.
  void announce_keys(const std::shared_ptr<Session>& owner) {
    Session& s = *owner;
    uint64_t used;
    {
      std::lock_guard<std::mutex> lock(mutex);
      used = s.counter;
    }
    // One batch per round, so that a new session is usable soon and other messages are not held up.
    if (s.keys_made >= used + kKeySupply) return;
    const uint64_t first = s.keys_made + 1;
    std::array<OneTimePublic, kKeyBatch> keys;
    for (size_t i = 0; i < keys.size(); ++i) keys[i] = s.keys->make(static_cast<uint32_t>(first + i));
    s.keys_made += keys.size();
    const auto signature = sign(config.private_key, "ros2-pqc-fast one-time keys",
                                keys_message(context, s.transcript, one_time_parameters(s.ring != nullptr).w, first,
                                             keys.data(), keys.size()));
    Writer w;
    w.number(first).raw(keys.data(), sizeof keys).raw(signature.data(), signature.size());
    post(owner, kKeys, first, w.out);
  }

  // Sends it at once, and again until the receiver acknowledges it.
  void post(const std::shared_ptr<Session>& owner, Type type, uint64_t first_key, const Bytes& content) {
    const uint64_t id = ++batch_id;
    Writer w;
    w.number(id).raw(content.data(), content.size());
    const Header header{type, kVersion, 0, owner->id, ++owner->audit_counter, 0, 0};
    Bytes frame(sizeof header + w.out.size() + kTag);
    std::memcpy(frame.data(), &header, sizeof header);
    owner->audit.seal(header.counter, frame.data(), sizeof header, w.out.data(), w.out.size(), frame.data() + sizeof header);
    (void)!::send(socket.fd, frame.data(), frame.size(), 0);
    const int64_t now = now_ns();
    outbox.push_back({id, first_key, std::move(frame), owner, now, now});
  }

  void flush_audit(const std::shared_ptr<Session>& owner, bool all) {
    Session& s = *owner;
    std::vector<Hash> leaves;
    uint64_t first;
    for (;;) {
      {
        std::lock_guard<std::mutex> lock(mutex);
        if (s.leaves.empty()) return;
        const size_t n = std::min(s.leaves.size(), kMaxBatch);
        leaves.assign(s.leaves.begin(), s.leaves.begin() + n);
        s.leaves.erase(s.leaves.begin(), s.leaves.begin() + n);
        first = s.first_leaf;
        s.first_leaf += n;
      }
      const auto signature = sign(config.private_key, "ros2-pqc-fast audit",
                                  audit_message(context, s.transcript, first, leaves.data(), leaves.size()));
      Writer w;
      w.number(first).number(static_cast<uint32_t>(leaves.size()));
      w.raw(leaves.data(), leaves.size() * sizeof(Hash)).raw(signature.data(), signature.size());
      post(owner, kAudit, 0, w.out);
      if (!all) {
        std::lock_guard<std::mutex> lock(mutex);
        if (s.leaves.size() < kMaxBatch) return;
      }
    }
  }

  void audit_step(int64_t now) {
    if (session) {
      size_t waiting;
      {
        std::lock_guard<std::mutex> lock(mutex);
        waiting = session->leaves.size();
      }
      if (waiting >= kMaxBatch || (waiting > 0 && now - last_batch > config.audit_period_ms * kMs)) {
        last_batch = now;
        flush_audit(session, false);
      }
    }
    // By then the receiver has recorded the one-time signatures. Keys are needed as long as their session.
    outbox.erase(std::remove_if(outbox.begin(), outbox.end(), [&](const Batch& b) {
      return b.first_key ? b.session != session && b.session != pending : now - b.created > kAuditTimeout;
    }), outbox.end());
    for (auto& batch : outbox) {
      if (now - batch.sent < 100 * kMs) continue;
      batch.sent = now;
      (void)!::send(socket.fd, batch.frame.data(), batch.frame.size(), 0);
    }
  }

  const Config config;
  const Log log;
  TrustStore trust;
  const Hash context;
  const unsigned opened_in = fork_generation();
  const Publisher publisher = [] {
    Publisher out;
    random_bytes(out.data(), out.size());
    return out;
  }();
  Socket socket;
  sockaddr_in peer{};

  mutable std::mutex mutex;  // session pointer, record counter and leaves
  std::shared_ptr<Session> session;
  Bytes buffer, signed_command;
  OneTimeKeys::Table table;  // for the next command of the session table_owner
  std::shared_ptr<Session> table_owner;
  std::atomic<uint64_t> budget{0};
  struct Mailbox {
    std::atomic<bool> watched{false};
    std::atomic<bool> full{false};
    size_t len = 0;
    int64_t stamp = 0;
    uint8_t data[1024];
  } mailbox;
  Predictor predictor;
  std::atomic<int64_t> live_until{0};
  std::atomic<bool> large_payloads{false};  // a command did not fit the shared memory
  std::mutex caller_mutex;  // taken before `mutex`
  std::mutex ready_mutex;
  std::condition_variable ready_changed;

  // Worker thread only.
  std::shared_ptr<Session> pending;
  std::unique_ptr<EphemeralInitiator> ephemeral;
  PeerId receiver, pending_receiver;
  Bytes receiver_key, pending_key;
  uint64_t local_id = 0;
  std::array<uint8_t, kCookieBytes> cookie{};
  int cookies_used = 0;
  int64_t init_sent = 0;
  Bytes init_frame, auth_frame;
  int64_t started = 0, last_auth = 0, last_batch = 0, last_alive = 0, last_report_time = 0;
  uint64_t batch_id = 0;
  std::deque<Batch> outbox;
  std::string last_report;
  std::atomic<bool> stop{false};
  std::thread worker, helper;
};

Sender::Sender(Config config, const std::string& topic, const std::string& type, Log log)
    : impl_(std::make_unique<Impl>(std::move(config), topic, type, std::move(log))) {}
Sender::~Sender() {
  // The threads do not exist in a forked child, so there is nothing to join or clean up there.
  if (fork_generation() != impl_->opened_in) (void)impl_.release();
}
bool Sender::send(const uint8_t* data, size_t len) { return impl_->send(data, len); }
bool Sender::ready() const {
  std::lock_guard<std::mutex> lock(impl_->mutex);
  return impl_->live() != nullptr;
}
bool Sender::uses_shared_memory() const {
  std::lock_guard<std::mutex> lock(impl_->mutex);
  const auto s = impl_->live();
  return s && s->ring;
}
bool Sender::wait_ready(int timeout_ms) const {
  std::unique_lock<std::mutex> lock(impl_->ready_mutex);
  return impl_->ready_changed.wait_for(lock, std::chrono::milliseconds(timeout_ms), [this] { return ready(); });
}

}  // namespace pqcf
