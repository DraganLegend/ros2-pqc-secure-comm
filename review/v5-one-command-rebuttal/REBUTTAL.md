# 反駁：一鍵安全工具 pqc_fleet（非作者審查）

- 對象：`claude/project-thread-498jl4` @ `8be59f4`（= `06ec393` + 2 行文件）。產品碼 `src/ros2_pqc_tool`、`src/rmw_pqc_cpp`、`src/ros2_pqc_fast/src/sender.cpp` 的 interface 選項。報告 `review/one-command/REPORT.md`，重現 §10。
- 另審 PR 5（`d932c41`，已合併 main，無非作者審查）。
- 標示：**PROVEN**／**NOT PROVEN**／**未執行**。安全分類器未中止本次任一步驟。

## 技術裁決

**可以合併為已審查的原型。** 範圍內的六項主張、延遲數字、後量子標示、失敗即關閉的行為都站得住，且 REPORT 對限制的揭露相當誠實。唯一的新發現是一項**未驗證的成員名冊外洩（op=bundle）**，它部分牴觸「外人看不到節點」的主張；屬低嚴重度（不洩漏私鑰、不取得控制、不能據以加入或偽造）。作者已於 `48bab1c` 修正，複驗通過（見 §0）。

---

## 0. 複驗 @ `48bab1c`（commit「Give the list of members to members only, and keep a revocation while serve is running」）— 兩項修正都成立

相對 `8be59f4` 僅改 `pairing.py`／`authority.py`／`host.py`／`cli.py`（+ `test_fleet.py` 新增一則測試）。

**修正 1：`op=bundle` 要求成員簽章 nonce（修我 §1 的名冊外洩）— PROVEN 修好**

- `pairing.py`：新增 `op=nonce` 回傳 `new_nonce(secret)` = `{monotonic_ns}.{HMAC(secret, made)}`，`secret` 為**每次 `serve` 隨機 32 bytes**；`op=bundle` 先 `check_nonce(secret, authority.member_nonce(request))` 才回傳。`check_nonce` 驗 HMAC 且 age ≤ `NONCE_SECONDS=30s`。
- `authority.member_nonce`：`unseal('update', blob)` 後要求 `signer_id(keys) in (member['signer'], member['previous'])`，否則 raise「only members of the fleet get the list of members」。`host.update_request(nonce)` = `seal('update', {name, nonce}, keys)`，以 `kind='update'` 做域分離。
- **獨立重現（實測，real `pqc_fleet` CLI → 攻擊 serve socket；`output/reverify_bundle.py`）**：

```
A {"op":"bundle"} (no nonce)      : REFUSED -> request not understood
B outsider key signs a fresh nonce: REFUSED -> only members of the fleet get the list of members
C forged/stale nonce string       : REFUSED -> the request is too old; try again
D real member fetch               : roster has robot_1 = True
```

我 §1 原始攻擊（無碼、無金鑰的 socket 取名冊）現已被擋；合法成員仍可取得。針對作者點名的四點：
- **nonce 跨伺服器重放**：BLOCKED — nonce 以**該次 serve 的隨機 secret** HMAC，B 伺服器 secret 不同即驗不過；`monotonic_ns` 同一行程內一致。
- **同一 serve 30 秒內重放**：可行但**無害** — 需重放某成員已簽的 request，重放者本就位於成員↔authority 之間（docstring 明載該路徑可讀未加密的回覆），且 bundle 僅為對成員公開的名冊；30 秒後過期（測試以 +31s monkeypatch 驗證）。
- **接受「上一把金鑰」是否過寬**：SOUND — 只用於**唯讀的名冊取得**（`member_nonce`），**不**放寬 `renew`（`renew` 仍只認現任金鑰）；且只認緊接的前一把；被撤銷的成員已從 state 移除，故現任與前一把都驗不過。
- **撤銷後的請求**：REFUSED（測試 `test_only_members_get_the_list_of_members` + 我獨立重現皆確認）。

**修正 2：`alone` 目錄鎖＋重讀 `fleet.json`（修 serve 執行中被撤銷又回寫的 TOCTOU）— PROVEN 修好**

