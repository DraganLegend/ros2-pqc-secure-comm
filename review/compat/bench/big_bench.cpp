// Latency, throughput, loss and CPU of large messages. Each side is its own process.
//   big_bench send image|cloud WIDTH HEIGHT RATE COUNT reliable|best_effort
//   big_bench recv image|cloud COUNT reliable|best_effort OUTPUT
// RATE > 0: fixed rate. RATE 0: as fast as possible with at most WINDOW messages on the way (the receiver acknowledges
// each one on a small topic of the same protection, if ACK=1).
// Latency: right before publish() until the callback starts (CLOCK_MONOTONIC, same machine).
// CPU: all threads of the process, from the first to the last counted message.
#include <time.h>

#include <algorithm>
#include <atomic>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <std_msgs/msg/int32.hpp>

using sensor_msgs::msg::Image;
using sensor_msgs::msg::PointCloud2;
using std_msgs::msg::Int32;

static int64_t clock_ns(clockid_t id) {
  timespec t;
  clock_gettime(id, &t);
  return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}
static int64_t now() { return clock_ns(CLOCK_MONOTONIC); }
static int64_t cpu() { return clock_ns(CLOCK_PROCESS_CPUTIME_ID); }
static double env(const char* name, double fallback) {
  const char* value = std::getenv(name);
  return value ? std::atof(value) : fallback;
}
static double quantile(std::vector<int64_t> v, double q) {
  if (v.empty()) return -1;
  std::sort(v.begin(), v.end());
  return v[std::min(v.size() - 1, static_cast<size_t>(q * v.size()))] / 1e3;
}

constexpr int kWarmup = 30;

struct Stamp {  // first and last bytes of the payload
  int64_t index, sent;
};

static rclcpp::QoS quality(const std::string& name) {
  return name == "reliable" ? rclcpp::QoS(10).reliable() : rclcpp::QoS(5).best_effort();  // the latter is SensorDataQoS
}

static Image make_image(int width, int height) {
  Image m;
  m.header.frame_id = "camera";
  m.width = width, m.height = height, m.encoding = "rgb8", m.step = width * 3;
  m.data.resize(static_cast<size_t>(width) * height * 3);
  return m;
}
static PointCloud2 make_cloud(int width, int height) {  // x y z intensity, ring, time: 32 bytes per point, as most lidar drivers
  PointCloud2 m;
  m.header.frame_id = "lidar";
  m.width = width, m.height = height, m.point_step = 32, m.row_step = width * 32, m.is_dense = true;
  int offset = 0;
  for (const char* name : {"x", "y", "z", "intensity"}) {
    sensor_msgs::msg::PointField f;
    f.name = name, f.offset = offset, f.datatype = f.FLOAT32, f.count = 1;
    m.fields.push_back(f);
    offset += 4;
  }
  m.data.resize(static_cast<size_t>(width) * height * 32);
  return m;
}

template <class M>
int send(rclcpp::Node::SharedPtr node, M message, double rate, int count, const rclcpp::QoS& qos) {
  std::mutex mutex;
  std::condition_variable wake;
  int acknowledged = -kWarmup - 1;
  auto publisher = node->create_publisher<M>("/compat/big", qos);
  auto acks = node->create_subscription<Int32>("/compat/ack", rclcpp::QoS(1000).reliable(), [&](Int32::ConstSharedPtr m) {
    std::lock_guard<std::mutex> lock(mutex);
    acknowledged = std::max(acknowledged, m->data);
    wake.notify_one();
  });
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(node);
  std::thread spinner([&] { executor.spin(); });
  const auto limit = now() + 20'000'000'000LL;
  while (publisher->get_subscription_count() < 1 || (rate <= 0 && acks->get_publisher_count() < 1)) {
    if (now() > limit) {
      std::fprintf(stderr, "no receiver\n");
      std::_Exit(3);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(50));
  }
  std::this_thread::sleep_for(std::chrono::seconds(2));

  for (size_t i = 0; i < message.data.size(); ++i) message.data[i] = static_cast<uint8_t>(i * 2654435761u >> 13);
  const int window = static_cast<int>(env("WINDOW", 4));
  const auto period = rate > 0 ? static_cast<int64_t>(1e9 / rate) : 0;
  std::vector<int64_t> blocked;
  int timeouts = 0;
  int64_t next = now(), t0 = 0, c0 = 0, late = 0;
  for (int i = -kWarmup; i < count; ++i) {
    if (rate > 0) {
      next += period;
      timespec at{next / 1'000'000'000, next % 1'000'000'000};
      clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &at, nullptr);
      if (i >= 0 && now() - next > period) ++late;  // publish() took so long that the rate was missed
    } else {
      std::unique_lock<std::mutex> lock(mutex);
      if (!wake.wait_for(lock, std::chrono::seconds(1), [&] { return acknowledged >= i - window; })) {
        acknowledged = i - 1;  // lost on the way
        if (i >= 0) ++timeouts;
      }
    }
    if (i == 0) t0 = now(), c0 = cpu();
    Stamp stamp{i, now()};
    std::memcpy(message.data.data(), &stamp, sizeof stamp);
    std::memcpy(message.data.data() + message.data.size() - sizeof stamp, &stamp, sizeof stamp);
    publisher->publish(message);
    if (i >= 0) blocked.push_back(now() - stamp.sent);
  }
  const double cpu_s = (cpu() - c0) / 1e9, wall_s = (now() - t0) / 1e9;
  std::printf("{\"cpu_s\": %.4f, \"wall_s\": %.4f, \"publish_p50_us\": %.1f, \"publish_p99_us\": %.1f, \"late\": %ld, \"timeouts\": %d}\n",
              cpu_s, wall_s, quantile(blocked, 0.5), quantile(blocked, 0.99), static_cast<long>(late), timeouts);
  std::fflush(stdout);
  std::this_thread::sleep_for(std::chrono::seconds(2));
  executor.cancel();
  spinner.join();
  return 0;
}

