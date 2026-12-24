// 真實的接收端（使用安裝好的產品函式庫）。每收到一筆就印出 session 無關的計數；用法：robot <設定檔> <秒> [每筆處理 ms] [收到第 N 筆後暫停 ms]
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include "ros2_pqc_fast/channel.hpp"
using namespace pqcf;
int main(int argc, char** argv) {
  setvbuf(stdout, nullptr, _IOLBF, 0);
  const int work = argc > 3 ? atoi(argv[3]) : 0, pause_at = argc > 4 ? atoi(argv[4]) : 0, pause_ms = argc > 5 ? atoi(argv[5]) : 0;
  uint64_t n = 0, old = 0; int64_t oldest = 0;
  {
    Receiver r(Config::load(argv[1], "/cmd_vel"), "/cmd_vel", "geometry_msgs/msg/Twist", [](bool e, const std::string& t) { if (e) std::printf("  [接收端] %s\n", t.c_str()); });
    const auto end = std::chrono::steady_clock::now() + std::chrono::duration<double>(atof(argv[2]));
    uint8_t out[2048]; Received info;
    while (std::chrono::steady_clock::now() < end) {
      const auto t = std::chrono::steady_clock::now();
      if (!r.receive(out, sizeof out, info, 50)) continue;
      const int64_t took = std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - t).count();
      ++n; oldest = std::max(oldest, info.age_ns);
      if (took > 600) { ++old; std::printf("  交出命令前在 receive() 內停了 %ld ms，回報 age %.1f ms\n", (long)took, info.age_ns / 1e6); }
      if (work) std::this_thread::sleep_for(std::chrono::milliseconds(work));
      if (n == (uint64_t)pause_at) { std::puts("  應用程式暫停"); std::this_thread::sleep_for(std::chrono::milliseconds(pause_ms)); }
    }
    const auto s = r.stats();
    std::printf("接收端執行 %lu 筆；統計 accepted %lu replayed %lu expired %lu forged %lu unknown %lu unsigned %lu 握手 %lu 拒絕 %lu\n", n, s.accepted, s.replayed, s.expired, s.forged, s.unknown_session, s.unsigned_commands, s.handshakes, s.handshakes_refused);
  }
}
