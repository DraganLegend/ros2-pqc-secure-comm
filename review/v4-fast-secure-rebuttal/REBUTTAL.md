# 反駁：加速版新架構的證據鏈與 IPsec（非作者複核）

- 對象分支：`claude/project-thread-oycu3v` @ `5c3482b`（"Fix findings of the independent review of per-command signatures"）。
- 複核者分支：`claude/project-thread-xh905u`。
- 範圍：(1) `evidence.py` 是否會接受不該接受的證據；(2) `ipsec_setup.sh` 身分驗證與混合後量子握手是否生效；(3) strongSwan 停止／重啟／換鑰時是否送明文；(4) 測試是否足夠；(5) 由原始數據獨立重算量測。一次性金鑰的簽發與接收不在本範圍（歸 TTL 串）。
- 標示：**PROVEN**／**NOT PROVEN**／**未執行**。每項附檔案行號與重現方式。
- 安全指示遵守：作者的 subagent 審查曾被安全分類器停下未執行；本複核未遇到分類器中止，所有步驟皆親自執行；凡環境無法實跑者一律標「未執行」，未以其他方式繞過。

## 裁決摘要

本複核範圍內 **5c3482b 沒有需要再改程式的項目**。先前在 0977b86 發現的 IPsec IPv6 缺口，作者已於本版修正並通過 GitHub Actions 實測。證據鏈在獨立對抗性測試下站得住。

---

## 1. evidence.py —— PROVEN，無法推翻偽造

`src/ros2_pqc_fast/ros2_pqc_fast/evidence.py`（5c3482b 與 0977b86 相同，`git diff 0977b86..5c3482b -- .../evidence.py` 為空）。它是第三方離線審計器，只用 commander 的公鑰驗證 receiver 寫下的稽核紀錄：

```
python3 -m ros2_pqc_fast.evidence audit.jsonl commander-identity-1.pub
```

兩種稽核 line 模式：
- **leaves 模式**（evidence.py:45,60-61）：`proofs` 為每筆命令 `sha256(header+payload)` 的葉，`verify_audit` 以單一 ML-DSA-44 批次簽章涵蓋。
- **one-time 模式**（evidence.py:44-48,58-59）：批次簽章 5 秒未到達時出現；`proofs` 為 LM-OTS 一次性公鑰串，每筆命令以 `recover()`（RFC 8554 algorithm 4b，SHA-256/192，evidence.py:18-36）由其 `one_time_signature` 還原公鑰候選，須等於批次簽章所涵蓋、對應 `index = counter - first`（evidence.py:54-56）的那把公鑰。

綁定鏈（為何無法偽造）：命令被接受，需要一個對 `header+payload`、以 `q = counter` 為前綴（evidence.py:23）的有效 LM-OTS 簽章，還原出的公鑰等於 ML-DSA-44 身分金鑰在該槽所簽的公鑰。`identifier` 綁定 `transcript`（session，evidence.py:50），批次訊息涵蓋 `context+transcript+w+first+proofs`（evidence.py:47）。

### 1.1 作者測試重跑（PROVEN）

重現（本機 Docker）：
1. review 映像的 liboqs 以 `-DOQS_MINIMAL_BUILD="SIG_ml_dsa_44"` 建置（`Dockerfile:26`），**無 ML-KEM**，`crypto.cpp:149` 用到 `OQS_KEM_ml_kem_768_encaps` 會編譯失敗。對策：由 `ros2-pqc-review:humble` 跑容器（須 `--network host` 才連得到 proxy），重建 liboqs 0.14.0 加 `KEM_ml_kem_768`，commit 為 `ros2-pqc-fast:humble`。
2. `colcon build --packages-select ros2_pqc_fast`，`pytest test/test_one_time.py test/test_channel.py`。

結果：**69 passed in 204.52s**（含 RFC 9858 向量測試、10–30% 遺失壓力測試、與兩個新測試）。