template <class M>
int receive(rclcpp::Node::SharedPtr node, int count, const rclcpp::QoS& qos, const char* output) {
  std::vector<int64_t> latency(count, -1);
  int64_t first_at = 0, last_at = 0, c0 = 0, c1 = 0;
  long damaged = 0, twice = 0, bytes = 0;
  bool done = false;
  const bool acknowledge = env("ACK", 0) != 0;
  auto ack = node->create_publisher<Int32>("/compat/ack", rclcpp::QoS(1000).reliable());
  auto subscription = node->create_subscription<M>("/compat/big", qos, [&](typename M::ConstSharedPtr m) {
    const int64_t t = now();
    Stamp head, tail;
    std::memcpy(&head, m->data.data(), sizeof head);
    std::memcpy(&tail, m->data.data() + m->data.size() - sizeof tail, sizeof tail);
    if (head.index != tail.index || head.sent != tail.sent) ++damaged;
    if (acknowledge) {
      Int32 answer;
      answer.data = static_cast<int>(head.index);
      ack->publish(answer);
    }
    if (head.index < 0 || head.index >= count) return;
    if (!first_at) first_at = t, c0 = cpu();
    last_at = t, c1 = cpu();
    bytes += static_cast<long>(m->data.size());
    if (latency[head.index] >= 0) ++twice;
    latency[head.index] = t - head.sent;
    if (head.index == count - 1) done = true;
  });
  rclcpp::executors::SingleThreadedExecutor executor;
  executor.add_node(node);
  const int64_t limit = now() + static_cast<int64_t>(env("LIMIT_S", 300) * 1e9);
  while (rclcpp::ok() && now() < limit && !(done || (last_at && now() - last_at > 6'000'000'000LL))) {
    executor.spin_once(std::chrono::milliseconds(200));
  }
  long received = 0;
  std::FILE* out = std::fopen(output, "w");
  if (!out) return 4;
  for (int i = 0; i < count; ++i) {
    received += latency[i] >= 0;
    std::fprintf(out, "%ld\n", static_cast<long>(latency[i]));
  }
  std::fclose(out);
  std::printf("{\"cpu_s\": %.4f, \"wall_s\": %.4f, \"received\": %ld, \"bytes\": %ld, \"damaged\": %ld, \"twice\": %ld}\n",
              (c1 - c0) / 1e9, (last_at - first_at) / 1e9, received, bytes, damaged, twice);
  return 0;
}

int main(int argc, char** argv) {
  rclcpp::init(argc, argv);
  if (argc < 6) return 2;
  const std::string role = argv[1];
  const bool image = std::string(argv[2]) == "image";
  auto node = std::make_shared<rclcpp::Node>("compat_" + role);
  int result;
  if (role == "send") {
    const int width = std::atoi(argv[3]), height = std::atoi(argv[4]), count = std::atoi(argv[6]);
    const double rate = std::atof(argv[5]);
    const auto qos = quality(argv[7]);
    result = image ? send(node, make_image(width, height), rate, count, qos) : send(node, make_cloud(width, height), rate, count, qos);
  } else {
    const int count = std::atoi(argv[3]);
    const auto qos = quality(argv[4]);
    result = image ? receive<Image>(node, count, qos, argv[5]) : receive<PointCloud2>(node, count, qos, argv[5]);
  }
  rclcpp::shutdown();
  return result;
}
