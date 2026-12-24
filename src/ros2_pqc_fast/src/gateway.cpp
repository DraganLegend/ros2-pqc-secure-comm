// Connects unmodified ROS 2 nodes to the secure channel, one process per direction.
//   role=commander: plain Twist topic -> secure channel
//   role=robot:     secure channel -> plain Twist topic
// The plain topic is as exposed as any ROS 2 topic: keep it on one host (ROS_LOCALHOST_ONLY=1) or protect it
// with SROS2. Nodes that use ros2_pqc_fast directly do not need this and are faster.
#include "ros2_pqc_fast/ros.hpp"

int main(int argc, char** argv) {
  using Twist = geometry_msgs::msg::Twist;
  rclcpp::init(argc, argv);
  auto node = std::make_shared<rclcpp::Node>("pqc_gateway");
  int result = 0;
  try {
    const auto role = node->declare_parameter<std::string>("role", "");
    const auto topic = node->declare_parameter<std::string>("topic", "/cmd_vel");
    const auto plain = node->declare_parameter<std::string>("plain_topic", "");
    const auto config = node->declare_parameter<std::string>("config", "");
    if (plain.empty()) throw pqcf::Error("plain_topic is required");
    const auto qos = rclcpp::QoS(1).reliable();
    if (role == "commander") {
      ros2_pqc_fast::Publisher<Twist> secure(*node, topic, config);
      const auto subscription = node->create_subscription<Twist>(plain, qos, [&](Twist::ConstSharedPtr message) {
        if (!secure.publish(*message)) {
          RCLCPP_ERROR_THROTTLE(node->get_logger(), *node->get_clock(), 1000,
                                "command not sent: no secure session, or not finite");
        }
      });
      rclcpp::spin(node);
    } else if (role == "robot") {
      const auto publisher = node->create_publisher<Twist>(plain, qos);
      ros2_pqc_fast::Subscription<Twist> secure(
          *node, topic, [&](const Twist& message, const pqcf::Received&) { publisher->publish(message); }, config);
      rclcpp::spin(node);
    } else {
      throw pqcf::Error("role must be commander or robot");
    }
  } catch (const std::exception& exc) {
    RCLCPP_FATAL(node->get_logger(), "%s", exc.what());
    result = 1;
  }
  rclcpp::shutdown();
  return result;
}