### 1.2 獨立 tamper 探測（PROVEN）

自寫腳本 `output/tamper_probe2.py`（不依賴作者測試），由真實 session 產生稽核紀錄後，對 leaves 與 one-time 兩模式各試：

| 攻擊 | 結果 |
|---|---|
| 竄改 payload | 拒：`command N was not signed` |
| 翻 one_time_signature 位元 | 拒：`command N was not signed` |
| 翻 leaf 雜湊位元 | 拒：`batch signature is wrong` |
| 界內改 counter（位移到相鄰已簽槽） | 拒（one-time 因 `recover` 用 `q=counter` 綁定而簽章不符；leaves 因界限/葉不符） |
| 跨 session 把 line2 的紀錄拼進 line1 | 拒 |
| naive LM-OTS 偽造（改 payload、沿用簽章） | 還原公鑰不等於已簽公鑰，拒 |

**forgery FAILs = NONE**（兩模式皆然）。

### 1.3 完整性／順序性限制（觀察，非偽造）

- `check_log`（evidence.py:68-74）的雜湊鏈能偵測中段被改、移除或重排，但**偵測不到尾端截斷**（丟掉最後一行或最後一筆紀錄）。實測：丟最後一行仍通過。
- 離線審計器不會對同一 counter 去重：持有者可把同一筆已簽命令在 log 內重複列出。

兩者都只讓紀錄「持有者」**隱藏或重複**命令，**無法新增或竄改任何一筆命令**，與該檔 docstring「證明所列每筆由金鑰持有者所簽」的範圍一致。作者已於 `docs/fast_channel_zh.md:30` 明文揭露斷電／強制終止會遺失最後數秒紀錄。判定：在其聲稱範圍內成立，不構成可推翻之缺陷。

---

## 2. 獨立審查者的 per-command 簽章修正 —— 真修正，強化證據完整性

`git diff 0977b86..5c3482b` 於 `sender.cpp`、`receiver.cpp`、`test_channel.py`。皆在本範圍內，判定為真修正、不削弱任何保證：

- **sender budget**（`sender.cpp` 新增 `budget`、`refresh_budget()`，第 85-120、141、531 行附近）：`send()` 的共享記憶體快速路徑原本可能在「一次性金鑰已用完／葉已滿」時仍把命令留在 mailbox 並回報成功，造成命令被接受卻從未簽章/入證據。修正後 `send()` 僅在 `budget>0`（transmit 真的會收下）時才回報成功。新測試 `test_send_reports_success_only_for_commands_it_sends` 以 spin 連送 30000 筆直到金鑰用完，驗證回報成功數 < 送出數、且下一筆成功命令的 counter == 回報數+1（無缺口）。
- **receiver delivered/filed**（`receiver.cpp:84-87,300-306,366,749-754`）：原本 session 可能在 worker 把已交付命令寫入稽核前就關閉並寫檔，導致「已交付但無證據」。修正以 `delivered`/`filed` 兩個計數（seq_cst 原子，StoreLoad 雙旗同步正確）保證 session 關閉前每筆已交付命令都已入檔。新測試 `test_command_executed_just_before_the_session_closes_is_provable`：交付一筆後撤銷金鑰觸發關閉，仍斷言稽核含該筆。
- **固定不重疊金鑰批次範圍**（`receiver.cpp:619-623`）：`batch.first % kKeyBatch != 1` 或與既有批次 `first` 重複即拋錯——保證「每筆命令恰由一個批次背書」，消除重疊範圍造成的對應歧義。10–30% 遺失壓力測試仍通過，未因重傳而誤殺 session。

未見新 bug。

---

## 3. IPsec —— 站得住；IPv6 缺口已於本版修正並實測

檔案：`review/fast-secure/ipsec_setup.sh`、`tunnel_check.sh`。

