// Ring::attach 與 Ring::read 的探針。以 ASan/UBSan 建置；直接 include ring.cpp 以便看到 Shared。
#include <sstream>
#include <string>
#include <vector>
#include <functional>
#include <memory>
#include <mutex>
#include <thread>
#include <random>
#include <chrono>
#include <array>
#include <map>
#include <atomic>
#include <algorithm>
#define private public
#include "ring.cpp"
#include "wire.hpp"
#undef private
#include <sys/wait.h>
#include <sys/socket.h>
#include <chrono>
#include <random>
#include <thread>
#include <cerrno>
using namespace pqcf;
static int bad = 0;
static void expect(bool ok, const char* what) { std::printf("%s %s\n", ok ? "通過" : "失敗", what); bad += !ok; }
static std::string named(int pid, int fd, const std::string& id) { return std::to_string(pid) + " " + std::to_string(fd) + " " + id; }
int main() {
  setvbuf(stdout, nullptr, _IOLBF, 0);
  std::mt19937_64 rng(1);
  auto ring = Ring::create();
  const std::string good = ring->name(), id = good.substr(good.size() - 16);
  expect(Ring::attach(good) != nullptr, "正常名稱可以連上");
  // 1. 名稱
  int accepted = 0;
  const char* odd[] = {"", " ", "1", "1 2", "1 2 ", "-1 3 ", "0 3 ", "999999999 999999999 ", "9999999999 3 ", "1 -3 ", "+1 +3 ", "1\n3 ", "a b ", "%s %n "};
  for (auto o : odd) accepted += Ring::attach(std::string(o) + std::string(16, 'x')) != nullptr, accepted += Ring::attach(o) != nullptr;
  for (int i = 0; i < 300000; ++i) {
    std::string n = good;
    const int edits = 1 + rng() % 4;
    for (int e = 0; e < edits; ++e) switch (rng() % 4) {
      case 0: if (!n.empty()) n[rng() % n.size()] = static_cast<char>(rng()); break;
      case 1: n.insert(n.begin() + rng() % (n.size() + 1), static_cast<char>(rng())); break;
      case 2: if (!n.empty()) n.erase(n.begin() + rng() % n.size()); break;
      case 3: n.resize(rng() % 64, '\0'); break;
    }
    auto r = Ring::attach(n);
    if (r && n.substr(n.size() - 16) != id) ++accepted;
  }
  expect(accepted == 0, "30 萬個變造名稱都沒有連上 id 不符的對象");
  int spaces = 0;
  for (int i = 0; i < 20000; ++i) { auto r = Ring::create(); spaces += Ring::attach(r->name()) == nullptr; }
  expect(spaces == 0, "2 萬個隨機 id（含以空白開頭者）都能連上");
  // 2. 指向其他種類的 fd
  auto file = [&](size_t size, int seals, bool with_id) {
    const int fd = memfd_create("x", MFD_ALLOW_SEALING); (void)!ftruncate(fd, size);
    if (with_id) (void)!pwrite(fd, id.data(), 16, 0);
    if (seals) fcntl(fd, F_ADD_SEALS, seals);
    return fd;
  };
  const size_t right = sizeof(Ring::Shared);
  auto at = [&](int fd) { return Ring::attach(named(getpid(), fd, id)) != nullptr; };
  expect(!at(file(right, 0, true)), "沒有封住大小：拒絕");
  expect(!at(file(right - 1, F_SEAL_SHRINK, true)) && !at(file(right + 4096, F_SEAL_SHRINK, true)) && !at(file(0, F_SEAL_SHRINK, false)), "大小不符：拒絕");
  expect(!at(file(right, F_SEAL_SHRINK | F_SEAL_WRITE, true)), "唯讀封印：拒絕");
  expect(!at(file(right, F_SEAL_SHRINK, false)), "id 不符：拒絕");
  int p[2], s[2]; (void)!pipe(p); socketpair(AF_UNIX, SOCK_STREAM, 0, s);
  const auto t = std::chrono::steady_clock::now();
  const int reg = open("/tmp/regular", O_RDWR | O_CREAT, 0600);
  expect(!at(p[0]) && !at(p[1]) && !at(s[0]) && !at(reg) && !at(open("/tmp", O_RDONLY)) && !at(open("/dev/zero", O_RDWR)), "管線、socket、一般檔、目錄、裝置：拒絕");
  expect(std::chrono::steady_clock::now() - t < std::chrono::seconds(1), "上述不會停住");
  const int shrink = file(right, F_SEAL_SHRINK, true);
  auto attached = Ring::attach(named(getpid(), shrink, id));
  expect(attached && ftruncate(shrink, 0) != 0 && errno == EPERM, "連上後對方不能縮小檔案（不會 SIGBUS）");
  // 3. 其他使用者（本程式以 root 執行）
  auto as = [&](int uid, auto f) { const pid_t c = fork(); if (!c) { if (uid) { (void)!setgid(uid); (void)!setuid(uid); } _exit(f()); } int st; waitpid(c, &st, 0); return WIFEXITED(st) ? WEXITSTATUS(st) : 99; };
  expect(as(65534, [&] { return Ring::attach(good) ? 1 : 0; }) == 0, "其他使用者知道完整名稱也連不上 root 的 ring");
  int pp[2]; (void)!pipe(pp);
  const pid_t other = fork();
  if (!other) { (void)!setgid(1000); (void)!setuid(1000); auto r = Ring::create(); const auto n = r->name(); (void)!write(pp[1], n.data(), n.size()); sleep(3); _exit(0); }
  char buf[128]; const ssize_t n = read(pp[0], buf, sizeof buf); sleep(1);
  expect(as(65534, [&] { return Ring::attach(std::string(buf, n)) ? 1 : 0; }) == 0, "使用者 65534 連不上使用者 1000 的 ring");
  waitpid(other, nullptr, 0);
  // 4. 內容：另一執行緒任意改寫共享記憶體，讀取端不能越界也不能停住
  auto reader = Ring::create();
  const auto rn = reader->name();
  auto* raw = [&] { int pid, fd; sscanf(rn.c_str(), "%d %d", &pid, &fd); return static_cast<Ring::Shared*>(mmap(nullptr, right, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0)); }();
  std::atomic<bool> stop{false};
  std::atomic<uint64_t> hint{0};
  std::thread evil([&] {
    std::mt19937_64 g(2);
    while (!stop) {
      auto& slot = raw->slots[g() % 64];
      switch (g() % 5) {
        case 0: slot.state = g(); break;
        case 1: slot.state = 2 * (hint + g() % 70) + 2; break;
        case 2: slot.len = static_cast<uint32_t>(g()); break;
        case 3: slot.len = static_cast<uint32_t>(Ring::kMaxFrame + g() % 2); break;
        case 4: raw->slots[hint % 64].state = 2 * hint + g() % 6; break;
      }
    }
  });
  std::vector<uint8_t> out(Ring::kMaxFrame);  // 剛好這麼大，ASan 會抓到越界
  uint64_t reads = 0, frames = 0, over = 0, broke = 0; int64_t worst = 0;
  for (const int64_t end = now_ns() + 8 * kSecond; now_ns() < end; ++reads) {
    const int64_t b = now_ns();
    const size_t len = reader->read(out.data()); (void)reader->readable();
    worst = std::max(worst, now_ns() - b);
    frames += len > 0; over += len > Ring::kMaxFrame; hint = reader->position_;
    if (reader->broken()) { ++broke; reader->broken_ = false; reader->position_ = 0; }
  }
  stop = true; evil.join();
  std::printf("內容變造：讀取 %lu 次、取得 %lu 筆、判定損毀 %lu 次、單次最長 %.2f ms\n", (unsigned long)reads, (unsigned long)frames, (unsigned long)broke, worst / 1e6);
  expect(over == 0 && frames > 0 && broke > 0, "內容變造沒有越界");
  std::printf("失敗 %d 項\n", bad);
}