- `authority.py` 新增 `alone` 裝飾器：對 authority 目錄 `flock(LOCK_EX)` 後 `self.load()`（重讀 `fleet.json`）才執行 admit／renew／member_nonce／revoke；`publish()` 在鎖內寫回。故不再把啟動時讀到的舊 state 覆蓋最新撤銷。`cli.py` 的 `serve`／`invite` 的 `changed` 改為 `lambda blob: Host(args.dir).apply(blob)`，每次重讀 `host.json`。
- 迴歸測試情境「serve 在撤銷前啟動，之後另一成員 renew 不得使 robot 復活」通過（`members == {'station'}`）。
- **作者點名的殘留競爭（`host.json` 本身未加鎖）— 已確認存在但無害**：`host.apply`→`install()` 把全部檔案寫進全新 `versions/<generation>`，再以**每行程獨立的暫存 symlink** `.current-<pid>` ＋ `os.replace` 原子換 `current`；`host.json` 以暫存檔＋`os.replace` 原子寫入。兩個 `host.apply` 在 authority 主機上同時跑，最壞只是撞到同一 `generation` 目錄→其一 `FileExistsError` 明確失敗，**不會半寫、不降級**（`current` 恆指向完整 enclave）。屬活性(liveness)小競爭，非安全缺陷；可選擇性加一把 `host.json` 鎖消除視窗。

**建置與測試**：含 ML-KEM 的 liboqs 映像 `colcon build --symlink-install` 後 `pytest src/ros2_pqc_tool/test/test_fleet.py` → **16/16 通過**（較 `8be59f4` 多新測試一則）。安全分類器未中止本次任一步驟。

**複驗裁決：兩項修正都成立，無新發現，可以合併。**

---

## 1. 新發現（未揭露）：op=bundle 未驗證即可取得整份成員名冊 — PROVEN（已於 `48bab1c` 修正，見 §0）

`src/ros2_pqc_tool/ros2_pqc_tool/pairing.py:93-94`：`serve()` 對 `op=bundle` 直接回傳 `authority.bundle()`，**不檢查配對碼、不要求任何金鑰**。`cli.py:196` 的 `--listen` 預設 `0.0.0.0`、`--port` 預設 47799。`serve`（`cli.py:68-71`，供他人 `update`／`renew`）**無碼、持續執行**；`invite`（預設 10 分鐘）期間同樣應答 `op=bundle`。

`authority.publish()`（`authority.py:191-195`）封進 bundle 的內容包含：fleet 名稱、版本、domain、DDS CA、CRL、governance，以及**每個成員的名稱、operator 角色、IP 位址、命令 topic→埠對應、公鑰與憑證**。

**重現（實測，`output/bundle_demo.py`）**：建立一個 fleet、admit 一台 robot 與一個 operator station、`serve`（無碼）、由一個**沒有配對碼**的 socket 送 `{"op":"bundle"}`：

```
UNAUTHENTICATED op=bundle SUCCEEDED, no code given.
fleet: fleet version: 3 domain: 0
  member=robot1 operator=False address=10.8.0.2 commands={'/robot1/cmd_vel': 47800}
  member=station operator=True address=10.8.0.9 commands={}
```

**影響**：任何能連到管理主機 47799 埠的人（serve 執行時，預設綁 0.0.0.0），不需配對碼即可列舉整個機群的成員名稱、IP、哪一台是 operator、以及控制命令的 topic 與 UDP 埠。bundle 全為公開材料且有 ML-DSA 簽章，**無法據以加入（admit 需配對碼）或偽造（host.apply 驗 pinned fleet_key）**，也不含私鑰；但這是未驗證的偵察資訊，可用於鎖定控制埠或 operator 主機。

**與主張的關係**：REPORT §1「沒有憑證的節點……也看不到節點」在 **DDS 探索層成立**（SROS2 discovery ENCRYPT，實測外人列不到節點），但在**配對/serve 的 TCP 埠不成立**。docs/one_command_zh.md:76 只說要開 TCP 47799 防火牆，未說它會把名冊交給任何人。

