// 白箱探針：直接引入產品的 sender.cpp，不改產品檔案。one_time.cpp 由 build.sh 以 #include 方式加上檢查掛鉤。
// 用法：probe <情境> <sender 設定檔> [參數]
#include <poll.h>
#include <sys/prctl.h>
#include <atomic>
#include <condition_variable>
#include <cstdio>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <set>
#include <string>
#include <thread>
#include <vector>
#define private public
#include "ros2_pqc_fast/channel.hpp"
#undef private
#include "sender.cpp"

using namespace pqcf;
struct SignLog { std::mutex m; std::map<std::pair<std::string, uint32_t>, std::set<std::string>> seen; uint64_t n = 0, prepared = 0, stale = 0; };
SignLog& sign_log();
static const auto quiet = [](bool, const std::string&) {};
static Sender* open_sender(const std::string& path, const std::function<void(Config&)>& change = nullptr) {
  Config c = Config::load(path, "/cmd_vel");
  if (change) change(c);
  return new Sender(c, "/cmd_vel", "geometry_msgs/msg/Twist", quiet);
}
static void summary(const char* name) {
  auto& l = sign_log();
  size_t reused = 0;
  for (auto& e : l.seen) reused += e.second.size() > 1;
  std::printf("%s：簽章 %lu 次（用預備表 %lu），不同金鑰 %zu 把，簽過兩筆不同內容的金鑰 %zu 把，表與金鑰不符 %lu 次\n", name,
              (unsigned long)l.n, (unsigned long)l.prepared, l.seen.size(), reused, (unsigned long)l.stale);
}
static void nap(double s) { std::this_thread::sleep_for(std::chrono::duration<double>(s)); }
static void stop_threads(Sender& s) {  // 讓惡意 sender 自己控制送什麼
  s.impl_->stop = true;
  s.impl_->worker.join();
  if (s.impl_->helper.joinable()) s.impl_->helper.join();
}

// 5c3482b 起預備表改以 session 指標辨認；兩種版本都要能編譯。
template <class I> auto own_table(I& im, int) -> decltype((void)im.table_owner) { im.table_owner = im.session; }
template <class I> auto own_table(I& im, long) -> decltype((void)im.table_session) { im.table_session = im.session->id; }

