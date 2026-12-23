# Trust store 與金鑰 安全審查報告

- 範圍：trust store 的載入、解析、錯誤處理、預設值；`(source_id, key_id, sig_scheme, topic)` 綁定；未知／重複／停用／撤銷／格式錯誤的金鑰；檔案權限與路徑；私鑰產生與儲存；金鑰輪替；以及 signer／verifier 的信任邊界。
- 不改產品程式碼。本報告只新增於 `review/trust-store/`。
- 基準 commit：`b15ff2d`（repo 最後一個產品 commit，2026-05-02）。審查分支由環境分支 `claude/project-thread-wj9zgh`（`d9d8b23`）取得。
- 審查環境：ROS 2 Humble（jammy 容器）+ liboqs 0.14.0 + liboqs-python。重建方式見 `review/env/README.md`。所有測試金鑰皆於執行時產生，未 commit。
- 重現：`review/trust-store/run.sh`（主機執行，需先跑 `review/env/setup.sh`）。約 15 秒。腳本對每個案例印出 `observed=`（實際行為）與本報告所載的預期行為；全數一致時印出 `ALL OBSERVATIONS MATCH THE REPORT` 並以 0 結束。**`MATCH` 只表示「行為與本報告描述一致」，不表示該行為安全。**

## 名詞與判定

- **PROVEN**：在本環境以可重現腳本實際觀察到。
- **NOT PROVEN**：有程式碼依據、但未（或無法）在本環境證實關鍵前提。
- **未執行**：未嘗試。
- 嚴重度為在**設計前提成立時**的影響評估，非 CVSS。本系統多數保護為應用層，威脅模型（`docs/threat_model_en.md`）已宣告多項 non-goal；下方逐項對照是「實作缺陷」或「文件已/未說明的設計邊界」。

---

## 關鍵檔案

- `src/ros2_pqc_crypto/ros2_pqc_crypto/key_store.py`：`TrustStore`、`load_key_bytes`、`_parse_sig_scheme`、`_resolve_relative_path`
- `src/ros2_pqc_crypto/ros2_pqc_crypto/generate_demo_keys.py`：私鑰／公鑰／trust_store 產生
- `src/ros2_pqc_crypto/ros2_pqc_crypto/oqs_backend.py`：`OqsMlDsa44Backend.verify`
- `src/ros2_pqc_verifier/ros2_pqc_verifier/verifier_node.py`：驗證順序、trust 查詢、每則訊息重讀公鑰
- `src/ros2_pqc_signer/ros2_pqc_signer/signer_node.py`：對 `/cmd_vel/raw` 無差別簽章
- `src/keys/trust/trust_store.yaml`、`Dockerfile`、`.gitignore`

---

## 發現摘要

| 編號 | 標題 | 嚴重度 | 判定 |
|---|---|---|---|
| TS-01 | `enabled` 以 `bool()` 解析，字串「false／no／disabled／revoked」等反而使金鑰保持啟用 | 中 | PROVEN |
| TS-02 | 重複 `(source_id, key_id)` 靜默後者覆蓋；`revoked`／`not_after` 等欄位被忽略 | 中 | PROVEN |
| TS-03 | 公鑰檔長度不受檢查；在未固定版本的 liboqs-python 舊 wrapper 下，截斷公鑰可被無私鑰者偽造驗證通過 | 高（前提依賴建置時的 wrapper 版本） | 部分 PROVEN（見內文） |
| TS-04 | trust store 無執行期重載／撤銷；改檔或執行期換參數都不生效，需重啟節點 | 中 | PROVEN |
| TS-05 | 對 trust store／公鑰／私鑰的檔案權限不做任何檢查，0777 仍接受且無警告 | 低 | PROVEN |
| TS-06 | 私鑰先以 umask 預設權限寫入、再 `chmod(0o600)`，中間存在可被其他使用者讀取的窗口 | 中 | PROVEN |
| TS-07 | `--overwrite` 只重寫 trust store；為不同 `source_id` 產生金鑰會留下孤兒公鑰檔，且舊 trust store 全被取代 | 低 | PROVEN |
| TS-08 | 換鑰後新 signer 由 `sequence=0` 起算，落入 replay window 而被判 `RESULT_REPLAY` | 中（可用性） | PROVEN |
| TS-09 | signer 對 `/cmd_vel/raw` 的任何發布者無差別簽章（信任邊界） | 設計邊界 | PROVEN |
| TS-10 | `/cmd_vel/verified` 無保護，任何節點可直接發布繞過驗證 | 設計邊界（文件未明說） | PROVEN |
| TS-11 | `public_key_path` 接受絕對路徑與 `../`，可指向 store 目錄外 | 低（資訊） | PROVEN |
| TS-12 | `.gitignore` 的金鑰規則只涵蓋固定路徑，非預設 keys-dir、子目錄備份、`.bak` 私鑰不被忽略 | 中 | PROVEN |

