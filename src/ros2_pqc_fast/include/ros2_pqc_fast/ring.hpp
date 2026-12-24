// Single-writer single-reader shared-memory ring for sealed records on one host.
// It is only a transport: everything read from it is untrusted until the AEAD tag is checked.
#pragma once

#include <atomic>
#include <memory>
#include <string>

#include "ros2_pqc_fast/crypto.hpp"

namespace pqcf {

class Ring {
 public:
  static constexpr size_t kMaxFrame = 4592;  // a payload of 2 KiB with its one-time signature
  // The receiver creates the segment; the sender opens it by the name passed in the handshake.
  static std::unique_ptr<Ring> create();
  static std::unique_ptr<Ring> attach(const std::string& name);
  ~Ring();
  Ring(const Ring&) = delete;
  Ring& operator=(const Ring&) = delete;

  const std::string& name() const { return name_; }
  // Nobody else can open the segment after this. Call it once both sides have mapped it.
  void detach_name();
  // The peer wrote something no honest writer would; do not use the ring any more.
  bool broken() const { return broken_; }

  // Overwrites the oldest frame when the reader is behind. Returns true if the reader must be woken.
  bool write(const uint8_t* head, size_t head_len, const uint8_t* body, size_t body_len);
  // Copies the next frame out. Returns its length, or 0 if there is none.
  size_t read(uint8_t* out);
  bool readable() const;
  void set_sleeping(bool sleeping);

 private:
  struct Shared;
  Ring(std::string name, Shared* shared, int fd) : name_(std::move(name)), shared_(shared), fd_(fd) {}
  std::string name_;
  Shared* shared_;
  int fd_;
  bool broken_ = false;
  uint64_t position_ = 0;
};

}  // namespace pqcf
