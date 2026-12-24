#include "ros2_pqc_fast/ring.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstdio>
#include <cstring>

namespace pqcf {
namespace {
constexpr size_t kSlots = 64;
}

struct Ring::Shared {
  uint8_t id[16];
  alignas(64) std::atomic<uint32_t> sleeping;
  struct alignas(64) Slot {
    std::atomic<uint64_t> state;  // 2n+1 while frame n is written, 2n+2 when it is complete
    std::atomic<uint32_t> len;
    uint32_t unused;
    uint8_t data[kMaxFrame];
  } slots[kSlots];
};
static_assert(std::atomic<uint64_t>::is_always_lock_free, "shared memory needs lock-free atomics");

// The segment is an anonymous file whose size is sealed, so the peer cannot shrink it under us. The peer
// reaches it through /proc, which works only for the same user in the same PID namespace.
std::unique_ptr<Ring> Ring::create() {
  const int fd = memfd_create("pqcf-ring", MFD_CLOEXEC | MFD_ALLOW_SEALING);
  if (fd < 0) return nullptr;
  void* map = MAP_FAILED;
  if (ftruncate(fd, sizeof(Shared)) == 0 && fcntl(fd, F_ADD_SEALS, F_SEAL_SHRINK | F_SEAL_GROW | F_SEAL_SEAL) == 0) {
    map = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, 0);
  }
  if (map == MAP_FAILED) {
    close(fd);
    return nullptr;
  }
  auto* shared = static_cast<Shared*>(map);
  random_bytes(shared->id, sizeof shared->id);
  std::string name = std::to_string(getpid()) + " " + std::to_string(fd) + " ";
  name.append(reinterpret_cast<const char*>(shared->id), sizeof shared->id);
  return std::unique_ptr<Ring>(new Ring(std::move(name), shared, fd));
}

std::unique_ptr<Ring> Ring::attach(const std::string& name) {
  int pid = 0, number = 0, used = 0;
  if (std::sscanf(name.c_str(), "%9d %9d%n", &pid, &number, &used) != 2 || pid <= 0 || number < 0 ||
      name.size() != static_cast<size_t>(used) + 17 || name[used] != ' ') {
    return nullptr;
  }
  ++used;  // not matched by sscanf, which would also skip an id that starts with white space
  const auto path = "/proc/" + std::to_string(pid) + "/fd/" + std::to_string(number);
  const int fd = open(path.c_str(), O_RDWR | O_CLOEXEC | O_NONBLOCK | O_NOCTTY);
  if (fd < 0) return nullptr;
  struct stat info {};
  void* map = MAP_FAILED;
  const int seals = fcntl(fd, F_GET_SEALS);
  if (seals >= 0 && (seals & F_SEAL_SHRINK) && fstat(fd, &info) == 0 && info.st_size == static_cast<off_t>(sizeof(Shared))) {
    map = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, 0);
  }
  close(fd);
  if (map == MAP_FAILED) return nullptr;
  auto* shared = static_cast<Shared*>(map);
  if (std::memcmp(shared->id, name.data() + used, 16) != 0) {
    munmap(map, sizeof(Shared));
    return nullptr;
  }
  return std::unique_ptr<Ring>(new Ring("", shared, -1));
}

Ring::~Ring() {
  detach_name();
  munmap(shared_, sizeof(Shared));
}

void Ring::detach_name() {
  if (fd_ >= 0) close(fd_);
  fd_ = -1;
  name_.clear();
}

bool Ring::write(const uint8_t* head, size_t head_len, const uint8_t* body, size_t body_len) {
  if (head_len + body_len > kMaxFrame) throw Error("frame does not fit the ring");
  auto& slot = shared_->slots[position_ % kSlots];
  slot.state.store(2 * position_ + 1, std::memory_order_relaxed);
  std::atomic_thread_fence(std::memory_order_release);
  std::memcpy(slot.data, head, head_len);
  std::memcpy(slot.data + head_len, body, body_len);
  slot.len.store(static_cast<uint32_t>(head_len + body_len), std::memory_order_relaxed);
  slot.state.store(2 * position_ + 2, std::memory_order_release);
  ++position_;
  // Pairs with the fence in set_sleeping(): either we see the flag or the reader sees the frame.
  std::atomic_thread_fence(std::memory_order_seq_cst);
  return shared_->sleeping.load(std::memory_order_relaxed) != 0;
}

size_t Ring::read(uint8_t* out) {
  auto& slot = shared_->slots[position_ % kSlots];
  const uint64_t state = slot.state.load(std::memory_order_acquire);
  const uint64_t complete = 2 * position_ + 2;
  if (state < complete) return 0;
  if (state > complete) {
    // No honest writer gets this far ahead.
    if (state - complete > (uint64_t{1} << 32)) broken_ = true;
    if (broken_) return 0;
    // Overrun. Skip to the frame now in this slot; the frames before it are stale.
    position_ = (state - 1) / 2;
    return 0;
  }
  const size_t len = slot.len.load(std::memory_order_relaxed);
  if (len <= kMaxFrame) std::memcpy(out, slot.data, len);
  std::atomic_thread_fence(std::memory_order_acquire);
  if (slot.state.load(std::memory_order_relaxed) != complete) return 0;  // overwritten while copying
  ++position_;
  return len <= kMaxFrame ? len : 0;
}

bool Ring::readable() const {
  return !broken_ && shared_->slots[position_ % kSlots].state.load(std::memory_order_acquire) >= 2 * position_ + 2;
}

void Ring::set_sleeping(bool sleeping) {
  shared_->sleeping.store(sleeping ? 1 : 0, std::memory_order_relaxed);
  if (sleeping) std::atomic_thread_fence(std::memory_order_seq_cst);
}

}  // namespace pqcf
