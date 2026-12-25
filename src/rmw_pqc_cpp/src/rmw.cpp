// ROS 2 middleware that is secure by default. Existing nodes use it without changes: RMW_IMPLEMENTATION=rmw_pqc_cpp.
//
//   - Everything goes through rmw_fastrtps_cpp with DDS Security (SROS2). Without credentials, or with a security
//     strategy other than Enforce, no node starts.
//   - Command topics (the channels of fast.yaml) do not use DDS for their data. They go through ros2_pqc_fast, so
//     every command is checked against the sender's one-time signature before the node sees it. The DDS publisher or
//     subscription of the same name exists only so that tools show the topic; what arrives on it is never delivered.
//   - A topic with a velocity or trajectory type that has no channel is refused, unless policy.yaml names it.
//
// Design and limits: docs/one_command_zh.md
#include <dlfcn.h>
#include <sys/stat.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <filesystem>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <shared_mutex>
#include <thread>
#include <tuple>
#include <unordered_map>
#include <vector>

#include <rcutils/logging_macros.h>
#include <rmw/error_handling.h>
#include <rmw/event.h>
#include <rmw/features.h>
#include <rmw/get_network_flow_endpoints.h>
#include <rmw/get_node_info_and_types.h>
#include <rmw/get_service_names_and_types.h>
#include <rmw/get_topic_endpoint_info.h>
#include <rmw/get_topic_names_and_types.h>
#include <rmw/rmw.h>
#include <rosidl_typesupport_introspection_c/field_types.h>
#include <rosidl_typesupport_introspection_c/identifier.h>
#include <rosidl_typesupport_introspection_c/message_introspection.h>
#include <rosidl_typesupport_introspection_cpp/identifier.hpp>
#include <rosidl_typesupport_introspection_cpp/message_introspection.hpp>
#include <yaml-cpp/yaml.h>

#include "fan_out.hpp"
#include "ros2_pqc_fast/channel.hpp"