**建議**：`op=bundle` 要求配對碼或成員簽章；或 `serve`／`invite` 的 `--listen` 預設綁 VPN/fleet 介面而非 0.0.0.0；或至少在文件與 `check` 中揭露「serve 埠會對可連線者公開名冊」。

---

## 2. 配對協定 — 站得住（PROVEN，讀碼＋測試）

- 一次性碼 80 bits（`pairing.py:22-24`，base32 of 10 bytes），離線猜測不可行；**線上**猜測受 `MAX_WRONG=10`（`:104-105`）限制，超過即取消邀請。
- 雙向以碼的 HMAC-SHA256 認證（request 與 bundle，`:65,67,101,110`）；MITM 無碼無法偽造任一方向。
- 重放：join 成功後 `serve` 即返回（`:122-123`），邀請關閉；且 `admit` 檢查名稱唯一（`authority.py:125`）。重放被捕獲的 request 只會對**合法主機自己的公鑰**再發一張憑證，攻擊者拿不到對應私鑰，無法取得控制。
- 過期：`invite --minutes`（預設 10）到期即 `nobody joined in time`（`:81-82`）。
- `op=bundle`／`op=renew` 在傳輸層未認證，但 `renew` 由 `authority.renew` 以**成員現任金鑰的簽章**把關（見 §3）；`op=bundle` 的問題見 §1。
- 作者測試涵蓋錯誤碼、假管理主機；`test_fleet.py` 15/15 通過（我重建映像實跑）。

## 3. authority 角色與撤銷 — 站得住（PROVEN）

- `admit`（`authority.py:119-127`）：robot 能否成為 operator 由**邀請者的 `--operator`** 決定，機器人不能自稱 operator（`test_robot_cannot_become_operator`）。
- `renew`（`:129-140`）：需 `member['signer'] == signer_id(old_keys)`（現任金鑰簽名）、`outer['version'] == member['issued']`（擋舊 renewal 重放）、`request['operator'] == member['operator']`（擋 robot→operator 升級）。
- `revoke`（`:174-178`）：把成員自 `members` 移除並將序號加入 CRL；之後該名稱的 renew 因 `members.get(name)` 為 None 而被拒。
- `host.apply`（`host.py:110-124`）：驗 `signer_id(keys) == 已 pin 的 fleet_key`（`:115`，擋攻擊者自簽 bundle）、拒絕版本倒退（`:117`，故不能用舊 bundle 回退到撤銷之前）。

**撤銷對執行中節點的限制（作者已揭露，我確認）**：控制命令通道即時生效（trust_store.yaml 由 ros2_pqc_fast 即時重讀，`host.py:180` 註解；撤銷後對方 trust_store 不再含該金鑰）；但一般 DDS topic 的 CRL 在參與者建立時載入，**執行中的對等端要重啟節點才排除被撤銷者**。REPORT §7、§9 已明白寫出。

## 4. 加密範圍與失敗即關閉 — 站得住（PROVEN，讀碼＋測試）

- governance 對 topic `*` 設 data/metadata/discovery `ENCRYPT`、`enable_*_access_control`、`allow_unauthenticated_participants=false`（`authority.py:21-39`），`ROS_SECURITY_STRATEGY=Enforce`（`host.py:169`）→ 本機所有 topic/service/action 加密並強制。
- 未設定主機拒啟動不退明文：`secure_default.sh` 在未設定時仍設 `ENABLE=true, Enforce` 指向**不存在的 keystore** → DDS participant 建立失敗 → 節點不啟動。讀碼確認；對應 `test_fleet` 的未設定案例。
- `rmw.cpp`：無憑證→不通訊（非明文，`:3-4`）；命令型別（Twist 等）若非受保護 channel 且未在 dds_only → **拒絕**（`:145-150`）；無法判定型別→拒絕（`:142`）；命令資料只走簽章後的 fast 通道，DDS 同名 topic 僅供工具顯示、收到的內容不遞送（`:7`）。
- `fan_out.hpp`：本機分送以 `SO_PEERCRED` 同 uid 把關（`:40-44,76,103`）；同 uid 程序本可讀私鑰，故不新增信任——符合其載明的威脅模型（註解 `:1-3`）。

