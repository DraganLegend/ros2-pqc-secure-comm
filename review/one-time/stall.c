// LD_PRELOAD：第一次在接收端驗證一次性簽章時停頓 800 ms，模擬排程停頓。/tmp/stall 存在才啟用。
#define _GNU_SOURCE
#include <dlfcn.h>
#include <unistd.h>
#include <openssl/sha.h>
void SHA256_Transform(SHA256_CTX* c, const unsigned char* d) {
  static void (*real)(SHA256_CTX*, const unsigned char*);
  if (!real) real = dlsym(RTLD_NEXT, "SHA256_Transform");
  if (access("/tmp/stall", F_OK) == 0 && unlink("/tmp/stall") == 0) usleep(800000);
  real(c, d);
}
