// 引入產品的 one_time.cpp，只把 sign() 改名後包一層，記錄每把金鑰簽過的內容。
#include <map>
#include <mutex>
#include <set>
#include <string>
#include <cstring>
#include "one_time_hooked.cpp"
struct SignLog { std::mutex m; std::map<std::pair<std::string, uint32_t>, std::set<std::string>> seen; uint64_t n = 0, prepared = 0, stale = 0; };
SignLog& sign_log() { static auto* log = new SignLog; return *log; }
namespace pqcf {
void OneTimeKeys::sign(uint32_t q, const OneTimeMessage& message, const Table* table, uint8_t* signature) const {
  sign_original(q, message, table, signature);
  if (id_ == id_for(Hash{})) return;  // 預演用的拋棄式金鑰
  const auto digest = sha256({{message.head, message.head_len}, {message.body, message.body_len}});
  // 以實際用到的祕密辨認金鑰：第 0 條鏈的起點。預備表若來自別的 session，會記在那把金鑰上。
  uint8_t own[kN], used[kN];
  start(q, 0, own);
  const bool prepared = table && table->q == q && !table->nodes.empty();
  std::memcpy(used, prepared ? table->nodes.data() : own, kN);
  auto& l = sign_log();
  std::lock_guard<std::mutex> lock(l.m);
  ++l.n;
  l.prepared += prepared;
  l.stale += std::memcmp(own, used, kN) != 0;
  l.seen[{std::string(reinterpret_cast<char*>(used), kN), q}].insert(std::string(reinterpret_cast<const char*>(digest.data()), 32));
}
}
