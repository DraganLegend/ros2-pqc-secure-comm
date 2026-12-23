/* 測試用 LD_PRELOAD：只替 ROS system clock 加上位移，不影響 DDS 與作業系統時鐘。
 * 位移（奈秒）每次從 CLOCK_OFFSET_FILE 讀取，可在程序執行中改變。 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <time.h>
int32_t rcutils_system_time_now(int64_t *now) {
  struct timespec ts;
  long long off = 0;
  const char *path = getenv("CLOCK_OFFSET_FILE");
  FILE *f = path ? fopen(path, "r") : NULL;
  if (f) { if (fscanf(f, "%lld", &off) != 1) off = 0; fclose(f); }
  clock_gettime(CLOCK_REALTIME, &ts);
  *now = (int64_t)ts.tv_sec * 1000000000LL + ts.tv_nsec + off;
  return 0;
}
