// Lets several subscriptions on one host share a command topic. The first one is the receiver of the secure channel;
// it hands every command it has verified to the others through a local socket. Both ends check that the other
// belongs to the same user. Such a process could read the private key anyway, so this adds nobody to be trusted.
#pragma once

#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <cstring>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace fan_out {

class Descriptor {
 public:
  explicit Descriptor(int fd = -1) : fd_(fd) {}
  Descriptor(Descriptor&& other) noexcept : fd_(std::exchange(other.fd_, -1)) {}
  Descriptor& operator=(Descriptor&& other) noexcept {
    std::swap(fd_, other.fd_);
    return *this;
  }
  ~Descriptor() {
    if (fd_ >= 0) close(fd_);
  }
  int get() const { return fd_; }
  explicit operator bool() const { return fd_ >= 0; }

 private:
  int fd_;
};

inline bool same_user(int fd) {
  ucred peer{};
  socklen_t size = sizeof peer;
  return getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &peer, &size) == 0 && peer.uid == geteuid();
}

// An abstract address lives as long as the socket and, like the UDP port, belongs to one network namespace.
inline std::pair<sockaddr_un, socklen_t> address(const std::string& listen) {
  sockaddr_un out{};
  out.sun_family = AF_UNIX;
  const std::string name = "ros2-pqc/" + std::to_string(geteuid()) + "/" + listen;
  const size_t length = std::min(name.size(), sizeof out.sun_path - 1);
  std::memcpy(out.sun_path + 1, name.data(), length);
  return {out, static_cast<socklen_t>(offsetof(sockaddr_un, sun_path) + 1 + length)};
}

struct Header {
  uint64_t counter;
  int64_t age_ns;
  uint8_t source[16];
};

class Server {
 public:
  explicit Server(const std::string& listen) : socket_(::socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0)) {
    const auto where = address(listen);
    if (bind(socket_.get(), reinterpret_cast<const sockaddr*>(&where.first), where.second) != 0 ||
        ::listen(socket_.get(), 16) != 0) {
      socket_ = Descriptor();  // the others cannot join; this subscription works
    }
  }
  explicit operator bool() const { return static_cast<bool>(socket_); }
  void accept_waiting() {
    while (socket_) {
      Descriptor client(accept4(socket_.get(), nullptr, nullptr, SOCK_CLOEXEC | SOCK_NONBLOCK));
      if (!client) return;
      if (same_user(client.get()) && clients_.size() < 32) clients_.push_back(std::move(client));
    }
  }
  void send(const Header& header, const uint8_t* data, size_t len) {
    iovec parts[2] = {{const_cast<Header*>(&header), sizeof header}, {const_cast<uint8_t*>(data), len}};
    msghdr message{};
    message.msg_iov = parts;
    message.msg_iovlen = 2;
    clients_.erase(std::remove_if(clients_.begin(), clients_.end(), [&](const Descriptor& client) {
      // One that does not keep up loses commands and never delays the receiver.
      return sendmsg(client.get(), &message, MSG_DONTWAIT | MSG_NOSIGNAL) < 0 && errno != EAGAIN;
    }), clients_.end());
  }

 private:
  Descriptor socket_;
  std::vector<Descriptor> clients_;
};

class Client {
 public:
  // Empty if nobody serves this topic on this host.
  static std::optional<Client> connect(const std::string& listen) {
    Client out;
    out.socket_ = Descriptor(::socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0));
    const auto where = address(listen);
    if (::connect(out.socket_.get(), reinterpret_cast<const sockaddr*>(&where.first), where.second) != 0 ||
        !same_user(out.socket_.get())) return std::nullopt;
    return out;
  }
  enum Result { kNothing, kCommand, kEnded };
  Result receive(Header& header, std::vector<uint8_t>& data, size_t& len, int timeout_ms) {
    pollfd p{socket_.get(), POLLIN, 0};
    if (poll(&p, 1, timeout_ms) <= 0) return kNothing;
    iovec parts[2] = {{&header, sizeof header}, {data.data(), data.size()}};
    msghdr message{};
    message.msg_iov = parts;
    message.msg_iovlen = 2;
    const auto got = recvmsg(socket_.get(), &message, MSG_DONTWAIT);
    if (got < 0) return errno == EAGAIN || errno == EINTR ? kNothing : kEnded;
    if (got == 0) return kEnded;
    if (static_cast<size_t>(got) < sizeof header || (message.msg_flags & MSG_TRUNC)) return kNothing;
    len = static_cast<size_t>(got) - sizeof header;
    return kCommand;
  }

 private:
  Descriptor socket_;
};

}  // namespace fan_out