已檢查但未發現問題的項目列於最後一節。

---

## TS-01　`enabled` 型別處理：停用語意脆弱

**檔案**：`key_store.py:55` `enabled = bool(entry.get('enabled', False))`

**前提**：部署者以 YAML 編輯 trust store；預期寫入某種「假值」即可停用金鑰。

**影響**：`enabled` 只有在 YAML 解析為 `False`／`null`／`0` 等原生假值時才停用。任何非空字串（`"false"`、`'no'`、`"0"`、`disabled`、`revoked`、`n`）或非空序列（`[false]`）都是 Python 真值，金鑰**維持啟用**。操作者若以為「寫個 false 字樣就關掉了」會得到相反結果。這是一個靜默的 fail-open：停用意圖被忽略，且無任何警告。

**嚴重度**：中。需要部署者誤寫 store，但停用金鑰正是撤銷流程最常走的路徑，誤寫的後果是「以為撤銷、其實仍可驗證通過」。

**重現**：`repro_store.py` 之 `## TS-01`；節點層 `repro_nodes.py quoted_false` 以 `enabled: 'false'` 的 store 啟動真實 verifier，正常金鑰訊息得到 `RESULT_OK` 並發布 `/cmd_vel/verified`。實際輸出（節錄）：

```
MATCH    enabled: "false"        observed='TRUSTED'
MATCH    enabled: disabled       observed='TRUSTED'
MATCH    enabled: revoked        observed='TRUSTED'
MATCH    enabled: [false]        observed='TRUSTED'
（節點層）TS-01 store 寫 enabled: 'false'，驗章節點   observed=('OK', 1)
```

對照（正確停用）：`enabled: false`／`no`／`off`／`0`／`null`／缺漏 → `NOT_TRUSTED`，節點判 `RESULT_KEY_NOT_TRUSTED`。

**什麼證據能推翻**：若產品於載入時對 `enabled` 僅接受嚴格布林、否則報錯或告警，則此發現不成立。目前 `key_store.py:55` 直接 `bool()`，無此檢查。或若部署文件明定「enabled 必須是 YAML 布林、任何其他寫法視為啟用」，則降為文件化邊界——目前 `docs/` 與 README 皆未說明 `enabled` 的型別規則。

---

## TS-02　重複項目與未知欄位：靜默覆蓋、無撤銷語意

**檔案**：`key_store.py:46-66`（以 `keys[(source_id, key_id)] = ...` 建 dict）、`get_public_key` `key_store.py:70-80`

**前提**：trust store 由人或工具編輯，可能含重複 id 或嘗試以額外欄位表達撤銷/到期。

**影響**：
1. 同一 `(source_id, key_id)` 出現多筆時，**後者靜默覆蓋前者**，不報錯也不告警。因此「先 enabled、後 disabled」→ 停用；「先 disabled、後 enabled」→ 啟用；兩筆不同公鑰 → 後者的公鑰生效。合併或自動產生 store 時，順序決定結果，易出現難以察覺的錯誤。
2. `revoked: true`、`not_after: <date>` 等欄位**完全被忽略**：解析只讀 `source_id`、`key_id`、`sig_scheme`、`public_key_path`、`enabled`。沒有撤銷清單、沒有到期檢查。撤銷唯一的機制是把 `enabled` 設為假值或刪除該筆（並重啟，見 TS-04）。

**嚴重度**：中。無到期/撤銷欄位本身屬文件已宣告的 non-goal（`threat_model` 列「dynamic key rotation」為 non-goal）；但「寫了 revoked: true 卻仍驗證通過且無警告」是會誤導操作者的 fail-open 行為。

**重現**：`repro_store.py` 之 `## TS-02`：

