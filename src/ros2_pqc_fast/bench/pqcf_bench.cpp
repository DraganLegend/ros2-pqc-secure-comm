// Commander and robot side of the latency benchmark, each its own process.
//   pqcf_bench send topic|fast RATE COUNT          publishes Twist commands
//   pqcf_bench recv topic|fast COUNT OUTPUT        writes "index latency_ns" lines
// topic: plain ROS 2 topics given by the parameters below, for the existing signer/verifier pipeline.
// Latency starts right before publish() and ends when the consumer callback runs.
#include <cstdio>
#include <cstdlib>
#include <mutex>
#include <random>

#include "ros2_pqc_fast/ros.hpp"

using Twist = geometry_msgs::msg::Twist;

static int64_t now() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}
static std::string env(const char* name, const char* fallback) {
  const char* value = std::getenv(name);
  return value ? value : fallback;
}

int main(int argc, char** argv) {
  if (argc < 5) return 2;
  rclcpp::init(argc, argv);
  const std::string role = argv[1];
  const bool fast = std::string(argv[2]) == "fast";
  auto node = std::make_shared<rclcpp::Node>("pqcf_bench_" + role);
  const auto qos = rclcpp::QoS(10).reliable();
  int result = 0;

  if (role == "send") {
    const double rate = std::atof(argv[3]);
    const int count = std::atoi(argv[4]);
    std::unique_ptr<ros2_pqc_fast::Publisher<Twist>> secure;
    rclcpp::Publisher<Twist>::SharedPtr plain;
    if (fast) {
      secure = std::make_unique<ros2_pqc_fast::Publisher<Twist>>(*node, "/cmd_vel");
      if (!secure->wait_ready(10000)) return 3;
      std::fprintf(stderr, "transport=%s\n", secure->uses_shared_memory() ? "shm" : "udp");
    } else {
      plain = node->create_publisher<Twist>(env("SEND_TOPIC", "/cmd_vel/raw"), qos);
      std::this_thread::sleep_for(std::chrono::seconds(3));  // let the whole pipeline match
    }
    timespec next;
    clock_gettime(CLOCK_MONOTONIC, &next);
    const auto period = static_cast<int64_t>(1e9 / rate);
    const double jitter = std::atof(env("JITTER", "0").c_str());  // 0.8: intervals of 0.2 to 1.8 periods
    std::mt19937 random(1);
    std::uniform_real_distribution<double> spread(1 - jitter, 1 + jitter);
    // The first 100 commands warm up both paths; the receiver leaves them out.
    for (int i = -100; i < count; ++i) {
      const int64_t at = next.tv_nsec + static_cast<int64_t>(period * spread(random));
      next.tv_sec += at / 1'000'000'000;
      next.tv_nsec = at % 1'000'000'000;
      clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next, nullptr);
      Twist message;
      message.linear.y = i;
      message.angular.z = 0.1;
      message.linear.x = static_cast<double>(now());
      if (fast) {
        if (!secure->publish(message)) ++result;
      } else {
        plain->publish(message);
      }
    }
    if (result) std::fprintf(stderr, "not sent: %d\n", result);
    std::this_thread::sleep_for(std::chrono::milliseconds(1500));
  } else {
    const int count = std::atoi(argv[3]);
    std::vector<int64_t> latency(count, -1);
    std::atomic<bool> done{false};
    const auto received = [&](const Twist& message) {
      const int64_t t = now();
      const int index = static_cast<int>(message.linear.y);
      if (index >= 0 && index < count) latency[index] = t - static_cast<int64_t>(message.linear.x);
      if (index == count - 1) done = true;
    };
    std::unique_ptr<ros2_pqc_fast::Subscription<Twist>> secure;
    rclcpp::Subscription<Twist>::SharedPtr plain;
    if (fast) {
      secure = std::make_unique<ros2_pqc_fast::Subscription<Twist>>(
          *node, "/cmd_vel", [&](const Twist& m, const pqcf::Received&) { received(m); });
    } else {
      plain = node->create_subscription<Twist>(env("RECV_TOPIC", "/cmd_vel/verified"), qos,
                                               [&](Twist::ConstSharedPtr m) { received(*m); });
    }
    rclcpp::executors::SingleThreadedExecutor executor;
    executor.add_node(node);
    const int64_t limit = now() + std::atoll(env("LIMIT_S", "300").c_str()) * 1'000'000'000LL;
    while (rclcpp::ok() && !done && now() < limit) executor.spin_once(std::chrono::milliseconds(200));
    if (fast) {
      std::this_thread::sleep_for(std::chrono::milliseconds(1200));  // the last audit batch
      const auto s = secure->stats();
      std::fprintf(stderr, "accepted=%lu replayed=%lu expired=%lu forged=%lu unknown=%lu audited=%lu\n", s.accepted,
                   s.replayed, s.expired, s.forged, s.unknown_session, s.audited);
    }
    timespec cpu;
    clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &cpu);
    std::fprintf(stderr, "receiver_cpu_s=%.3f\n", cpu.tv_sec + cpu.tv_nsec / 1e9);
    std::FILE* out = std::fopen(argv[4], "w");
    if (!out) return 4;
    for (int i = 0; i < count; ++i) std::fprintf(out, "%d %ld\n", i, static_cast<long>(latency[i]));
    std::fclose(out);
  }
  rclcpp::shutdown();
  return result ? 5 : 0;
}
