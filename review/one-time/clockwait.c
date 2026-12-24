/* GCC 11 的 TSan 沒有攔截 pthread_cond_clockwait，會以為等待期間仍握有 mutex。
   只在 TSan 建置使用：轉成它有攔截的 pthread_cond_timedwait，等待時間相同。 */
#include <pthread.h>
#include <time.h>
int pthread_cond_clockwait(pthread_cond_t* c, pthread_mutex_t* m, clockid_t clock, const struct timespec* until) {
  struct timespec now, real;
  clock_gettime(clock, &now); clock_gettime(CLOCK_REALTIME, &real);
  long long ns = (until->tv_sec - now.tv_sec) * 1000000000LL + until->tv_nsec - now.tv_nsec;
  if (ns < 0) ns = 0;
  ns += real.tv_nsec;
  real.tv_sec += ns / 1000000000LL; real.tv_nsec = ns % 1000000000LL;
  return pthread_cond_timedwait(c, m, &real);
}
