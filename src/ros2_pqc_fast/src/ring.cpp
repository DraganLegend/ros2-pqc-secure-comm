#include "ros2_pqc_fast/ring.hpp"

#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <cstring>

namespace pqcf {
namespace {
constexpr size_t kSlots = 64;
}

struct Ring::Shared {
  alignas(64) std::atomic<uint32_t> sleeping;
  struct alignas(64) Slot {
    std::atomic<uint64_t> state;  // 2n+1 while frame n is written, 2n+2 when it is complete
    std::atomic<uint32_t> len;
    uint32_t unused;
    uint8_t data[kMaxFrame];
  } slots[kSlots];
};
static_assert(std::atomic<uint64_t>::is_always_lock_free, "shared memory needs lock-free atomics");

std::unique_ptr<Ring> Ring::create() {
  uint8_t id[16];
  random_bytes(id, sizeof id);
  std::string name = "/pqcf-";
  for (uint8_t byte : id) {
    name += "0123456789abcdef"[byte >> 4];
    name += "0123456789abcdef"[byte & 15];
  }
  const int fd = shm_open(name.c_str(), O_CREAT | O_EXCL | O_RDWR, 0600);
  if (fd < 0) return nullptr;
  void* map = MAP_FAILED;
  if (posix_fallocate(fd, 0, sizeof(Shared)) == 0) {
    map = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, 0);
  }
  close(fd);
  if (map == MAP_FAILED) {
    shm_unlink(name.c_str());
    return nullptr;
  }
  return std::unique_ptr<Ring>(new Ring(name, static_cast<Shared*>(map), true));
}

std::unique_ptr<Ring> Ring::attach(const std::string& name) {
  const int fd = shm_open(name.c_str(), O_RDWR, 0);
  if (fd < 0) return nullptr;
  struct stat info {};
  void* map = MAP_FAILED;
  if (fstat(fd, &info) == 0 && info.st_uid == geteuid() && info.st_size == static_cast<off_t>(sizeof(Shared))) {
    map = mmap(nullptr, sizeof(Shared), PROT_READ | PROT_WRITE, MAP_SHARED | MAP_POPULATE, fd, 0);
  }
  close(fd);
  if (map == MAP_FAILED) return nullptr;
  return std::unique_ptr<Ring>(new Ring(name, static_cast<Shared*>(map), false));
}

Ring::~Ring() {
  if (owner_) unlink();
  munmap(shared_, sizeof(Shared));
}

void Ring::unlink() {
  if (!name_.empty()) shm_unlink(name_.c_str());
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
  return shared_->slots[position_ % kSlots].state.load(std::memory_order_acquire) >= 2 * position_ + 2;
}

void Ring::set_sleeping(bool sleeping) {
  shared_->sleeping.store(sleeping ? 1 : 0, std::memory_order_relaxed);
  if (sleeping) std::atomic_thread_fence(std::memory_order_seq_cst);
}

}  // namespace pqcf