int main(int argc, char** argv) {
  const std::string mode = argv[1], path = argv[2];
  const int arg = argc > 3 ? atoi(argv[3]) : 0;
  setvbuf(stdout, nullptr, _IOLBF, 0);
  if (mode == "reuse") {  // 多執行緒、頻繁換 session、三種等待方式
    for (const auto wait : {Wait::kBlock, Wait::kPredict, Wait::kSpin}) {
      std::unique_ptr<Sender> s(open_sender(path, [&](Config& c) { c.wait = wait; c.rekey_s = 1; }));
      s->wait_ready(3000);
      const int64_t end = now_ns() + arg * kSecond;
      std::atomic<uint64_t> ok{0}, refused{0};
      std::vector<std::thread> t;
      for (int i = 0; i < 6; ++i) t.emplace_back([&, i] {
        uint8_t data[64]{};
        for (uint64_t n = 0; now_ns() < end; ++n) {
          std::memcpy(data, &n, 8); data[8] = (uint8_t)i;
          s->send(data, 48) ? ++ok : ++refused;
          if (i) nap(i == 1 ? .001 : .0002 * i); else if (n % 200 == 0) nap(.02);
        }
      });
      for (auto& x : t) x.join();
      std::printf("  等待方式 %d：publish 成功 %lu、拒絕 %lu\n", (int)wait, (unsigned long)ok, (unsigned long)refused);
    }
    summary("U1");
  } else if (mode == "sameid") {  // 接收端替連續兩個 session 選同一個編號（白箱安排時序）
    std::unique_ptr<Sender> s(open_sender(path, [](Config& c) { c.wait = Wait::kPredict; }));
    s->wait_ready(3000);
    nap(.1);
    stop_threads(*s);
    auto& im = *s->impl_;
    uint8_t a[48]{1}, b[48]{2};
    { std::lock_guard<std::mutex> l(im.mutex); im.session->counter = 0; im.session->keys->make(1, &im.table); own_table(im, 0); }
    im.send(a, 48);
    auto old = im.session;  // 舊 session 因信任變更結束，新 session 的編號由接收端決定
    SessionKeys keys(Bytes(64, 7), Hash{9});
    auto fresh = std::make_shared<::pqcf::Session>(keys, old->id);
    fresh->keys = std::make_unique<OneTimeKeys>(kOneTimeQuick, fresh->transcript);
    if (!old->ring) fresh->keys = std::make_unique<OneTimeKeys>(kOneTimeCompact, fresh->transcript);
    fresh->keys_ready = 64;
    im.session = fresh;
    im.live_until = now_ns() + kSecond;
    OneTimeKeys::Table spare;
    im.prepare_table(spare);  // helper 認為表已備妥
    im.send(b, 48);
    summary("U2");
    s.release();
  } else if (mode == "drop_evidence") {  // 惡意操作端：先送錯誤的稽核簽章，再立刻送命令
    uint64_t sent = 0;
    for (int round = 0; round < arg; ++round) {
      Sender* s = open_sender(path, [](Config& c) { c.wait = Wait::kBlock; });
      if (!s->wait_ready(3000)) { std::puts("沒有連上"); continue; }
      nap(.03);
      stop_threads(*s);
      auto& im = *s->impl_;
      Writer w;
      Hash leaf{};
      const Bytes bad(kSignature);
      w.number<uint64_t>(1).number<uint32_t>(1).raw(leaf.data(), 32).raw(bad.data(), bad.size());
      im.post(im.session, kAudit, 0, w.out);
      uint8_t data[48]{};
      for (int i = 0; i < 20; ++i) { data[0] = (uint8_t)i; sent += im.send(data, 48); }
      nap(.05);
    }
    std::printf("惡意操作端送出 %lu 筆\n", (unsigned long)sent);
    _exit(0);
  } else if (mode == "key_flood") {  // 惡意操作端：執行一筆後，公布大量金鑰把那一批擠掉
    Sender* s = open_sender(path, [](Config& c) { c.wait = Wait::kBlock; });
    s->wait_ready(3000);
    nap(.3);
    stop_threads(*s);
    auto& im = *s->impl_;
    uint8_t data[48]{42};
    std::printf("送出 1 筆命令：%d\n", im.send(data, 48));
    auto announce = [&](uint64_t first) {
      std::array<OneTimePublic, kKeyBatch> k{};
      const auto sig = sign(im.config.private_key, "ros2-pqc-fast one-time keys",
                            keys_message(im.context, im.session->transcript, one_time_parameters(im.session->ring != nullptr).w, first, k.data(), k.size()));
      Writer w; w.number(first).raw(k.data(), sizeof k).raw(sig.data(), sig.size());
      im.post(im.session, kKeys, first, w.out);
    };
    for (int i = 0; i < 1100; ++i) { announce(100033 + 64 * i); nap(.0015); }
    if (arg) announce(1);
    nap(7);
    _exit(0);
  } else if (mode == "overlap") {  // 惡意操作端：先公布真的 1025 起（對齊），再公布重疊的假 1001 起（arg=0）或同起點的假 1025 起（arg=1），然後用 1040 簽命令
    Sender* s = open_sender(path, [](Config& c) { c.wait = Wait::kBlock; });
    s->wait_ready(3000);
    nap(.5);
    stop_threads(*s);
    auto& im = *s->impl_;
    int made = 0;
    for (const uint64_t first : {uint64_t{1025}, uint64_t{arg ? 1025u : 1001u}}) {
      std::array<OneTimePublic, kKeyBatch> k{};
      if (!made++) for (size_t i = 0; i < k.size(); ++i) k[i] = im.session->keys->make((uint32_t)(first + i));
      const auto sig = sign(im.config.private_key, "ros2-pqc-fast one-time keys",
                            keys_message(im.context, im.session->transcript, one_time_parameters(im.session->ring != nullptr).w, first, k.data(), k.size()));
      Writer w; w.number(first).raw(k.data(), sizeof k).raw(sig.data(), sig.size());
      im.post(im.session, kKeys, first, w.out);
      nap(.1);
    }
    im.session->counter = 1039;
    im.session->keys_ready = 1088;
    uint8_t data[48]{42};
    std::printf("送出 1 筆命令：%d\n", im.send(data, 48));
    nap(7);
    _exit(0);
  } else if (mode == "rate") {  // 誠實的操作端：固定頻率，數 publish() 說成功但其實沒送出的筆數
    const Wait wait = argc > 5 ? (Wait)atoi(argv[5]) : Wait::kPredict;
    const int seconds = argc > 4 ? atoi(argv[4]) : 3;
    std::unique_ptr<Sender> s(open_sender(path, [&](Config& c) { c.wait = wait; }));
    s->wait_ready(3000);
    nap(.5);
    uint8_t data[48]{};
    uint64_t ok = 0, no = 0, calls = 0, longest = 0, run = 0;
    const int64_t begin = now_ns(), step = arg ? kSecond / arg : 0;
    for (int64_t next = begin; next < begin + seconds * kSecond; ++calls) {
      if (s->send(data, 48)) { ++ok; run = 0; } else { ++no; longest = std::max(longest, ++run); }
      next = step ? next + step : now_ns();
      while (now_ns() < next) if (next - now_ns() > 200000) nap(.0001);
    }
    nap(.2);
    std::lock_guard<std::mutex> l(s->impl_->mutex);
    const auto real = s->impl_->session ? s->impl_->session->counter : 0;
    std::printf("頻率 %s、等待方式 %d：呼叫 %lu，回傳 true %lu，false %lu（最長連續 %lu）；實際簽章送出 %lu，說成功但沒送 %ld\n",
                arg ? std::to_string(arg).c_str() : "不限", (int)wait, (unsigned long)calls, (unsigned long)ok, (unsigned long)no,
                (unsigned long)longest, (unsigned long)real, (long)(ok - real));
  } else if (mode == "steady") {
    std::unique_ptr<Sender> s(open_sender(path));
    s->wait_ready(3000);
    uint8_t data[48]{};
    uint64_t ok = 0, no = 0;
    for (int i = 0; i < arg * 100; ++i) { s->send(data, 48) ? ++ok : ++no; nap(.01); }
    std::printf("100 Hz 正常操作端：true %lu，false %lu\n", (unsigned long)ok, (unsigned long)no);
  } else if (mode == "vector") {  // 供獨立的 Python 驗證
    for (const auto& p : {kOneTimeQuick, kOneTimeCompact}) {
      Hash t; random_bytes(t.data(), 32);
      OneTimeKeys k(p, t);
      for (uint32_t q : {1u, 77u, 4000000000u}) {
        OneTimeKeys::Table table;
        const auto pub = k.make(q, &table);
        Bytes sig(p.signature_size()), sig2(p.signature_size());
        k.sign(q, {"head", 4, "body", 4}, &table, sig.data());
        k.sign(q, {"head", 4, "body", 4}, nullptr, sig2.data());
        const auto id = OneTimeKeys::id_for(t);
        auto hex = [](const uint8_t* d, size_t n) { for (size_t i = 0; i < n; ++i) std::printf("%02x", d[i]); std::printf(" "); };
        std::printf("%d %u %d ", p.w, q, sig == sig2); hex(id.data(), 16); hex(pub.data(), 24); hex(sig.data(), sig.size()); std::puts("");
      }
    }
  }
}