## 5. 後量子標示 — 正確、未過度宣稱（PROVEN）

`check.py` 的 `coverage()`（`:112-123`）誠實標示：一般 topic「DDS Security: ECDSA P-256, AES-GCM — **no**」、命令 topic「ML-DSA-44, ML-KEM-768 — yes」、跨主機 vpn「depends on the VPN: check its key exchange」、classical「no: can be recorded now and decrypted later」。REPORT §2 一致。**SROS2 未被寫成後量子**。註：`is_vpn`（`host.py:41-47`）只看介面型別，「說不出它的演算法」，故 `vpn` 模式不保證 PQC——這點 check/REPORT 都已載明。

## 6. 延遲 — 與 REPORT §6 逐格相符（PROVEN）

由 `review/one-command/latency-raw.tar.xz`（量測版 `4d372c3`，其後兩個 C++ 路徑未變）自寫腳本重算（numpy 線性＋nearest-rank，`output/lat_recompute.py`），per-round 差值＋t 分布 95% 區間：

| 差值（µs） | p50 | p95 | p99 |
|---|---|---|---|
| 無保護 → SROS2 | +280 [+243, +318] | +366 [+263, +468] | **+542 [+218, +867]** |
| SROS2 → 經 rmw_pqc_cpp | +6 [-34, +46] | -32 [-146, +83] | -160 [-462, +142] |
| 無保護 → 控制命令 | -231 [-314, -147] | -301 [-412, -190] | -102 [-367, +163] |

全部所有條件、所有輪次 **loss=0、筆數齊全**。裁決與 REPORT 一致：一般 topic 啟用變慢 PROVEN；p99 +0.54 ms 且整段區間 < 5 ms PROVEN；多一層 rmw_pqc_cpp NOT PROVEN（跨 0）；控制命令 p50/p95 比無保護快 PROVEN、p99 NOT PROVEN（跨 0）。**對照公平**：同一 publish→callback 起訖點、同機、交替、10,000×5、同 `Twist`。REPORT §6 的 PROVEN／NOT PROVEN 措辭沒有過寬。

## 7. PR 5（d932c41）— 無回歸

PR 5 把 `claude/project-thread-oycu3v` 併入 main。我先前審查的 `425ac16` 是 `d932c41` 的祖先（`git merge-base --is-ancestor` 確認），其 `ros2_pqc_fast` 證據鏈、IPsec、量測已於 v4 報告判為站得住。PR 5 相對我已審版本的增量只有 `env-hooks/plain_topics.sh`（未啟用 SROS2 時把未保護 topic 預設留在本機的保守預設）＋ `test_environment.py` ＋文件，讀碼無安全回歸。

## 8. 其他已確認的限制（作者多已揭露）

- `check` 只看得到「檢查當時正在執行」且 **FastDDS 可探索**的節點；其他 DDS 廠商或慢啟動的明文節點可能漏報（REPORT §7 已說只看執行中節點，廠商限制為補充）。
- 控制命令無連線時丟棄、publish 仍回報成功，靠馬達端逾時（REPORT §9）。
- action/service 下的命令與自訂命令型別無逐筆簽章、無 PQC，只靠 SROS2（REPORT §9）。
- `ROS_SECURITY_ENABLE` 若被外部預設為 false 會靜默關閉保護；由 `check` 事後找出（REPORT §9，opt-out 有載明）。
- 撤銷對一般 topic 需重啟；VPN 非必為 PQC；大訊息/跨主機/實機/arm64 等 **未執行**（REPORT §6、§9）。

---

## 重現檔案
- `output/bundle_demo.py`：未驗證 op=bundle 取得名冊（§1）。
- `output/lat_recompute.py`：延遲差值獨立重算（§6）。用法：`tar xJf review/one-command/latency-raw.tar.xz -C d && python3 lat_recompute.py d`。
- 建置與測試：含 ML-KEM 的 liboqs 映像 `colcon build --packages-up-to ros2_pqc_tool rmw_pqc_cpp` 後 `pytest src/ros2_pqc_tool/test/test_fleet.py`（15/15）。
