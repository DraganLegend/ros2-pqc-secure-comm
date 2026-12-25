#include "ros2_pqc_fast/config.hpp"

#include <sys/stat.h>

#include <cstdlib>
#include <ctime>
#include <filesystem>
#include <limits>
#include <fstream>
#include <set>

#include <yaml-cpp/yaml.h>

namespace pqcf {
namespace fs = std::filesystem;
namespace {

Bytes read_file(const fs::path& path, size_t expected) {
  std::ifstream file(path, std::ios::binary);
  Bytes data{std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()};
  if (!file || data.size() != expected) {
    throw Error("key file " + path.string() + " is missing or does not have " + std::to_string(expected) + " bytes");
  }
  return data;
}

// Whoever can write these files decides which keys are trusted.
void only_owner_writes(const fs::path& path) {
  struct stat info {};
  if (stat(path.c_str(), &info) == 0 && (info.st_mode & 022) != 0) {
    throw Error(path.string() + " must not be writable by group or others");
  }
}

fs::path resolve(const fs::path& base, const std::string& name) {
  if (name.empty()) throw Error("empty path in " + base.string());
  const fs::path path(name);
  return path.is_absolute() ? path : base / path;
}

// yaml-cpp silently accepts repeated keys; a second entry must not win unnoticed.
void only_fields(const YAML::Node& node, const std::set<std::string>& allowed, const std::string& where) {
  if (!node.IsMap()) throw Error(where + " must be a mapping");
  std::set<std::string> seen;
  for (const auto& item : node) {
    const auto name = item.first.as<std::string>();
    if (!allowed.count(name)) throw Error(where + " has unknown field " + name);
    if (!seen.insert(name).second) throw Error(where + " repeats field " + name);
  }
}

std::string text(const YAML::Node& node, const std::string& name, const std::string& where) {
  if (!node[name] || !node[name].IsScalar() || node[name].Scalar().empty()) throw Error(where + " needs " + name);
  const auto value = node[name].Scalar();
  if (value.size() > 255) throw Error(where + ": " + name + " is too long");
  return value;
}

std::string version_of(const std::string& path) {
  struct stat info {};
  if (stat(path.c_str(), &info) != 0) return "";
  return std::to_string(info.st_ino) + ":" + std::to_string(info.st_size) + ":" + std::to_string(info.st_mtim.tv_sec) +
         "." + std::to_string(info.st_mtim.tv_nsec) + ":" + std::to_string(info.st_ctim.tv_sec) + "." +
         std::to_string(info.st_ctim.tv_nsec);
}

uint32_t number(const YAML::Node& node, uint32_t fallback, uint32_t low, uint32_t high, const std::string& name) {
  if (!node) return fallback;
  const auto value = node.as<int64_t>();
  if (value < low || value > high) throw Error(name + " is out of range");
  return static_cast<uint32_t>(value);
}

}  // namespace

TrustStore::TrustStore(std::string path) : path_(std::move(path)) { reload_if_changed(); }

bool TrustStore::reload_if_changed() {
  auto version = version_of(path_);
  // A key file that was replaced or removed counts as a change too.
  for (const auto& file : key_files_) version += "|" + version_of(file);
  if (!version.empty() && version == version_) {
    const int64_t now = std::time(nullptr);
    bool expired = false;
    for (auto it = keys_.begin(); it != keys_.end();) {
      const bool ends = now >= it->second.not_after;
      expired |= ends;
      it = ends ? keys_.erase(it) : std::next(it);
    }
    return expired;
  }
  const bool had_keys = !keys_.empty();
  key_files_.clear();
  keys_.clear();
  version_.clear();
  error_.clear();
  try {
    version = version_of(path_);
    parse();
    for (const auto& file : key_files_) version += "|" + version_of(file);
    version_ = version;
  } catch (const std::exception& exc) {
    keys_.clear();
    error_ = std::string("no key is trusted: ") + exc.what();
  }
  return had_keys || !keys_.empty();
}

void TrustStore::parse() {
  only_owner_writes(path_);
  const auto root = YAML::LoadFile(path_);
  only_fields(root, {"trusted_keys"}, "trust store");
  const auto entries = root["trusted_keys"];
  if (!entries || !entries.IsSequence()) throw Error("trust store needs a trusted_keys list");
  std::set<PeerId> seen;
  for (const auto& entry : entries) {
    only_fields(entry, {"source_id", "key_id", "sig_scheme", "public_key_path", "enabled", "not_after", "commands"},
                "trust store entry");
    const PeerId id{text(entry, "source_id", "trust store entry"), text(entry, "key_id", "trust store entry")};
    const std::string where = "trust store entry (" + id.first + ", " + id.second + ")";
    if (!seen.insert(id).second) throw Error(where + " is defined more than once");
    const auto scheme = text(entry, "sig_scheme", where);
    if (scheme != "ML_DSA_44" && scheme != "ML-DSA-44" && scheme != "1") throw Error(where + ": unsupported sig_scheme");
    const auto enabled = entry["enabled"] ? entry["enabled"].Scalar() : "false";
    if (enabled != "true" && enabled != "false") throw Error(where + ": enabled must be true or false");
    if (enabled == "false") continue;
    const auto file = resolve(fs::path(path_).parent_path(), text(entry, "public_key_path", where));
    only_owner_writes(file);
    key_files_.push_back(file.string());
    Entry item{read_file(file, kSigPublic), std::numeric_limits<int64_t>::max(), true};
    if (entry["not_after"]) item.not_after = entry["not_after"].as<int64_t>();
    if (entry["commands"]) item.commands = entry["commands"].as<bool>();
    if (std::time(nullptr) < item.not_after) keys_[id] = std::move(item);
  }
}

Bytes TrustStore::find(const PeerId& id) const {
  const auto found = keys_.find(id);
  return found == keys_.end() ? Bytes{} : found->second.key;
}

Bytes TrustStore::find_commander(const PeerId& id) const {
  const auto found = keys_.find(id);
  return found == keys_.end() || !found->second.commands ? Bytes{} : found->second.key;
}

Config Config::load(const std::string& requested, const std::string& topic) {
  std::string path = requested;
  if (path.empty()) {
    const char* env = std::getenv("ROS2_PQC_CONFIG");
    path = env && *env ? env : "/etc/ros2_pqc/fast.yaml";
  }
  try {
    if (!fs::is_regular_file(path)) throw Error("file does not exist");
    only_owner_writes(path);
    const auto base = fs::absolute(path).parent_path();
    const auto root = YAML::LoadFile(path);
    only_fields(root, {"identity", "trust_store", "scope", "channels"}, "configuration");
    const auto identity = root["identity"];
    if (!identity) throw Error("configuration needs identity");
    only_fields(identity, {"source_id", "key_id", "private_key"}, "identity");

    Config out;
    out.identity = {text(identity, "source_id", "identity"), text(identity, "key_id", "identity")};
    const auto key_path = resolve(base, text(identity, "private_key", "identity"));
    struct stat info {};
    if (stat(key_path.c_str(), &info) == 0 && (info.st_mode & 077) != 0) {
      throw Error("private key " + key_path.string() + " must not be accessible by group or others");
    }
    out.private_key = read_file(key_path, kSigSecret);
    if (stat(fs::canonical(key_path).parent_path().c_str(), &info) == 0) {
      out.installation = std::to_string(info.st_dev) + ":" + std::to_string(info.st_ino);
    }
    out.trust_store = resolve(base, text(root, "trust_store", "configuration")).string();
    out.scope = text(root, "scope", "configuration");

    const auto channels = root["channels"];
    if (!channels || !channels.IsMap() || !channels[topic]) throw Error("no channel is configured for " + topic);
    std::set<std::string> topics;
    for (const auto& item : channels) {
      if (!topics.insert(item.first.as<std::string>()).second) throw Error("channels repeats " + item.first.Scalar());
    }
    const auto ch = channels[topic];
    only_fields(ch,
                {"receiver_id", "address", "interface", "listen", "ttl_ms", "wait", "spin_budget", "shared_memory", "rekey_s",
                 "audit_period_ms", "audit_log", "audit_max_mb"},
                "channel " + topic);
    if (ch["receiver_id"]) out.receiver_id = text(ch, "receiver_id", topic);
    if (ch["address"]) out.address = text(ch, "address", topic);
    if (ch["interface"]) out.interface = text(ch, "interface", topic);
    if (ch["listen"]) out.listen = text(ch, "listen", topic);
    out.ttl_ms = number(ch["ttl_ms"], out.ttl_ms, 1, 60000, "ttl_ms");
    out.rekey_s = number(ch["rekey_s"], out.rekey_s, 1, 120, "rekey_s");
    out.audit_period_ms = number(ch["audit_period_ms"], out.audit_period_ms, 10, 2000, "audit_period_ms");
    out.audit_max_mb = number(ch["audit_max_mb"], out.audit_max_mb, 0, 1'000'000, "audit_max_mb");
    if (ch["audit_log"]) out.audit_log = resolve(base, text(ch, "audit_log", topic)).string();
    if (ch["shared_memory"]) out.shared_memory = ch["shared_memory"].as<bool>();
    if (ch["spin_budget"]) out.spin_budget = ch["spin_budget"].as<double>();
    if (!(out.spin_budget >= 0.0 && out.spin_budget <= 1.0)) throw Error("spin_budget must be between 0 and 1");
    const auto wait = ch["wait"] ? ch["wait"].Scalar() : "predict";
    if (wait == "block") out.wait = Wait::kBlock;
    else if (wait == "predict") out.wait = Wait::kPredict;
    else if (wait == "spin") out.wait = Wait::kSpin;
    else throw Error("wait must be block, predict or spin");
    return out;
  } catch (const std::exception& exc) {
    // There is deliberately no unprotected mode to fall back to.
    throw Error("secure channel is not configured (" + path + "): " + exc.what());
  }
}

}  // namespace pqcf
