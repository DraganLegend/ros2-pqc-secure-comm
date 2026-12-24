// 以任意到達時間推動 Predictor，檢查視窗上限與長期輪詢比例。以 UBSan 建置。
#include "predictor.hpp"
#include "one_time.hpp"
#include <cstdio>
#include <random>
using namespace pqcf;
int main() {
  std::mt19937_64 rng(3);
  uint64_t bad = 0, windows = 0; double worst = 0;
  for (double budget : {0.0, 0.2, 1.0}) {
    double top = 0; 
    for (int run = 0; run < 30000; ++run) {
      Predictor p; int64_t now = 1'000'000'000LL * (1 + rng() % 100000), first = now, busy = 0;
      const int64_t base = 1000 + rng() % 3'000'000'000ULL; const int mode = rng() % 5;
      for (int i = 0; i < 400; ++i) {
        int64_t begin = 0, end = 0, gap;
        const bool open = p.window(now, begin, end);
        switch (mode) {
          case 0: gap = base; break;
          case 1: gap = rng() % (2 * base); break;
          case 2: gap = open ? std::max<int64_t>(0, end - now) : base; break;       // 每次都拖到視窗結束：最耗 CPU
          case 3: gap = i % 2 ? 1 : base; break;
          default: gap = rng() % 50 ? base : 100'000'000'000LL; break;
        }
        if (open) {
          ++windows;
          if (end - begin > 2 * budget * 2 * kSecond + 2 || begin < now - 2 * kSecond) ++bad;
          busy += std::max<int64_t>(0, std::min(now + gap, end) - std::max(now, begin));
        }
        const bool polled = open && now + gap >= begin && now + gap <= end;
        now += gap;
        // 操作端多執行緒時 stamp 可能倒退
        p.arrived(mode == 1 ? now - static_cast<int64_t>(rng() % 1000000) : now, polled, budget);
      }
      if (now > first) top = std::max(top, double(busy) / double(now - first));
    }
    std::printf("spin_budget %.1f：輪詢時間最多占 %.1f%%\n", budget, 100 * top); worst = std::max(worst, top);
  }
  std::printf("視窗 %lu 個，超出上限 %lu 個\n", (unsigned long)windows, (unsigned long)bad);
}