```
MATCH    同 id 兩筆：先 disabled、後 enabled   observed='TRUSTED'
MATCH    同 id 兩筆不同公鑰：後者生效          observed='TRUSTED(pk2)'
MATCH    revoked: true 被忽略                 observed='TRUSTED'
MATCH    not_after 過期日被忽略               observed='TRUSTED'
```

**什麼證據能推翻**：若產品對重複 id 報錯、或對未知欄位告警、或實作 `not_after`/`revoked`，此發現不成立。程式碼中均無。

---

## TS-03　公鑰檔長度不檢查；舊版 wrapper 下可被無私鑰偽造

這是最需要小心區分前提的一項。

**檔案**：`key_store.py:70-80`（`get_public_key` 回傳 `load_key_bytes(entry.public_key_path)`，不檢查長度）、`oqs_backend.py:31-33`（`verify` 直接把公鑰傳給 liboqs-python）。

**前提**：攻擊者能讓 verifier 讀到一個「不完整／被攻擊者選定」的公鑰檔（例如 TS-12 的金鑰外洩後被替換、或部署流程把公鑰檔截斷/清空），且**沒有**對應私鑰。

**關鍵相依**：ML-DSA-44 的公鑰是 `rho || t1`。若 `t1 = 0`（公鑰為 `rho` 後補零，或整支為 0），依 FIPS 204 可只用公開資訊造出一組會被該公鑰接受的 secret key（`s1=s2=t0=0`），據以對任意訊息產生「有效」簽章——**完全不需要真正的簽署私鑰**。能否成功，取決於 verify 前是否檢查公鑰長度：

- **liboqs-python 現行版本（本環境實測為 0.17.1-dev，含 `_check_length`，2026-10-28 引入）**：`verify` 對長度不符的公鑰丟 `ValueError`。verifier 的 `except` 捕捉後回報 `RESULT_INTERNAL_ERROR`，**拒絕**，不發布 `/cmd_vel/verified`。→ 此前提下**不可利用**。
  - 節點層實測（`empty_pub`）：公鑰檔 0 bytes、無私鑰的偽造訊息 → `('INTERNAL_ERROR', 0)`，reason：`Public key length must be 1312 bytes, got 0 bytes`。
- **專案最後一個 commit 當時（2026-05-02）的 liboqs-python 預設分支**：當時尚無 `_check_length`。`ctypes.create_string_buffer(public_key, length)` 會把短公鑰**靜默補零**到 1312 bytes，於是 `rho=0` 的公鑰讓無私鑰的偽造簽章**驗證通過**。
  - 元件層（`store_old_wrapper`，以當日 wrapper 原始碼）：0-byte 與「前 32 bytes」兩種公鑰檔，偽造簽章 `verify → True`。
  - 節點層（`empty_pub_old_wrapper`，整個 verifier 跑在舊 wrapper 上）：0-byte 公鑰檔、無私鑰的偽造指令 → `('OK', 1)`，`/cmd_vel/verified` **被發布**。

**判定**：
- 「現行 liboqs-python 下可利用」：**NOT PROVEN**（實測為被拒）。
- 「舊 wrapper 下可被無私鑰偽造驗證通過」：**PROVEN**（元件層與節點層皆重現）。
- 「repo 依 `Dockerfile` 原樣建置出的實際映像可利用」：**NOT PROVEN**，但風險真實存在，理由見下。

**為何這是對 repo 的發現而非純環境問題**：`Dockerfile:34` 以 `git clone --depth 1 https://github.com/open-quantum-safe/liboqs-python.git` 取用，**未固定版本**。liboqs（`Dockerfile:5` `LIBOQS_VERSION=0.14.0`）有固定、liboqs-python 沒有。因此同一份 Dockerfile 在不同日期建置會得到不同的 wrapper，而安全性（是否檢查公鑰長度）正好在這段期間改變。產品自身在 `key_store.get_public_key` 不檢查公鑰長度，把這道防線完全託付給外部未固定版本的相依，是實作上的脆弱點。

**嚴重度**：高（在前提成立、且建置落在無 `_check_length` 的 wrapper 版本時）。能以公開資訊偽造「受信任來源」的指令並通過驗證，直接違反 authenticity 與 integrity 兩項保護目標。