namespace {

constexpr char kName[] = "rmw_pqc_cpp";
constexpr char kBase[] = "librmw_fastrtps_cpp.so";
// Messages that move a robot.
const std::set<std::string> kCommandTypes = {
    "geometry_msgs/msg/Twist",          "geometry_msgs/msg/TwistStamped",
    "ackermann_msgs/msg/AckermannDrive", "ackermann_msgs/msg/AckermannDriveStamped",
    "trajectory_msgs/msg/JointTrajectory", "control_msgs/msg/JointJog"};

void* base_symbol(const char* name) {
  static void* const library = dlopen(kBase, RTLD_NOW | RTLD_LOCAL);
  void* const symbol = library ? dlsym(library, name) : nullptr;
  if (!symbol) {
    const char* const reason = dlerror();
    std::fprintf(stderr, "%s: cannot use %s: %s\n", kName, kBase, reason ? reason : name);
    std::abort();
  }
  return symbol;
}
#define BASE(name) \
  ([] { static const auto f = reinterpret_cast<decltype(&::name)>(base_symbol(#name)); return f; }())

int64_t steady_ns() {
  timespec t;
  clock_gettime(CLOCK_MONOTONIC, &t);
  return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}
void pause_cpu() {
#if defined(__x86_64__)
  __builtin_ia32_pause();
#elif defined(__aarch64__)
  asm volatile("yield");
#endif
}
int64_t wall_ns() {
  timespec t;
  clock_gettime(CLOCK_REALTIME, &t);
  return t.tv_sec * 1'000'000'000LL + t.tv_nsec;
}

void log(bool error, const std::string& text) {
  if (error) RCUTILS_LOG_ERROR_NAMED(kName, "%s", text.c_str());
  else RCUTILS_LOG_INFO_NAMED(kName, "%s", text.c_str());
}

// ---- which topics are commands ----

struct Policy {
  std::set<std::string> channels;  // protected command topics
  std::set<std::string> dds_only;  // command types that need no signature per message
};

std::string config_path() {
  const char* const path = std::getenv("ROS2_PQC_CONFIG");
  return path && *path ? path : "/etc/ros2_pqc/current/fast.yaml";
}

YAML::Node load_owned(const std::filesystem::path& path) {
  struct stat info {};
  if (stat(path.c_str(), &info) != 0) throw pqcf::Error(path.string() + " does not exist");
  if (info.st_mode & 022) throw pqcf::Error(path.string() + " must not be writable by group or others");
  return YAML::LoadFile(path.string());
}

Policy load_policy() {
  Policy out;
  const std::filesystem::path path = config_path();
  const auto fast = load_owned(path);
  for (const auto& item : fast["channels"]) out.channels.insert(item.first.as<std::string>());
  const auto extra = path.parent_path() / "policy.yaml";
  if (std::filesystem::exists(extra)) {
    for (const auto& item : load_owned(extra)["dds_only"]) out.dds_only.insert(item.as<std::string>());
  }
  return out;
}

std::string type_name(const rosidl_message_type_support_t* support) {
  const auto join = [](std::string space, const std::string& separator, const std::string& name) {
    for (size_t at; (at = space.find(separator)) != std::string::npos;) space.replace(at, separator.size(), "/");
    return space + "/" + name;
  };
  if (const auto* c = get_message_typesupport_handle(support, rosidl_typesupport_introspection_c__identifier)) {
    const auto* m = static_cast<const rosidl_typesupport_introspection_c__MessageMembers*>(c->data);
    return join(m->message_namespace_, "__", m->message_name_);
  }
  rcutils_reset_error();
  if (const auto* c = get_message_typesupport_handle(support, rosidl_typesupport_introspection_cpp::typesupport_identifier)) {
    const auto* m = static_cast<const rosidl_typesupport_introspection_cpp::MessageMembers*>(c->data);
    return join(m->message_namespace_, "::", m->message_name_);
  }
  rcutils_reset_error();
  throw pqcf::Error("cannot tell the message type");  // refuse: it could be a command
}

template <typename Members>
bool has_long_array(const Members* message) {
  for (uint32_t i = 0; i < message->member_count_; ++i) {
    const auto& field = message->members_[i];
    if (field.is_array_ && (field.array_size_ == 0 || field.array_size_ > 64)) return true;
    if (field.type_id_ == rosidl_typesupport_introspection_c__ROS_TYPE_MESSAGE &&
        has_long_array(static_cast<const Members*>(field.members_->data))) return true;
  }
  return false;
}

// Trajectories, for example, may not fit the shared memory. Changing the path when the first one is sent would lose it.
bool may_be_large(const rosidl_message_type_support_t* support) {
  if (const auto* c = get_message_typesupport_handle(support, rosidl_typesupport_introspection_c__identifier)) {
    return has_long_array(static_cast<const rosidl_typesupport_introspection_c__MessageMembers*>(c->data));
  }
  rcutils_reset_error();
  const auto* c = get_message_typesupport_handle(support, rosidl_typesupport_introspection_cpp::typesupport_identifier);
  if (!c) rcutils_reset_error();
  return !c || has_long_array(static_cast<const rosidl_typesupport_introspection_cpp::MessageMembers*>(c->data));
}

bool is_command(const std::string& topic, const std::string& type) {
  const auto policy = load_policy();
  if (policy.channels.count(topic)) return true;
  if (kCommandTypes.count(type) && !policy.dds_only.count(topic)) {
    throw pqcf::Error(topic + " (" + type + ") can move a robot but is not a protected command topic. Run \"pqc_fleet "
                      "renew --command " + topic + "\" on the robot it moves, or set the host up with --dds-only " + topic);
  }
  return false;
}

// ---- payload: CDR of the base RMW. Twist without the CDR header equals the format of ros2_pqc_fast::Publisher ----

constexpr char kTwist[] = "geometry_msgs/msg/Twist";
constexpr uint8_t kCdrHeader[4] = {0, 1, 0, 0};
constexpr size_t kTwistSize = 48;

bool finite_twist(const uint8_t* data) {
  double v[6];
  std::memcpy(v, data, sizeof v);
  return std::isfinite(v[0]) && std::isfinite(v[1]) && std::isfinite(v[2]) && std::isfinite(v[3]) &&
         std::isfinite(v[4]) && std::isfinite(v[5]);
}

struct Buffer {
  rmw_serialized_message_t raw = rmw_get_zero_initialized_serialized_message();
  Buffer() {
    const auto allocator = rcutils_get_default_allocator();
    if (rmw_serialized_message_init(&raw, 0, &allocator) != RMW_RET_OK) throw std::bad_alloc();
  }
  ~Buffer() { (void)!rmw_serialized_message_fini(&raw); }
  Buffer(const Buffer&) = delete;
  Buffer& operator=(const Buffer&) = delete;
};

struct SecurePublisher {
  SecurePublisher(const std::string& name, const std::string& type, const rosidl_message_type_support_t* ts)
      : topic(name), twist(type == kTwist), support(ts), sender(config_for(name, ts), name, type, log) {}

  rmw_ret_t publish(const void* message) {
    std::lock_guard<std::mutex> lock(mutex);
    const auto result = BASE(rmw_serialize)(message, support, &buffer.raw);
    return result == RMW_RET_OK ? send(buffer.raw) : result;
  }
  rmw_ret_t publish_serialized(const rmw_serialized_message_t& message) {
    std::lock_guard<std::mutex> lock(mutex);
    return send(message);
  }

  const std::string topic;

 private:
  static pqcf::Config config_for(const std::string& name, const rosidl_message_type_support_t* ts) {
    auto config = pqcf::Config::load(config_path(), name);
    config.shared_memory = config.shared_memory && !may_be_large(ts);
    return config;
  }
  rmw_ret_t send(const rmw_serialized_message_t& m) {
    const uint8_t* data = m.buffer;
    size_t len = m.buffer_length;
    if (twist) {
      if (len != kTwistSize + 4 || std::memcmp(data, kCdrHeader, 4) != 0) {
        RMW_SET_ERROR_MSG("not a little-endian Twist");
        return RMW_RET_ERROR;
      }
      data += 4, len -= 4;
      if (!finite_twist(data)) return dropped("the command contains NaN or infinity");
    }
    try {
      return sender.send(data, len) ? RMW_RET_OK : dropped("there is no secure session with the receiver");
    } catch (const std::exception& exc) {
      RMW_SET_ERROR_MSG_WITH_FORMAT_STRING("command on %s not sent: %s", topic.c_str(), exc.what());
      return RMW_RET_ERROR;
    }
  }
  // As with a DDS publisher without subscriber, the node goes on. An error here would end most nodes.
  rmw_ret_t dropped(const char* reason) {
    ++drops;
    const auto now = steady_ns();
    if (now - reported > 1'000'000'000) {
      log(true, "command on " + topic + " not sent (" + std::to_string(drops) + " so far): " + reason);
      reported = now;
    }
    return RMW_RET_OK;
  }

  const bool twist;
  const rosidl_message_type_support_t* const support;
  std::mutex mutex;
  Buffer buffer;
  uint64_t drops = 0;
  int64_t reported = 0;
  pqcf::Sender sender;
};

struct Command {
  int64_t made;
  std::vector<uint8_t> cdr;
  rmw_message_info_t info;
};

struct SecureSubscription {
  SecureSubscription(const rmw_node_t* node, const std::string& topic, const std::string& type,
                     const rosidl_message_type_support_t* ts, const rmw_qos_profile_t& qos)
      : twist(type == kTwist), support(ts),
        depth(qos.history == RMW_QOS_POLICY_HISTORY_KEEP_ALL ? 1000 : std::max<size_t>(qos.depth, 1)),
        name(topic), type_label(type), arrived(BASE(rmw_create_guard_condition)(node->context)) {
    if (!arrived) throw pqcf::Error("cannot create a guard condition");
    try {
      const auto config = pqcf::Config::load(config_path(), topic);
      if (config.listen.empty()) {
        throw pqcf::Error("this host only sends commands on " + topic + "; subscribe to it on the robot");
      }
      const std::string separator(1, '\0');
      const auto id = config.installation + separator + config.scope + separator + config.identity.first + separator + topic +
                      separator + type;
      const auto digest = pqcf::sha256({{id.data(), id.size()}});
      channel = config.listen + "/";
      for (size_t i = 0; i < 16; ++i) {
        channel += "0123456789abcdef"[digest[i] >> 4];
        channel += "0123456789abcdef"[digest[i] & 15];
      }
      ttl_ns = config.ttl_ms * 1'000'000LL;
      // Two that start at the same time: one gets the port, the other finds it a moment later.
      for (int attempt = 0; !attach(attempt == 20); ++attempt) std::this_thread::sleep_for(std::chrono::milliseconds(50));
    } catch (...) {
      (void)!BASE(rmw_destroy_guard_condition)(arrived);
      throw;
    }
    reader = std::thread([this] { read(); });
  }
  ~SecureSubscription() {
    stop = true;
    reader.join();
    (void)!BASE(rmw_destroy_guard_condition)(arrived);
  }

  bool ready() {
    std::lock_guard<std::mutex> lock(mutex);
    return !queue.empty();
  }
  // The reader is polling because the next command of a periodic stream is due.
  bool due() const { return steady_ns() < due_until.load(std::memory_order_acquire); }

  // A command must not be executed late because this node, or the process that receives for it, was busy or stopped.
  bool take(Command& out) {
    uint64_t late = 0;
    bool found = false;
    {
      std::lock_guard<std::mutex> lock(mutex);
      const auto oldest = fan_out::boot_ns() - ttl_ns;
      while (!queue.empty() && !found) {
        out = std::move(queue.front());
        queue.pop_front();
        found = out.made >= oldest;
        late += !found;
      }
    }
    if (late) {
      log(true, std::to_string(late) + " command(s) on " + name + " dropped: older than " + std::to_string(ttl_ns / 1'000'000) +
                    " ms when the node took them");
    }
    return found;
  }
  rmw_ret_t take(void* message, bool* taken, rmw_message_info_t* info) {
    Command command;
    *taken = false;
    if (!take(command)) return RMW_RET_OK;
    rmw_serialized_message_t raw = rmw_get_zero_initialized_serialized_message();
    raw.buffer = command.cdr.data();
    raw.buffer_length = raw.buffer_capacity = command.cdr.size();
    if (BASE(rmw_deserialize)(&raw, support, message) != RMW_RET_OK) {
      // An error here would end most nodes.
      rmw_reset_error();
      log(true, "command on " + name + " dropped: it is not a " + type_label);
      return RMW_RET_OK;
    }
    if (info) *info = command.info;
    *taken = true;
    return RMW_RET_OK;
  }
  rmw_ret_t take_serialized(rmw_serialized_message_t* message, bool* taken, rmw_message_info_t* info) {
    Command command;
    *taken = false;
    if (!take(command)) return RMW_RET_OK;
    if (message->buffer_capacity < command.cdr.size() &&
        rmw_serialized_message_resize(message, command.cdr.size()) != RMW_RET_OK) return RMW_RET_BAD_ALLOC;
    std::memcpy(message->buffer, command.cdr.data(), command.cdr.size());
    message->buffer_length = command.cdr.size();
    if (info) *info = command.info;
    *taken = true;
    return RMW_RET_OK;
  }
  void set_callback(rmw_event_callback_t f, const void* data) {
    std::lock_guard<std::mutex> lock(mutex);
    callback = f, callback_data = data;
    if (callback && !queue.empty()) callback(callback_data, queue.size());
  }
  rmw_guard_condition_t* signal() const { return arrived; }

 private:
  void read() {
    std::vector<uint8_t> payload(pqcf::kMaxPayload);
    const auto polling = [this] {
      const auto now = steady_ns();
      if (now >= due_until.exchange(now + 300'000, std::memory_order_acq_rel)) {
        (void)!BASE(rmw_trigger_guard_condition)(arrived);  // lets rmw_wait() start polling too
      }
    };
    while (!stop) {
      try {
        fan_out::Header header{};
        size_t len = 0;
        if (receiver) {
          server->serve();
          pqcf::Received received;
          if (!receiver->receive(payload.data(), twist ? kTwistSize : payload.size(), received, 100, polling)) continue;
          len = received.len;
          header.counter = received.counter;
          header.made = fan_out::boot_ns() - received.age_ns;
          const auto id = pqcf::sha256({{received.source.first.data(), received.source.first.size()},
                                        {"", 1},
                                        {received.source.second.data(), received.source.second.size()}});
          std::memcpy(header.source, id.data(), sizeof header.source);
        } else {
          const auto result = client ? client->receive(header, payload, len, 100) : fan_out::Client::kEnded;
          if (result == fan_out::Client::kEnded) {  // the process that received the commands is gone; take over
            client.reset();
            if (!attach(false)) std::this_thread::sleep_for(std::chrono::milliseconds(50));
          }
          if (result != fan_out::Client::kCommand) {
            const pid_t pid = client ? client->silent(1'000'000'000) : 0;
            if (pid && steady_ns() - warned > 5'000'000'000) {
              warned = steady_ns();
              log(true, "no command on " + name + " can arrive: process " + std::to_string(pid) +
                            ", which receives them for this host, does not respond. Continue or end it");
            }
            continue;
          }
        }
        if (twist && (len != kTwistSize || !finite_twist(payload.data()))) {
          log(true, "command dropped: not a finite Twist");
          continue;
        }
        push(payload.data(), len, header);
        if (server) server->send(header, payload.data(), len);
      } catch (const std::exception& exc) {
        log(true, std::string("command dropped: ") + exc.what());
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
      }
    }
  }
  // Join the process that receives the commands on this host, or become it.
  bool attach(bool last_try) {
    if ((client = fan_out::Client::connect(channel))) return true;
    try {
      receiver = std::make_unique<pqcf::Receiver>(pqcf::Config::load(config_path(), name), name, type_label, log);
      server = std::make_unique<fan_out::Server>(channel);
      if (!*server) log(true, "other nodes on this host cannot subscribe to " + name + ": its local address is taken");
      return true;
    } catch (const std::exception&) {
      if (last_try) throw;
      return false;
    }
  }
  void push(const uint8_t* data, size_t len, const fan_out::Header& header) {
    Command command;
    if (twist) command.cdr.assign(kCdrHeader, kCdrHeader + 4);
    command.cdr.insert(command.cdr.end(), data, data + len);
    command.info = rmw_get_zero_initialized_message_info();
    command.info.received_timestamp = wall_ns();
    command.info.source_timestamp = command.info.received_timestamp - (fan_out::boot_ns() - header.made);
    command.made = header.made;
    command.info.publication_sequence_number = header.counter;
    command.info.reception_sequence_number = RMW_MESSAGE_INFO_SEQUENCE_NUMBER_UNSUPPORTED;
    command.info.publisher_gid.implementation_identifier = BASE(rmw_get_implementation_identifier)();
    std::memcpy(command.info.publisher_gid.data, header.source,
                std::min(sizeof header.source, sizeof command.info.publisher_gid.data));
    std::lock_guard<std::mutex> lock(mutex);
    if (queue.size() >= depth) queue.pop_front();
    queue.push_back(std::move(command));
    (void)!BASE(rmw_trigger_guard_condition)(arrived);
    if (callback) callback(callback_data, 1);
  }

  const bool twist;
  const rosidl_message_type_support_t* const support;
  const size_t depth;
  std::mutex mutex;
  std::deque<Command> queue;
  rmw_event_callback_t callback = nullptr;
  const void* callback_data = nullptr;
  std::atomic<int64_t> due_until{0};
  std::atomic<bool> stop{false};
  const std::string name, type_label;
  std::string channel;
  int64_t ttl_ns = 0;
  int64_t warned = 0;
  // Either receiver and server, or client. Reader thread only, once it runs.
  std::unique_ptr<pqcf::Receiver> receiver;
  std::unique_ptr<fan_out::Server> server;
  std::optional<fan_out::Client> client;
  rmw_guard_condition_t* const arrived;
  std::thread reader;
};

template <typename T>
class Registry {
 public:
  std::shared_ptr<T> find(const void* handle) const {
    if (size_.load(std::memory_order_acquire) == 0) return nullptr;
    std::shared_lock<std::shared_mutex> lock(mutex_);
    const auto found = items_.find(handle);
    return found == items_.end() ? nullptr : found->second;
  }
  void add(const void* handle, std::shared_ptr<T> item) {
    std::unique_lock<std::shared_mutex> lock(mutex_);
    items_[handle] = std::move(item);
    size_ = items_.size();
  }
  void remove(const void* handle) {
    std::shared_ptr<T> last;  // outlives the lock, so that its destructor runs without it
    std::unique_lock<std::shared_mutex> lock(mutex_);
    const auto found = items_.find(handle);
    if (found == items_.end()) return;
    last = std::move(found->second);
    items_.erase(found);
    size_ = items_.size();
  }
  bool empty() const { return size_.load(std::memory_order_acquire) == 0; }

 private:
  mutable std::shared_mutex mutex_;
  std::unordered_map<const void*, std::shared_ptr<T>> items_;
  std::atomic<size_t> size_{0};
};
// Never destroyed: other threads may still use them while the process exits.
auto& publishers = *new Registry<SecurePublisher>;
auto& subscriptions = *new Registry<SecureSubscription>;
auto& waitables = *new Registry<SecureSubscription>;  // by rmw_subscription_t::data, which is what rmw_wait() gets

}  // namespace

extern "C" {

#define X(result, name, parameters, arguments) \
  RMW_PUBLIC result name parameters { return BASE(name) arguments; }
#include "forward.inc"
#undef X

RMW_PUBLIC const char* rmw_get_implementation_identifier(void) { return kName; }

RMW_PUBLIC rmw_ret_t rmw_init(const rmw_init_options_t* options, rmw_context_t* context) {
  if (options) {
    const auto& security = options->security_options;
    if (security.enforce_security != RMW_SECURITY_ENFORCEMENT_ENFORCE || !security.security_root_path) {
      RMW_SET_ERROR_MSG(
          "refusing to communicate without protection: ROS_SECURITY_ENABLE, ROS_SECURITY_STRATEGY and "
          "ROS_SECURITY_KEYSTORE are not set. Run \"pqc_fleet secure\" or \"pqc_fleet join\" once, then source the "
          "file it names");
      return RMW_RET_ERROR;
    }
  }
  return BASE(rmw_init)(options, context);
}

RMW_PUBLIC rmw_publisher_t* rmw_create_publisher(const rmw_node_t* node, const rosidl_message_type_support_t* type_support,
                                                 const char* topic_name, const rmw_qos_profile_t* qos,
                                                 const rmw_publisher_options_t* options) {
  std::shared_ptr<SecurePublisher> secure;
  try {
    if (type_support && topic_name) {
      const auto type = type_name(type_support);
      if (is_command(topic_name, type)) secure = std::make_shared<SecurePublisher>(topic_name, type, type_support);
    }
  } catch (const std::exception& exc) {
    log(true, std::string("publisher refused: ") + exc.what());  // rcl may replace the error message
    RMW_SET_ERROR_MSG_WITH_FORMAT_STRING("publisher refused: %s", exc.what());
    return nullptr;
  }
  auto* const publisher = BASE(rmw_create_publisher)(node, type_support, topic_name, qos, options);
  if (publisher && secure) {
    publisher->can_loan_messages = false;
    publishers.add(publisher, std::move(secure));
  }
  return publisher;
}

RMW_PUBLIC rmw_ret_t rmw_destroy_publisher(rmw_node_t* node, rmw_publisher_t* publisher) {
  publishers.remove(publisher);
  return BASE(rmw_destroy_publisher)(node, publisher);
}

RMW_PUBLIC rmw_ret_t rmw_publish(const rmw_publisher_t* publisher, const void* message, rmw_publisher_allocation_t* allocation) {
  if (const auto secure = publishers.find(publisher)) return secure->publish(message);
  return BASE(rmw_publish)(publisher, message, allocation);
}

RMW_PUBLIC rmw_ret_t rmw_publish_serialized_message(const rmw_publisher_t* publisher, const rmw_serialized_message_t* message,
                                                    rmw_publisher_allocation_t* allocation) {
  if (const auto secure = publishers.find(publisher)) {
    return message ? secure->publish_serialized(*message) : RMW_RET_INVALID_ARGUMENT;
  }
  return BASE(rmw_publish_serialized_message)(publisher, message, allocation);
}

RMW_PUBLIC rmw_subscription_t* rmw_create_subscription(const rmw_node_t* node, const rosidl_message_type_support_t* type_support,
                                                       const char* topic_name, const rmw_qos_profile_t* qos,
                                                       const rmw_subscription_options_t* options) {
  std::shared_ptr<SecureSubscription> secure;
  try {
    if (node && type_support && topic_name && qos) {
      const auto type = type_name(type_support);
      if (is_command(topic_name, type)) {
        secure = std::make_shared<SecureSubscription>(node, topic_name, type, type_support, *qos);
      }
    }
  } catch (const std::exception& exc) {
    log(true, std::string("subscription refused: ") + exc.what());  // rcl may replace the error message
    RMW_SET_ERROR_MSG_WITH_FORMAT_STRING("subscription refused: %s", exc.what());
    return nullptr;
  }
  auto* const subscription = BASE(rmw_create_subscription)(node, type_support, topic_name, qos, options);
  if (subscription && secure) {
    subscription->can_loan_messages = false;
    subscription->is_cft_enabled = false;
    waitables.add(subscription->data, secure);
    subscriptions.add(subscription, std::move(secure));
  }
  return subscription;
}

RMW_PUBLIC rmw_ret_t rmw_destroy_subscription(rmw_node_t* node, rmw_subscription_t* subscription) {
  if (subscription) waitables.remove(subscription->data);
  subscriptions.remove(subscription);
  return BASE(rmw_destroy_subscription)(node, subscription);
}

RMW_PUBLIC rmw_ret_t rmw_take(const rmw_subscription_t* subscription, void* message, bool* taken,
                              rmw_subscription_allocation_t* allocation) {
  if (const auto secure = subscriptions.find(subscription)) return secure->take(message, taken, nullptr);
  return BASE(rmw_take)(subscription, message, taken, allocation);
}

RMW_PUBLIC rmw_ret_t rmw_take_with_info(const rmw_subscription_t* subscription, void* message, bool* taken,
                                        rmw_message_info_t* info, rmw_subscription_allocation_t* allocation) {
  if (const auto secure = subscriptions.find(subscription)) return secure->take(message, taken, info);
  return BASE(rmw_take_with_info)(subscription, message, taken, info, allocation);
}

RMW_PUBLIC rmw_ret_t rmw_take_sequence(const rmw_subscription_t* subscription, size_t count, rmw_message_sequence_t* messages,
                                       rmw_message_info_sequence_t* infos, size_t* taken,
                                       rmw_subscription_allocation_t* allocation) {
  const auto secure = subscriptions.find(subscription);
  if (!secure) return BASE(rmw_take_sequence)(subscription, count, messages, infos, taken, allocation);
  if (!messages || !infos || !taken || count > messages->capacity || count > infos->capacity) return RMW_RET_INVALID_ARGUMENT;
  *taken = 0;
  bool more = true;
  while (more && *taken < count) {
    const auto result = secure->take(messages->data[*taken], &more, &infos->data[*taken]);
    if (result != RMW_RET_OK) return result;
    *taken += more;
  }
  messages->size = infos->size = *taken;
  return RMW_RET_OK;
}

RMW_PUBLIC rmw_ret_t rmw_take_serialized_message(const rmw_subscription_t* subscription, rmw_serialized_message_t* message,
                                                 bool* taken, rmw_subscription_allocation_t* allocation) {
  if (const auto secure = subscriptions.find(subscription)) return secure->take_serialized(message, taken, nullptr);
  return BASE(rmw_take_serialized_message)(subscription, message, taken, allocation);
}

RMW_PUBLIC rmw_ret_t rmw_take_serialized_message_with_info(const rmw_subscription_t* subscription,
                                                           rmw_serialized_message_t* message, bool* taken,
                                                           rmw_message_info_t* info,
                                                           rmw_subscription_allocation_t* allocation) {
  if (const auto secure = subscriptions.find(subscription)) return secure->take_serialized(message, taken, info);
  return BASE(rmw_take_serialized_message_with_info)(subscription, message, taken, info, allocation);
}

RMW_PUBLIC rmw_ret_t rmw_subscription_set_on_new_message_callback(rmw_subscription_t* subscription,
                                                                  rmw_event_callback_t callback, const void* user_data) {
  if (const auto secure = subscriptions.find(subscription)) {
    secure->set_callback(callback, user_data);
    return RMW_RET_OK;
  }
  return BASE(rmw_subscription_set_on_new_message_callback)(subscription, callback, user_data);
}

// Commands do not arrive through DDS, so it cannot tell whether one is overdue. A node that relies on it must not start.
RMW_PUBLIC rmw_ret_t rmw_subscription_event_init(rmw_event_t* event, const rmw_subscription_t* subscription,
                                                 rmw_event_type_t type) {
  if (type == RMW_EVENT_REQUESTED_DEADLINE_MISSED && subscriptions.find(subscription)) {
    RMW_SET_ERROR_MSG("no deadline events on command topics; use a timer in the node");
    return RMW_RET_UNSUPPORTED;
  }
  return BASE(rmw_subscription_event_init)(event, subscription, type);
}

RMW_PUBLIC rmw_ret_t rmw_publisher_event_init(rmw_event_t* event, const rmw_publisher_t* publisher, rmw_event_type_t type) {
  if (type == RMW_EVENT_OFFERED_DEADLINE_MISSED && publishers.find(publisher)) {
    RMW_SET_ERROR_MSG("no deadline events on command topics; use a timer in the node");
    return RMW_RET_UNSUPPORTED;
  }
  return BASE(rmw_publisher_event_init)(event, publisher, type);
}

RMW_PUBLIC rmw_ret_t rmw_subscription_set_content_filter(rmw_subscription_t* subscription,
                                                         const rmw_subscription_content_filter_options_t* options) {
  if (subscriptions.find(subscription)) return RMW_RET_UNSUPPORTED;
  return BASE(rmw_subscription_set_content_filter)(subscription, options);
}

RMW_PUBLIC rmw_ret_t rmw_wait(rmw_subscriptions_t* subs, rmw_guard_conditions_t* guards, rmw_services_t* services,
                              rmw_clients_t* clients, rmw_events_t* events, rmw_wait_set_t* wait_set, const rmw_time_t* timeout) {
  std::vector<std::pair<size_t, std::shared_ptr<SecureSubscription>>> secured;
  if (subs && !waitables.empty()) {
    for (size_t i = 0; i < subs->subscriber_count; ++i) {
      if (auto s = waitables.find(subs->subscribers[i])) secured.emplace_back(i, std::move(s));
    }
  }
  if (secured.empty()) return BASE(rmw_wait)(subs, guards, services, clients, events, wait_set, timeout);

  // The base RMW must not see the DDS subscriptions of command topics: it would report what arrives on them.
  std::vector<void*> plain, signals;
  std::vector<size_t> plain_index;
  for (size_t i = 0, next = 0; i < subs->subscriber_count; ++i) {
    if (next < secured.size() && secured[next].first == i) {
      ++next;
    } else {
      plain.push_back(subs->subscribers[i]);
      plain_index.push_back(i);
    }
  }
  const size_t own = guards ? guards->guard_condition_count : 0;
  if (own) signals.assign(guards->guard_conditions, guards->guard_conditions + own);
  for (const auto& s : secured) signals.push_back(s.second->signal()->data);

  const auto before = std::make_tuple(plain, signals);
  const auto copy = [](void** from, size_t count) { return std::vector<void*>(from, from + count); };
  const auto old_services = services ? copy(services->services, services->service_count) : std::vector<void*>{};
  const auto old_clients = clients ? copy(clients->clients, clients->client_count) : std::vector<void*>{};
  const auto old_events = events ? copy(events->events, events->event_count) : std::vector<void*>{};
  // The base RMW clears what is not ready, so everything is put back before it is asked again.
  const auto ask = [&](const rmw_time_t* limit) {
    std::tie(plain, signals) = before;
    if (services) std::copy(old_services.begin(), old_services.end(), services->services);
    if (clients) std::copy(old_clients.begin(), old_clients.end(), clients->clients);
    if (events) std::copy(old_events.begin(), old_events.end(), events->events);
    rmw_subscriptions_t s{plain.size(), plain.data()};
    rmw_guard_conditions_t g{signals.size(), signals.data()};
    return BASE(rmw_wait)(&s, &g, services, clients, events, wait_set, limit);
  };
  const auto arrived = [&] {
    return std::any_of(secured.begin(), secured.end(), [](const auto& s) { return s.second->ready(); });
  };
  const auto other_ready = [&] {
    const auto any = [](const void* const* begin, size_t count) {
      return std::any_of(begin, begin + count, [](const void* p) { return p != nullptr; });
    };
    return any(plain.data(), plain.size()) || any(signals.data(), own) ||
           (services && any(services->services, services->service_count)) ||
           (clients && any(clients->clients, clients->client_count)) || (events && any(events->events, events->event_count));
  };

  const rmw_time_t none{0, 0};
  const bool forever = !timeout || timeout->sec > 1'000'000'000;
  const int64_t end = forever ? INT64_MAX : steady_ns() + static_cast<int64_t>(timeout->sec * 1'000'000'000 + timeout->nsec);
  rmw_ret_t result = RMW_RET_TIMEOUT;
  while (true) {
    const int64_t left = forever ? 0 : std::max<int64_t>(end - steady_ns(), 0);
    const rmw_time_t rest{static_cast<uint64_t>(left / 1'000'000'000), static_cast<uint64_t>(left % 1'000'000'000)};
    result = ask(arrived() ? &none : forever ? nullptr : &rest);
    if (result != RMW_RET_OK && result != RMW_RET_TIMEOUT) return result;
    // A command is due: poll for it instead of paying for another wake-up, and look at the rest now and then.
    while (!arrived() && !other_ready() && steady_ns() < end &&
           std::any_of(secured.begin(), secured.end(), [](const auto& s) { return s.second->due(); })) {
      for (const int64_t until = steady_ns() + 50'000; steady_ns() < until && !arrived();) pause_cpu();
      if (arrived()) break;
      result = ask(&none);
      if (result != RMW_RET_OK && result != RMW_RET_TIMEOUT) return result;
    }
    if (arrived() || other_ready() || steady_ns() >= end) break;
  }

  const bool ready = arrived() || other_ready();
  std::fill(subs->subscribers, subs->subscribers + subs->subscriber_count, nullptr);
  for (size_t i = 0; i < plain.size(); ++i) subs->subscribers[plain_index[i]] = plain[i];
  for (const auto& s : secured) {
    if (s.second->ready()) subs->subscribers[s.first] = s.second.get();
  }
  if (own) std::copy(signals.begin(), signals.begin() + static_cast<ptrdiff_t>(own), guards->guard_conditions);
  return ready ? RMW_RET_OK : RMW_RET_TIMEOUT;
}

}  // extern "C"
