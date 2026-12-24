// Drop-in replacements for an rclcpp publisher and subscription on a protected topic.
//
//   ros2_pqc_fast::Publisher<geometry_msgs::msg::Twist> pub(node, "/cmd_vel");
//   pub.publish(msg);                      // false: no secure session, nothing was sent
//   ros2_pqc_fast::Subscription<geometry_msgs::msg::Twist> sub(node, "/cmd_vel", callback);
//
// The constructors throw if the channel is not configured. The callback runs on the subscription's
// own thread, not on the executor, so protect state shared with other callbacks.
#pragma once

#include <atomic>
#include <cmath>
#include <cstring>
#include <functional>
#include <mutex>
#include <thread>

#include <geometry_msgs/msg/twist.hpp>
#include <rclcpp/rclcpp.hpp>
#include <rclcpp/serialization.hpp>
#include <rclcpp/serialized_message.hpp>

#include "ros2_pqc_fast/channel.hpp"

namespace ros2_pqc_fast {

template <typename T>
bool acceptable(const T&) {
  return true;
}
// Same rule as the ML-DSA per-message path: velocities must be finite.
inline bool acceptable(const geometry_msgs::msg::Twist& m) {
  return std::isfinite(m.linear.x) && std::isfinite(m.linear.y) && std::isfinite(m.linear.z) &&
         std::isfinite(m.angular.x) && std::isfinite(m.angular.y) && std::isfinite(m.angular.z);
}

// Payload format. Twist is six little-endian doubles; every other type uses the CDR of the RMW.
template <typename T>
class Codec {
 public:
  bool encode(const T& message, pqcf::Sender& sender) {
    raw_.get_rcl_serialized_message().buffer_length = 0;
    serialization_.serialize_message(&message, &raw_);
    const auto& buffer = raw_.get_rcl_serialized_message();
    return sender.send(buffer.buffer, buffer.buffer_length);
  }
  void decode(const uint8_t* data, size_t len, T& message) {
    if (raw_.capacity() < len) raw_.reserve(len);
    auto& buffer = raw_.get_rcl_serialized_message();
    std::memcpy(buffer.buffer, data, len);
    buffer.buffer_length = len;
    serialization_.deserialize_message(&raw_, &message);
  }

 private:
  rclcpp::Serialization<T> serialization_;
  rclcpp::SerializedMessage raw_;
};
template <>
class Codec<geometry_msgs::msg::Twist> {
 public:
  bool encode(const geometry_msgs::msg::Twist& m, pqcf::Sender& sender) {
    const double values[6] = {m.linear.x, m.linear.y, m.linear.z, m.angular.x, m.angular.y, m.angular.z};
    return sender.send(reinterpret_cast<const uint8_t*>(values), sizeof values);
  }
  void decode(const uint8_t* data, size_t len, geometry_msgs::msg::Twist& m) {
    double values[6];
    if (len != sizeof values) throw pqcf::Error("wrong size for a Twist");
    std::memcpy(values, data, len);
    m.linear.x = values[0], m.linear.y = values[1], m.linear.z = values[2];
    m.angular.x = values[3], m.angular.y = values[4], m.angular.z = values[5];
  }
};

inline pqcf::Log logger(rclcpp::Node& node) {
  return [log = node.get_logger()](bool error, const std::string& text) {
    if (error) RCLCPP_ERROR(log, "%s", text.c_str());
    else RCLCPP_INFO(log, "%s", text.c_str());
  };
}

template <typename T>
class Publisher {
 public:
  Publisher(rclcpp::Node& node, const std::string& topic, const std::string& config = "")
      : sender_(pqcf::Config::load(config, topic), topic, rosidl_generator_traits::name<T>(), logger(node)) {}

  bool publish(const T& message) {
    if (!acceptable(message)) return false;
    std::lock_guard<std::mutex> lock(mutex_);
    return codec_.encode(message, sender_);
  }
  bool wait_ready(int timeout_ms) const { return sender_.wait_ready(timeout_ms); }
  bool ready() const { return sender_.ready(); }
  bool uses_shared_memory() const { return sender_.uses_shared_memory(); }

 private:
  std::mutex mutex_;
  Codec<T> codec_;
  pqcf::Sender sender_;
};

template <typename T>
class Subscription {
 public:
  using Callback = std::function<void(const T&, const pqcf::Received&)>;

  Subscription(rclcpp::Node& node, const std::string& topic, Callback callback, const std::string& config = "")
      : receiver_(pqcf::Config::load(config, topic), topic, rosidl_generator_traits::name<T>(), logger(node)),
        callback_(std::move(callback)), log_(logger(node)) {
    thread_ = std::thread([this] { run(); });
  }
  ~Subscription() {
    stop_ = true;
    thread_.join();
  }
  pqcf::Stats stats() const { return receiver_.stats(); }

 private:
  void run() {
    std::vector<uint8_t> payload(pqcf::kMaxPayload);
    while (!stop_) {
      try {
        pqcf::Received info;
        if (!receiver_.receive(payload.data(), payload.size(), info, 100)) continue;
        T message;
        codec_.decode(payload.data(), info.len, message);
        if (acceptable(message)) callback_(message, info);
      } catch (const std::exception& exc) {
        log_(true, std::string("command dropped: ") + exc.what());
      }
    }
  }

  Codec<T> codec_;
  pqcf::Receiver receiver_;
  Callback callback_;
  pqcf::Log log_;
  std::atomic<bool> stop_{false};
  std::thread thread_;
};

}  // namespace ros2_pqc_fast