**建議方向（不在本階段實作）**：在 `get_public_key` 回傳前，依 `sig_scheme` 檢查公鑰長度（ML-DSA-44 應為 1312 bytes）；並在 `Dockerfile` 固定 liboqs-python 版本。

**什麼證據能推翻**：若 repo 的部署一律使用含 `_check_length` 的 liboqs-python（例如改為固定版本到 2026-10-28 之後），且永不回退，則「可利用」僅存在於舊建置。但「產品本身不檢查公鑰長度、且相依未固定版本」這個實作事實不因此消失。

---

## TS-04　無執行期重載與撤銷：改 store 需重啟

**檔案**：`verifier_node.py:54-55`（`TrustStore.from_file` 只在建構時呼叫一次）。

**前提**：運行中的 verifier，部署者想撤銷或更換金鑰。

**影響**：trust store 於節點啟動時讀入記憶體後**不再重讀**。執行中把 `enabled` 改 false、清空 `trusted_keys`、甚至刪檔，對已在跑的 verifier 都**不生效**；被撤銷的金鑰持續驗證通過，直到節點重啟。即使透過 ROS 參數在執行期更改 `trust_store_path`（本環境以 `SetParameters` 實測回報 `successful=true`），verifier 也不會重新載入——參數只在建構時讀取。重啟後才會套用新的 store。此外 verifier 日誌對金鑰內容/變更**無任何記錄**，撤銷是否生效無法從節點觀察。

**嚴重度**：中。「動態金鑰輪替」是文件宣告的 non-goal，故不算違反承諾；但「參數設定回報成功卻無實際效果」會誤導操作者，屬實作層面的誤導。

**重現**：`repro_nodes.py revoke` 與 `perm_and_param`：

```
TS-04 enabled 改為 false 3 秒後，未重啟        observed=('OK', 1)
TS-04 移除全部項目，未重啟                     observed=('OK', 1)
TS-04 重啟後                                   observed=('KEY_NOT_TRUSTED', 0)
TS-04 執行中 set trust_store_path 回報          observed=True
TS-04 set 之後舊金鑰                           observed=('OK', 1)
TS-04 verifier 日誌是否提到金鑰變更             observed=False
```

**什麼證據能推翻**：若 verifier 有檔案監看或參數回呼會重載 store，此發現不成立；程式碼中無。

---

## TS-05　不檢查金鑰與 store 的檔案權限

**檔案**：`load_key_bytes` `key_store.py:13-17`、`TrustStore.from_file` `key_store.py:33-41`。

**前提**：私鑰、公鑰、trust store 檔案權限過寬（例如 0777）。

**影響**：載入時只檢查「是不是普通檔案」，不檢查權限或擁有者。全域可寫的 trust store 或私鑰會被照常接受，節點不發任何 WARN/ERROR。全域可寫的 trust store 意味著任何本機使用者可改信任清單（加上自己的公鑰）；全域可讀的私鑰見 TS-06。

**嚴重度**：低（屬 host hardening，`threat_model` 已把「host compromise 後的私鑰竊取」列為 non-goal）。列為實作觀察：相較於 ssh 等工具會對過寬權限的金鑰拒絕或告警，此處完全沉默。

**重現**：`repro_nodes.py perm_and_param`：trust store/公鑰/私鑰全 0777，正常訊息仍 `('OK', 1)`，兩節點日誌不含 WARN/ERROR/perm 字樣。

---

## TS-06　私鑰產生的權限窗口競爭

**檔案**：`generate_demo_keys.py:41-43`
```
private_key_path.write_bytes(private_key)   # 以 umask 預設權限建檔（常見為 0644）
private_key_path.chmod(0o600)               # 之後才收斂權限
```

**前提**：在多使用者主機上以 `pqc_generate_demo_keys` 產生金鑰，`signer/` 目錄對其他使用者可進入（本測試為 0755）。

**影響**：`write_bytes` 以當前 umask 建立檔案（典型 0644，全域可讀），**完整 2560-byte 私鑰已寫入**之後，才呼叫 `chmod(0o600)`。兩步之間存在一段窗口，期間其他本機使用者可讀到完整私鑰。此外 `signer/`、`trust/` 目錄以 `mkdir(..., exist_ok=True)` 建立，未設限制權限，沿用 umask。

