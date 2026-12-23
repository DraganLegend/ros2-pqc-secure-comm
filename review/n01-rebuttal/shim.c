/* rclpy 以 RTLD_LOCAL 載入 librcl，RTLD_NEXT 找不到原函式，所以直接 dlopen。
 * LD_PRELOAD：記錄（並可延遲）rclpy 收到訊號後呼叫的 rcl 函式。不改 rclpy、rcl 或產品。
 * N01_LOG=檔名：記錄；N01_SHUTDOWN_US / N01_TRIGGER_US：在 rcl_shutdown / 訊號執行緒的 trigger 之前延遲。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>

static void rec(const char *ev) {
  static int fd = -2;
  if (fd == -2) { const char *p = getenv("N01_LOG"); fd = p ? open(p, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600) : -1; }
  if (fd < 0) return;
  struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
  char b[96]; int n = snprintf(b, sizeof b, "%lld %s %s\n", t.tv_sec * 1000000000LL + t.tv_nsec, gettid() == getpid() ? "main" : "other", ev);
  if (write(fd, b, n) < 0) {}
}
static void delay(const char *k) { const char *v = getenv(k); if (v) usleep(atoi(v)); }
#define REAL(name, ...) static int (*real)(__VA_ARGS__); if (!real) real = dlsym(dlopen("librcl.so", RTLD_NOW), #name)

int rcl_trigger_guard_condition(void *g) {
  REAL(rcl_trigger_guard_condition, void *);
  if (gettid() != getpid()) delay("N01_TRIGGER_US");
  rec("trigger"); return real(g);
}
int rcl_shutdown(void *c) {
  REAL(rcl_shutdown, void *);
  delay("N01_SHUTDOWN_US"); rec("shutdown_begin"); int r = real(c); rec("shutdown_end"); return r;
}
int rcl_wait(void *w, int64_t t) {
  REAL(rcl_wait, void *, int64_t);
  rec("wait_enter"); int r = real(w, t); rec("wait_return"); return r;
}
