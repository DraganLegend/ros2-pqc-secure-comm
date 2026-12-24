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
  static constexpr size_t kMaxFrame = 2032;
  // The receiver creates the segment (mode 0600, random name); the sender opens it.
  static std::unique_ptr<Ring> create();
  static std::unique_ptr<Ring> attach(const std::string& name);
  ~Ring();
  Ring(const Ring&) = delete;
  Ring& operator=(const Ring&) = delete;

  const std::string& name() const { return name_; }
  // Remove the name once both sides have mapped it.
  void unlink();

  // Overwrites the oldest frame when the reader is behind. Returns true if the reader must be woken.
  bool write(const uint8_t* head, size_t head_len, const uint8_t* body, size_t body_len);
  // Copies the next frame out. Returns its length, or 0 if there is none.
  size_t read(uint8_t* out);
  bool readable() const;
  void set_sleeping(bool sleeping);

 private:
  struct Shared;
  Ring(std::string name, Shared* shared, bool owner) : name_(std::move(name)), shared_(shared), owner_(owner) {}
  std::string name_;
  Shared* shared_;
  bool owner_;
  uint64_t position_ = 0;
};

}  // namespace pqcf