**嚴重度**：中。需要同主機上的非特權使用者；一旦取得私鑰即可冒充 signer（簽出任意受信任指令）。相較 TS-05 純屬 hardening，這是產品程式碼自身製造的 TOCTOU 窗口。

**重現**：`repro_store.py` 之 `## TS-06`。先以 `Path.chmod` spy 證明 chmod 當下檔案已是 2560 bytes、建檔權限 0o644、目標 0o600；再 fork 一個 `nobody`（uid 65534）子行程，於產生金鑰的同時反覆嘗試開檔讀取。多次執行皆有命中（例：`38/200`、`174/200`，次數隨排程變動；>0 即證明窗口可被利用）：

```
chmod 前的 (mode, size) 與目標 mode   observed=[('0o644', 2560, '0o600')]
nobody 取得完整私鑰次數: 174/200（次數隨排程變動）
nobody 至少一次讀到完整私鑰            observed=True
```

**建議方向**：以 `os.open(path, O_WRONLY|O_CREAT|O_EXCL, 0o600)` 建檔，或先 `os.umask(0o077)`，使私鑰自始即為 0600。

**什麼證據能推翻**：若 `signer/` 目錄對其他使用者不可進入（0700），其他使用者無法 open 該路徑，窗口無法利用——但這依賴部署環境，非產品保證。

---

## TS-07　`--overwrite` 的孤兒公鑰與整份取代

**檔案**：`generate_demo_keys.py:21-56`

**前提**：以同一 `--keys-dir` 為不同 `source_id`/`key_id` 多次產生金鑰。

**影響**：
1. 公鑰檔名固定為 `demo_source_mldsa44_pub.key`（`generate_demo_keys.py:25`），與 `source_id` 無關。為 `robot_c` 產生會覆蓋先前 `demo_source` 的同名公鑰檔（但新 trust store 的 `public_key_path` 仍指向同一檔名，故指向的是最新內容）。
2. 每次都把整個 `trust_store.yaml` **重寫為只含這一筆**。無法用這支工具累積多把金鑰；先前的 `trusted_keys` 全數消失。想要多來源 trust store 必須手動編輯（回到 TS-01/TS-02 的脆弱面）。
3. 不加 `--overwrite` 時，只要三個目標檔之一已存在就 `FileExistsError`。repo 已附帶 `src/keys/trust/trust_store.yaml`，故在預設 `src/keys` 下首次執行就會因該檔存在而失敗，與教學「首次照抄即可」的心智模型不符。

**嚴重度**：低。屬 demo 工具的易用性/正確性，非直接的驗證繞過。

**重現**：`repro_store.py` 之 `## TS-07`。

---

## TS-08　金鑰輪替造成 sequence 回退、被判 REPLAY

**檔案**：`verifier_node.py:141`（replay 檢查以 `(source_id, key_id, sequence)`）、`signer_node.py:46`（`self._sequence = 0` 每次啟動歸零）、`replay_window.py`。

**前提**：沿用同一 `key_id` 換發新金鑰（或單純重啟 signer），新 signer 從 `sequence=0` 起算，而 verifier 仍持有同一 `(source_id, key_id)` 的舊 replay 狀態（highest_sequence 已高）。

**影響**：新 signer 送出的低 sequence 落在 verifier 已見過的窗口下緣，被判 `RESULT_REPLAY` 而拒絕，直到 sequence 追過舊的高水位。表現為換鑰或重啟後「合法指令被當成重放」的可用性缺口。replay 狀態綁在 `key_id` 上，換公鑰但沿用 `key_id` 時尤其明顯。

**嚴重度**：中（可用性，非驗證繞過）。

**重現**：`repro_nodes.py swap`：原金鑰送 `sequence=100` → `OK`；換新私鑰後送 `sequence=0` → `REPLAY`；送 `sequence=101` → `OK`。

---

## TS-09／TS-10　信任邊界（對照威脅模型）

這是協調討論串特別點名的線索，逐一與 `docs/threat_model_en.md` 對照。

