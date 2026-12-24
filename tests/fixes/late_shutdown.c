/* LD_PRELOAD：讓 rcl_shutdown 晚 50 ms 完成，使 rclpy 收到 SIGTERM 時的競爭（N-01）每次都發生。
 * rclpy 以 RTLD_LOCAL 載入 librcl，RTLD_NEXT 找不到原函式，所以直接 dlopen。取自 review/n01-rebuttal/shim.c。 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <unistd.h>

int rcl_shutdown(void *context) {
  int (*real)(void *) = dlsym(dlopen("librcl.so", RTLD_NOW), "rcl_shutdown");
  usleep(50000);
  return real(context);
}
