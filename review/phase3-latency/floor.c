/* 機器本底：不含 ROS。
 * floor sleep N 週期_ns：絕對時間睡眠，輸出每次醒來晚了幾 ns（單執行緒等待計時器）。
 * floor spin 秒數：持續讀時鐘，輸出每個大於 20 us 的空隙（行程或虛擬 CPU 被拿走）。 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
static long long now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}
int main(int argc, char **argv) {
    if (argc == 4 && !strcmp(argv[1], "sleep")) {
        long n = atol(argv[2]), period = atol(argv[3]);
        long long due = now() + period;
        for (long i = 0; i < n; i++, due += period) {
            struct timespec t = {due / 1000000000LL, due % 1000000000LL};
            while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL)) {}
            printf("%lld\n", now() - due);
        }
        return 0;
    }
    if (argc == 3 && !strcmp(argv[1], "spin")) {
        long long end = now() + atol(argv[2]) * 1000000000LL, last = now(), t;
        while ((t = now()) < end) {
            if (t - last > 20000) printf("%lld\n", t - last);
            last = now();
        }
        return 0;
    }
    return 2;
}