**TS-09　signer 對 `/cmd_vel/raw` 無差別簽章**
`signer_node.py:65-71` 訂閱 `/cmd_vel/raw`，對收到的**任何** `Twist` 一律簽章並發布到 `/cmd_vel/signed`，不檢查發布者身分（ROS 2 預設 DDS 無存取控制）。因此任何能發布 `/cmd_vel/raw` 的節點，都能讓 signer 用受信任私鑰替它的指令背書。
- **對照威脅模型**：這是**已說明的設計邊界**。架構文件把保護範圍界定在 `/cmd_vel/raw → /cmd_vel/verified`，`raw` 本身即「未受保護的輸入」。non-goal 明列「denial of service」「DDS discovery metadata」，且 security note 要求正式環境另行使用 DDS-Security/網路隔離。→ 實作與文件一致，非缺陷；但值得在部署指引強調：signer 的上游必須另行管控，否則簽章只證明「某個能連到 raw 的節點送過此指令」，不證明指令合法。
- **判定**：PROVEN（`oracle`：任意節點發布 `/cmd_vel/raw` → signer 簽出 → verifier `OK` → `/cmd_vel/verified` 收到該指令）。

**TS-10　`/cmd_vel/verified` 可被直接發布，繞過驗證**
`verifier_node.py:79` 以普通 topic 發布 `/cmd_vel/verified`，`verified_cmd_echo`（`verified_cmd_echo.py:21`）以普通訂閱接收。任何節點都能**直接**對 `/cmd_vel/verified` 發布 `Twist`，下游會當成「已驗證指令」接受，完全不經 signer/verifier，也不產生 `VerificationEvent`。
- **對照威脅模型**：`message_spec` 寫「Only RESULT_OK publishes /cmd_vel/verified」，描述的是 verifier 的行為，**未**聲明 `/cmd_vel/verified` 只會有 verifier 一個發布者，也未要求下游驗證來源。威脅模型把 attacker capability 定在「發布偽造的 SignedTwist」（即攻擊 `/cmd_vel/signed`），**未涵蓋**「直接攻擊輸出 topic」。因此這是**文件未明說的設計邊界**：整套 PQC 驗證可被一個對 `/cmd_vel/verified` 的直接發布旁路，而文件沒有提醒下游消費者這一點。
- **判定**：PROVEN（`oracle`：直接對 `/cmd_vel/verified` 發布 `Twist`，`verified_cmd_echo` 收到並印出，且**未**新增任何 `verify_event`）。
- **嚴重度**：設計邊界。在 DDS 無存取控制的預設下，保護鏈的強度等同其最弱一環——輸出 topic。建議在威脅模型明確記載「`/cmd_vel/verified` 的真實性依賴 DDS 層存取控制，應用層不保護輸出 topic」，否則讀者容易誤以為「收到 `/cmd_vel/verified` == 已通過 PQC 驗證」。

---

## TS-11　`public_key_path` 路徑解析

**檔案**：`_resolve_relative_path` `key_store.py:91-99`。

**前提**：trust store 內容。

**影響**：`public_key_path` 為絕對路徑時原樣採用；相對路徑以 store 所在目錄為基準 `resolve()`，`../` 可逃出該目錄指向檔案系統任何位置。trust store 是受信任設定檔，能寫它的人本就能決定信任哪把公鑰，故此非權限提升；僅記錄為「公鑰檔不必與 store 同目錄，且無路徑限制」。公鑰檔不存在時，`from_file` 成功、延遲到 `get_public_key` 才因 `load_key_bytes` 丟 `KeyStoreError`——該例外在 verifier 中被捕捉為 `RESULT_INTERNAL_ERROR`（拒絕）。

**嚴重度**：低（資訊）。

**重現**：`repro_store.py` 之 `## 路徑`。

---

## TS-12　`.gitignore` 金鑰規則僅涵蓋固定路徑

**檔案**：`.gitignore:40-47`。

**前提**：開發者依教學或自訂路徑產生 demo 金鑰。

**影響**：忽略規則為 `keys/signer/*.key`、`src/keys/signer/*.key`、`keys/trust/*.pem` 等四組固定前綴。下列真實情況**不被忽略**，私鑰有被 commit 之虞：
- 子目錄備份，如 `src/keys/signer/backup/mldsa44_private.key`（`*.key` 不遞迴）。
- 非預設 keys-dir，如 `demo_keys/signer/mldsa44_private.key`（`generate_demo_keys` 的 `--keys-dir` 可任意指定；工具預設 `/ros2_ws/src/keys` 也不在忽略清單的相對前綴內，僅因實際放在 `src/keys` 才被涵蓋）。
- 其他副檔名，如 `mldsa44_private.key.bak`。

