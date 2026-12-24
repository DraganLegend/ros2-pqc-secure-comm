#!/usr/bin/env bash
# 容器內執行。
source /opt/ros/humble/setup.bash; source /ros2_ws/install/setup.bash
P=/ros2_ws/src/ros2_pqc_fast; mkdir -p /tmp/w/x; cd /tmp/w
sed 's/^void OneTimeKeys::sign(/void OneTimeKeys::sign_original(/' $P/src/one_time.cpp > one_time_hooked.cpp
# 只在編譯用的複本宣告 sign_original
mkdir -p src include; cp -r $P/include/. include/; cp $P/src/*.hpp $P/src/*.cpp src/
sed -i 's/^  void sign(uint32_t q/  void sign_original(uint32_t q, const OneTimeMessage\& message, const Table* table, uint8_t* signature) const;\n&/' src/one_time.hpp
cp /t/*.cpp /t/stall.c x/; mv one_time_hooked.cpp x/
F="-w -std=c++17 -O2 -g -Iinclude -Isrc -Ix -pthread"; L="$(ls /ros2_ws/install/ros2_pqc_fast/lib/libros2_pqc_fast.so)"
YL="$(find /opt/ros/humble /usr/lib -name 'libyaml-cpp.so' | head -1)"
probe() { g++ $F $2 -o $1 x/harness_sender.cpp x/hook_one_time.cpp src/crypto.cpp src/config.cpp src/ring.cpp src/receiver.cpp -lcrypto -loqs "$YL" -lrt || exit 1; }
probe probe "" & g++ $F -o robot x/robot.cpp "$L" -Wl,-rpath,"$(dirname "$L")" -lcrypto & gcc -shared -fPIC -O2 -o stall.so x/stall.c -ldl -lcrypto & wait
S="python3 -m ros2_pqc_fast.setup_cli --dir"
world() {  # world <名稱> <連接埠> <shared_memory>
  rm -f /tmp/$1.log; $S $1/r init --source-id robot_1 --scope /robot_1 >/dev/null; $S $1/r channel /cmd_vel --listen 127.0.0.1:$2 >/dev/null
  $S $1/c init --source-id commander_1 --scope /robot_1 >/dev/null; $S $1/c channel /cmd_vel --to robot_1 --address 127.0.0.1:$2 >/dev/null
  $S $1/r trust --source-id commander_1 --public-key $1/c/identity-1.pub >/dev/null; $S $1/c trust --source-id robot_1 --public-key $1/r/identity-1.pub >/dev/null
  python3 - $1 $3 <<'P'
import sys, yaml
p = f'{sys.argv[1]}/r/fast.yaml'; c = yaml.safe_load(open(p))
c['channels']['/cmd_vel'].update(shared_memory=sys.argv[2] == '1', audit_log=f'/tmp/{sys.argv[1]}.log')
open(p, 'w').write(yaml.safe_dump(c))
P
}
count() { grep -oE '接收端執行 [0-9]+' $1 | grep -oE '[0-9]+$'; }
vector() { world v 7000 1; ./probe vector v/c/fast.yaml | python3 /t/vector.py; }
reuse() { for m in 0 1; do world u$m 701$m $m; ./robot u$m/r/fast.yaml 34 > u$m.txt & sleep .5; ./probe reuse u$m/c/fast.yaml 9 | sed "s/^/[共享記憶體=$m] /" & done; wait; cat u?.txt; }
sameid() { world i 7020 1; ./robot i/r/fast.yaml 4 >/dev/null & sleep .5; ./probe sameid i/c/fast.yaml; wait; }
drop_evidence() { for m in 0 1; do world d$m 703$m $m; ./robot d$m/r/fast.yaml 18 > d$m.txt 2>&1 & sleep .5; ./probe drop_evidence d$m/c/fast.yaml 30; wait; echo "U3 惡意操作端先送錯誤稽核簽章再送命令，共享記憶體=$m"; grep 接收端執行 d$m.txt; python3 /t/evidence.py /tmp/d$m.log $(count d$m.txt); done; }
revoke() { world k 7040 1; ./robot k/r/fast.yaml 6 0 200 2500 > k.txt & sleep .5; ./probe steady k/c/fast.yaml 4 & 
  while ! grep -q 暫停 k.txt; do sleep .01; done; echo 'trusted_keys: []' > $(grep -rl trusted_keys k/r | head -1); wait; echo "U4 誠實操作端，撤銷金鑰時應用程式正在處理一筆命令"; cat k.txt; python3 /t/evidence.py /tmp/k.log $(count k.txt); }
revoke_long() { sed 's/ 6 0 200 2500 / 14 0 200 9000 /; s/probe steady k\/c\/fast.yaml 4/probe steady k\/c\/fast.yaml 4/' <<<"$(declare -f revoke)" > rl.sh; . ./rl.sh; revoke; }
key_flood() { for a in 0 1; do world f$a 705$a 1; ./robot f$a/r/fast.yaml 14 > f$a.txt & sleep .5; ./probe key_flood f$a/c/fast.yaml $a; wait; echo "U5 執行後公布 1100 批金鑰，再公布假的第 1 批=$a"; cat f$a.txt; python3 /t/evidence.py /tmp/f$a.log $(count f$a.txt) f$a/c/identity-1.pub; done; }
overlap() { for a in 0 1; do world o$a 705$((a+5)) 1; ./robot o$a/r/fast.yaml 9 > o$a.txt & sleep .5; ./probe overlap o$a/c/fast.yaml $a; wait; echo "U8 重疊的金鑰批次，同起點=$a"; cat o$a.txt; python3 /t/evidence.py /tmp/o$a.log $(count o$a.txt) o$a/c/identity-1.pub; done; }
robot_san() { for z in thread address,undefined; do g++ $F -fsanitize=$z -o robot_san x/robot.cpp src/one_time.cpp src/sender.cpp src/crypto.cpp src/config.cpp src/ring.cpp src/receiver.cpp -lcrypto -loqs "$YL" -lrt || exit 1; mkdir -p keep; cp robot keep/; cp robot_san robot
  echo "接收端以 $z 建置"; TSAN_OPTIONS=exitcode=0 drop_evidence 2>&1 | tee -a san.txt | grep -E "U3|執行|惡意"; cat d?.txt | grep -E "SUMMARY|runtime error" | sort | uniq -c; cp keep/robot robot; done; }
rate() { for w in 0 1 2; do for f in 1000 5000 20000 0; do world r$w$f 7060 1; ./robot r$w$f/r/fast.yaml 5.5 > r.txt & sleep .3; ./probe rate r$w$f/c/fast.yaml $f 3 $w; wait; done; done; }
stall() { world s 7070 1; LD_PRELOAD=$PWD/stall.so ./robot s/r/fast.yaml 9 > s.txt & sleep .5; ./probe steady s/c/fast.yaml 7 & sleep .5; for i in 1 2 3 4 5 6; do touch /tmp/stall; sleep .9; done; wait; echo "U6 驗證期間停頓 800 ms，ttl_ms 500"; cat s.txt; }
flood() { world g 7080 1; ./robot g/r/fast.yaml 9 > g.txt & sleep .5; python3 - <<'P' &
import os, socket, time
time.sleep(1.5); s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(('127.0.0.1', 7080)); n = 0; end = time.time() + 5
f = bytes([9, 2, 0, 0]) + os.urandom(1400)
while time.time() < end:
    s.send(f); n += 1
print(f'  攻擊者送出 {n} 個偽造的金鑰封包（{n / 5:.0f}/s）')
P
  ./probe rate g/c/fast.yaml 1000 7; wait; echo "U7 不知道任何金鑰的人灌送 kKeys"; cat g.txt; }
existing() { cd /tmp; timeout 280 python3 -m pytest -q --no-header -p no:cacheprovider $P/test 2>&1 | tail -6; }
robot_tsan() { gcc -fPIC -g -fsanitize=thread -c /t/clockwait.c -o cw.o; g++ $F -fsanitize=thread -o robot x/robot.cpp src/one_time.cpp src/sender.cpp src/crypto.cpp src/config.cpp src/ring.cpp src/receiver.cpp cw.o -lcrypto -loqs "$YL" -lrt || exit 1
  export TSAN_OPTIONS=exitcode=0; drop_evidence 2>&1 | grep -E "U3|執行|惡意"; cat d?.txt | grep SUMMARY | cut -c1-170 | sort | uniq -c; cat d?.txt | grep -A45 "WARNING: Thr" | cut -c1-150 | head -100; }
tsan() { gcc -g -fsanitize=thread -c /t/clockwait.c -o cw.o; probe probe_tsan "-fsanitize=thread cw.o"; world t 7090 1; ./robot t/r/fast.yaml 14 >/dev/null & sleep .5; TSAN_OPTIONS="exitcode=0" ./probe_tsan reuse t/c/fast.yaml 3 > t.txt 2>&1; wait; grep -E "U1|成功" t.txt; echo "ThreadSanitizer 報告 $(grep -c 'WARNING: ThreadSanitizer' t.txt) 件"; grep -A12 'WARNING: ThreadSanitizer' t.txt | grep -E "WARNING|#[0-3] .*pqcf" | sort | uniq -c | sort -rn | head -20; }
start() { for i in 1 2 3 4 5 6; do world q$i $((7100+i)) 1; ./robot q$i/r/fast.yaml 3 >/dev/null & sleep .5; ./probe rate q$i/c/fast.yaml 1000 2; wait; done; }
tsan_known() { cat > k.cpp <<'K'
#include <condition_variable>
#include <mutex>
#include <thread>
#include <chrono>
int main() {  // 完全正確的程式
  std::mutex m; std::condition_variable c; bool stop = false;
  std::thread a([&] { std::unique_lock<std::mutex> l(m); while (!stop) c.wait_for(l, std::chrono::milliseconds(20)); });
  for (int i = 0; i < 20; ++i) { std::this_thread::sleep_for(std::chrono::milliseconds(5)); std::lock_guard<std::mutex> l(m); }
  { std::lock_guard<std::mutex> l(m); stop = true; } a.join();
}
K
g++ -std=c++17 -g -fsanitize=thread k.cpp -o k -pthread && TSAN_OPTIONS=exitcode=0 ./k 2>&1 | grep WARNING | sort | uniq -c; }
tsan_stack() { probe probe_tsan "-fsanitize=thread"; world t 7090 1; ./robot t/r/fast.yaml 14 >/dev/null & sleep .5; TSAN_OPTIONS="exitcode=0" ./probe_tsan reuse t/c/fast.yaml 3 > t.txt 2>&1; wait; grep -A22 'WARNING: ThreadSanitizer' t.txt | cut -c1-190 | head -75; nm -D probe_tsan | grep -E 'cond_(clock|timed)wait'; }
for x in "$@"; do $x; done