- **身分驗證**：`auth=pubkey` 雙向、複合憑證 `mldsa65+ed25519`、pinned certs + id 檢查。
- **後量子握手不可降級**：IKE `aes256gcm16-prfsha384-x25519-ke1_mlkem768`、ESP `...-esn`，單一 proposal（註解「沒有其他選項，不能降級」）。`mode=transport`。
- **無 SA 不送明文**：`ipsec_setup.sh:57-61` 由腳本（非 charon）加入 `action block` policy。我在獨立 netns 實測：僅手動裝上該 `0.0.0.0/0 action block` policy（未跑 charon）即可擋下 IPv4 egress ping，確認此機制**獨立於 charon**，crash 與 graceful stop 皆有效（IPv4）。
- **IPv6 缺口（先前於 0977b86 發現，本版已修）**：0977b86 的 block policy 只有 `0.0.0.0/0`、無 `::/0`，`docs/architecture_zh.md:23` 宣稱「丟棄所有未經 IPsec 的 IP 封包」為 IPv4-only 之過度宣稱。5c3482b 已修為 `for all in 0.0.0.0/0 ::/0`（雙向，`ipsec_setup.sh:59-61`），`tunnel_check.sh` 擷取改為 `ip or ip6` 並於 charon 停止後 ping IPv6。

### 實測核對（GitHub Actions，PROVEN）

GHA `tunnel-bench.yml` run **51532545942** @ `5c3482b`（success，07:05Z）紀錄：

```
wire:  497 packets, not ESP or IKE: 497, identity names in clear: 2   # 無隧道對照：身分名外洩
ipsec: 629 packets, not ESP or IKE: 0,   identity names in clear: 0   # 經 IPsec：零明文、零身分外洩
peer policies left without charon: 0
down: plaintext packets on the link: 0                                 # charon 停+flush SA 後（擷取含 ip6、已 ping IPv6）零明文
```

判定：身分驗證、不可降級 PQC 握手、無 SA 擋明文（含 IPv6）皆成立。`wire` 對照證明沒有第 2 層時身分名確實外洩，隧道有其必要。

### 未執行（誠實標示）

- 本機容器無 strongSwan 6.2.0，且核心停用 IPv6（無法 add inet6），故未親自實跑 charon/ESP、graceful stop、rekey 窗口、IPv6-passes。以 config 靜態審查＋上述 GHA run 判定。
- rekey 為 make-before-break（IKE 1h／ESP 20m），未獨立壓低時間實測。

---

## 4. 測試是否足夠 —— 足夠（本範圍）

`test/` 僅 `test_channel.py`（49 個函式，參數化展開共 69）與 `test_one_time.py`（RFC 9858 向量）。涵蓋：竄改／重放／過期／冒充（送收端）／跨機器人／撤銷／金鑰輪替／rekey／稽核鏈結與完整性／洪水／封包遺失／本版兩個新邊界。對證據鏈與每筆簽章路徑而言足夠；對抗性 tamper 另由本複核的獨立腳本補強。

---

## 5. 量測 —— 待重算（NOT YET）

作者因獨立審查者的程式修正中止了正式量測，將在修正複驗後重跑。量測倍率與遺失的獨立重算待其提供新 commit、raw 位置與分析命令後進行（方法已讀：`measure.py`／`analyze.py`，publish→callback、每輪順序反轉、nearest-rank 百分位、倍率為 per-round `reference/fast` 比值的幾何平均＋t 分布 95% 區間、loss=負延遲行數、50 倍=幾何平均 95% 下限≥50）。屆時自寫腳本重算，不沿用 `analyze.py`。

---

## 重現檔案

- `output/tamper_probe2.py`：獨立 tamper 探測（兩模式）。
- `output/build_liboqs.sh`：在 review 映像上重建含 `KEM_ml_kem_768` 的 liboqs。
- 映像：`ros2-pqc-review:humble` 跑容器重建 liboqs 後 `docker commit ros2-pqc-fast:humble`；`colcon build` + `pytest`。