**嚴重度**：中。私鑰外洩的後果等同 signer 冒充。`src/keys/signer/README.md` 宣稱「.gitignore already excludes *.key and *.pem files here」，但這只對該目錄本身為真，對子目錄/他處不成立，易給人過度的安全感。

**判定**：PROVEN。
```
ignored      src/keys/signer/x.key
NOT ignored  src/keys/signer/backup/x.key
NOT ignored  demo_keys/signer/mldsa44_private.key
NOT ignored  src/keys/signer/mldsa44_private.key.bak
```
另確認：目前 repo 與全部 git 歷史中**無**已追蹤的 `*.key`/`*.pem`，也無 ML-DSA-44 私鑰大小（2560 bytes）的 blob。即現況未外洩，但忽略規則不足以防止未來誤commit。

**建議方向**：改用遞迴且較寬的規則（如 `**/mldsa44_private.key`、`*.key`、`*.key.*`，必要時再 `!` 允許特定公鑰），並修正 `src/keys/signer/README.md` 的措辭。

---

## 已檢查但未發現問題的項目

- **digest 與 topic 綁定**：canonical bytes 含 `topic_name`、`source_id`、`key_id`、`sequence`、`ttl_ms`。對另一 topic 簽署的訊息在 verifier 得 `DIGEST_MISMATCH`（`controls`）；signer 與 verifier 共用同一 `TwistAdapter`，編碼一致。
- **身分綁定不可張冠李戴**：用 A 的私鑰宣稱是 B、或把 A 的合法簽章改標 B 的身分，皆 `SIG_INVALID`（digest/驗章綁定 `source_id`/`key_id`）。跨 source 混搭 `(A, k2)` 查詢得 `NOT_TRUSTED`。
- **演算法綁定**：`sig_scheme` 0/2 在 verifier 得 `ALG_UNSUPPORTED`；trust store 查詢時 `sig_scheme` 需相符（`sig_scheme: 99` 可載入但查 scheme=1 時 `NOT_TRUSTED`）。
- **格式錯誤的 fail-closed**：`trusted_keys` 非 list、非 mapping 項目、缺 `source_id`/`key_id`、未知 `sig_scheme` 名稱、YAML 語法錯誤、頂層非 mapping——皆丟例外，verifier 於建構時捕捉並使 `_trust_store=None`，之後每則訊息回 `RESULT_INTERNAL_ERROR`（拒絕），節點不崩潰（`bad_store`）。
- **YAML 載入安全**：`yaml.safe_load`，`!!python/object/...` tag 被拒（`ConstructorError`），無反序列化 RCE。
- **replay window 基本正確性**：重複 sequence、窗口外舊 sequence 被拒；`(source_id, key_id)` 各自獨立計數（既有單元測試 + `controls`）。
- **多 verifier 一致**：同一簽章訊息送達兩個 verifier，兩者皆 `OK`（`two_verifiers`），無因環境造成的誤判。
- **key_id 嚴格比對**：大小寫不同、尾端空白、數字 vs 字串，皆 `NOT_TRUSTED`，無寬鬆比對。
- **預設路徑可用性**：不給參數、從含 `keys/trust/` 的工作目錄啟動 verifier 可正常驗證（`cwd`），預設相對路徑行為符合教學。

---

## 可重現性與限制

- 全部於單一 amd64 容器、同一 DDS domain 內以多節點重現。**未執行**：arm64（教學宣稱的目標平台）、跨主機、實機。
- liboqs-python 0.17.1-dev 搭配 liboqs 0.14.0 會印版本不一致 `UserWarning`；TS-03 的版本相依分析正是基於此（wrapper 與 liboqs 各自版本不同步）。
- TS-06 與並行讀取類測試（公鑰覆寫競爭）的命中次數隨排程變動，腳本只斷言「至少一次」，每次執行數值不同屬預期。
- 本報告的 `MATCH` 全數通過代表「觀察與描述一致」，交給反駁討論串的建議切入點：TS-03 是否在 repo 實際部署的 wrapper 版本成立（請以 repo `Dockerfile` 原樣、固定到不同日期的 liboqs-python 重建並重測 `empty_pub`）；TS-06 在 0700 的 `signer/` 目錄下是否仍可利用；TS-10 是否其實有文件（README/threat_model）已涵蓋而本報告漏讀。
