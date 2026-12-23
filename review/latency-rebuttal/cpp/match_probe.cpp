// 不含任何產品程式碼：一個 publisher、一個 subscriber，各自以 50 us 輪詢記錄自己這端的實際配對時刻。
// match_probe sub <旗標檔>
// match_probe pub <旗標檔> <period_ms> <wait: pub|both> <extra_ms> <count>
// pub：發佈端一配對就送第一筆；both：另外等接收端寫出旗標（接收端也已配對）才送。時間為 CLOCK_MONOTONIC（ms）。
#include <chrono>
#include <cstdio>
#include <fstream>
#include <thread>
#include <atomic>
#include <unistd.h>
#include <geometry_msgs/msg/twist.hpp>
#include <rclcpp/rclcpp.hpp>
using Twist = geometry_msgs::msg::Twist;
using namespace std::chrono_literals;
static double now() { return std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now().time_since_epoch()).count(); }
int main(int c, char ** v) {
  rclcpp::init(c, v);
  std::string role = v[1], flag = v[2];
  auto node = std::make_shared<rclcpp::Node>("match_probe_" + role);
  auto qos = rclcpp::QoS(rclcpp::KeepLast(100)).reliable();
  if (role == "sub") {
    auto s = node->create_subscription<Twist>("/probe", qos, [](Twist::ConstSharedPtr m) { printf("R %d %.3f\n", int(m->linear.x), now()); });
    std::atomic<bool> stop{false};
    std::thread t([&] {
      while (!stop && s->get_publisher_count() == 0) std::this_thread::sleep_for(50us);
      if (stop) return;
      double m = now(); printf("SM %.3f\n", m);
      { std::ofstream(flag + ".tmp") << m; } rename((flag + ".tmp").c_str(), flag.c_str());
    });
    double end = now() + std::stod(v[3]);
    rclcpp::executors::SingleThreadedExecutor ex; ex.add_node(node);
    while (rclcpp::ok() && now() < end) ex.spin_once(5ms);
    stop = true; t.join();
  } else {
    double period = std::stod(v[3]), extra = std::stod(v[5]); int n = std::stoi(v[6]);
    auto p = node->create_publisher<Twist>("/probe", qos);
    double dl = now() + 5000;
    while (p->get_subscription_count() == 0 && now() < dl) std::this_thread::sleep_for(50us);
    printf("PM %.3f\n", now());
    if (std::string(v[4]) == "both") while (access(flag.c_str(), F_OK) && now() < dl) std::this_thread::sleep_for(50us);
    std::this_thread::sleep_for(std::chrono::duration<double, std::milli>(extra));
    double t0 = now();
    for (int i = 0; i < n; ++i) {
      while (now() < t0 + i * period) std::this_thread::sleep_for(50us);
      Twist m; m.linear.x = i; printf("S %d %.3f\n", i, now()); p->publish(m);
    }
    std::this_thread::sleep_for(700ms);
  }
  fflush(stdout); rclcpp::shutdown();
}
