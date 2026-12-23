# trust store 報告交叉反駁

- 日期：2026-12-23。反駁對象：分支 `claude/project-thread-ohsdyt`、commit `8eb6828`、`review/trust-store/REPORT.md`（TS-01 至 TS-12）。
- 審查者為不同討論串，未參與原報告撰寫。基準產品 commit 同為 `b15ff2d`，未修改產品程式碼，也未修改對方報告。
- 方法：核對每項行號、獨立質疑前提與嚴重度、尋找替代解釋，並以**自己的**最小測試重做（`checks.py`，不沿用原作者腳本），另以 git 歷史獨立查證 TS-03 的版本相依。也抽查「已檢查無問題」一節。
- **未做簽章偽造**：TS-03 的可利用性我以版本時間線與原始碼邏輯裁決，並只做「現行 wrapper 是否拒絕錯長度公鑰」這一防禦性檢查，不重建私鑰、不產生偽造簽章。
- 用語：PROVEN／NOT PROVEN／未執行同原報告。裁決為維持／修正／推翻。

## 裁決總表

| 編號 | 原嚴重度 | 裁決 | 證據 |
|---|---|---|---|
| TS-01 enabled 以 bool() 解析 | 中 | 維持 | PROVEN（我方 checks.py 重現） |
| TS-02 重複覆蓋、revoked/not_after 被忽略 | 中 | 維持（註記範圍） | PROVEN |
| TS-03 公鑰長度不檢查、舊 wrapper 可偽造 | 高 | 維持事實，修正實務嚴重度框架 | 版本時間線 PROVEN（git）；現行 build 不可利用 PROVEN（被拒）；舊 build 機制為確定性 |
| TS-04 無執行期重載/撤銷 | 中 | 維持 | PROVEN（原始碼只一處 from_file） |
| TS-05 不檢查檔案權限 | 低 | 維持 | PROVEN |
| TS-06 私鑰權限窗口 | 中 | 維持（實際流程成立） | PROVEN（我方 chmod spy） |
| TS-07 --overwrite 孤兒/整份取代 | 低 | 維持 | PROVEN |
| TS-08 換鑰後 sequence 回退被判 REPLAY | 中 | 維持 | PROVEN（原報告節點層＋程式碼邏輯一致） |
| TS-09 signer 無差別簽章 | 設計邊界 | 維持 | PROVEN，與威脅模型一致 |
| TS-10 /cmd_vel/verified 可直接發布 | 設計邊界（文件未明說） | 維持 | PROVEN，威脅模型確實未涵蓋 |
| TS-11 public_key_path 路徑 | 低（資訊） | 維持 | PROVEN |
| TS-12 .gitignore 僅固定路徑 | 中 | 維持 | PROVEN（git check-ignore） |

**結論：12 項全部維持，無一可推翻。** 僅 TS-03 的實務嚴重度框架需要修正（見下）。無法推翻不等於保證產品安全；下文載明我實際測過的範圍與未執行的部分。

我方獨立測試輸出：`data/checks.txt`，13/13 通過（對應上表的可重現項目）。

---

## 逐項裁決

### TS-01　enabled 以 bool() 解析 — 維持（PROVEN）

行號正確（`key_store.py:55` 為 `enabled = bool(entry.get('enabled', False))`）。我方 `checks.py` 獨立重現：`enabled: false` 停用，字串 `"false"`、`revoked` 仍啟用。

嚴重度質疑：此缺陷需部署者誤寫 YAML（把布林寫成字串），且標準寫法 `enabled: false` 行為正確。屬「操作者誤用」而非「攻擊者可直接觸發」。但停用正是撤銷最常走的路徑，fail-open 且無告警，中等嚴重度可接受。**維持中。**

### TS-02　重複覆蓋、未知欄位被忽略 — 維持（PROVEN，註記範圍）

行號與行為皆經我方重現（後者覆蓋、`revoked: true` 被忽略）。

範圍註記：`revoked`/`not_after` 被忽略一節，與威脅模型明列的 non-goal「dynamic key rotation」重疊，嚴格說屬「已宣告不做」。真正新穎的實作缺陷是**靜默的重複 id 覆蓋**（合併/自動產生 store 時順序決定結果且無警告）。建議把本項重點收斂到「重複覆蓋」，`revoked`/`not_after` 部分改以「文件已宣告 non-goal，但仍會誤導操作者」描述。嚴重度維持中。

### TS-03　公鑰長度不檢查、舊 wrapper 下可偽造 — 維持事實，修正實務嚴重度框架

這是協調討論串點名的重點，逐一回答其四個問題：

**1) 2026-05-02 當時 Dockerfile 會裝到哪個 liboqs-python？**
`Dockerfile:34` 為 `git clone --depth 1 https://github.com/open-quantum-safe/liboqs-python.git`，**無 `--branch`、無 commit pin**；對照 `Dockerfile:21` 的 liboqs 有 `--branch "$LIBOQS_VERSION"`（0.14.0）。我 clone 官方 repo 查證：2026-05-02（產品最後 commit `b15ff2d` 當日）預設分支 HEAD 的 first-parent 為 `9ab93b6`（2025-12-01）。該 commit 的 `Signature.verify` 以 `ct.create_string_buffer(public_key, self._sig.contents.length_public_key)` 將公鑰補/截到固定長度，**不檢查長度**。長度檢查（`_check_length`）在 `4c3b30a`（2026-10-28，tag 0.16.0.2）才加入。→ **當日原樣建置確實會得到無長度檢查的 wrapper。原報告的版本時間線 PROVEN。**

**2) 截斷/0-byte 公鑰如何進入 trust store？**
trust store 存的是**公鑰檔路徑**，verifier 每則訊息才讀檔（`verifier_node.py:113` → `get_public_key` → `load_key_bytes`）。0-byte/截斷公鑰的來源：部署複製錯誤、寫入時磁碟滿、或**產生工具自身的覆寫窗口**（原報告 TS-07 已證明 `get_public_key` 可在金鑰重新產生覆寫期間讀到不完整公鑰），或攻擊者能寫公鑰檔。注意只有「整支為 0」或「rho||0」結構才可被零填充偽造利用；一般的非零截斷不一定可利用，所以「覆寫窗口→可偽造」這條路其實很窄。

**3) 若攻擊者已能寫 trust store，是否就不需要這個漏洞？（最關鍵的反駁點）**
是，對「能寫 trust store 或公鑰檔」的本機攻擊者，本漏洞**多餘**：他直接放自己的合法公鑰、用自己的私鑰簽章即可，無須零鑰偽造。本漏洞提供額外能力的**唯一**情境是：公鑰檔在**非攻擊者行為**下變成 0/特定結構（損毀、部署 bug、上述覆寫窗口），使**僅能發布 `SignedTwist` 的遠端攻擊者**（正是威脅模型定義的攻擊者能力）得以用公開資訊偽造通過。這是真實但狹窄的升級鏈：公鑰損毀 ＋ 落在舊 wrapper 的建置 → 遠端可偽造。
→ 因此「高」嚴重度只在這條完整鏈成立時適用。**建議修正框架**：把本項重述為「產品不自驗公鑰長度（`key_store.py:80` 直接回傳檔案內容）＋相依未固定版本（`Dockerfile:34`）」這兩個**實作事實**（PROVEN、與日期無關），並把可偽造標為「取決於建置日期與公鑰損毀的條件式高風險」，而非無條件高危。

**4) 偽造是確定行為還是依賴記憶體內容？**
確定行為。`ctypes.create_string_buffer(init, size)` 會配置 size bytes、**零初始化**後再複製 init，故短公鑰被**確定性零填充**，非殘留記憶體。原報告「可重現」的宣稱在此點成立，不是偶發。

**我方獨立防禦性檢查（`checks.py`，不做偽造）**：現行 wrapper（0.17.1-dev）對 0-byte 公鑰 `verify` 丟 `ValueError`；`get_public_key` 對 0-byte 公鑰檔不報錯、回傳空 bytes。→ 證實「現行 build 不可利用」與「產品自身不檢查長度」兩點。

**裁決：維持。** 版本時間線、機制確定性、產品不檢查長度皆 PROVEN；現行 build 不可利用 PROVEN（被 wrapper 拒）；repo 原樣映像可利用仍 NOT PROVEN。唯一修正是嚴重度表述：對本機寫入攻擊者多餘，實務高危僅限「舊 wrapper 建置＋公鑰非惡意損毀」的條件鏈。產品層修補方向（在 `get_public_key` 依 sig_scheme 檢查長度、固定 liboqs-python 版本）仍然成立且應做。

### TS-04　無執行期重載/撤銷 — 維持（PROVEN）

我 grep 全檔：僅 `verifier_node.py:55` 一處 `from_file`，無 `add_on_set_parameters`、無 `create_timer`、無檔案監看。執行期改 store 不生效、需重啟，屬實。「動態輪替」是 non-goal，但「set_parameters 回報成功卻無效」是會誤導操作者的實作行為。**維持中。**

### TS-05　不檢查檔案權限 — 維持（PROVEN，低）

我方重現：0777 的 store 與公鑰仍載入。屬 host-hardening，威脅模型已把「host compromise 後私鑰竊取」列 non-goal。低嚴重度恰當。**維持。**

### TS-06　私鑰權限窗口 — 維持（實際流程成立，PROVEN）

協調討論串要求查證「實際產生流程是否成立」。我以 `Path.chmod` spy 獨立確認：在 `generate_demo_keys` 的實際流程中，`chmod(0o600)` 被呼叫當下，私鑰檔已是完整 **2560 bytes 且權限為 0644**（`write_bytes` 先以 umask 建檔，`:41`→`:42`）。且 `signer/` 目錄以 `mkdir`（umask，實測 0755，非 0700）建立，預設可被他人進入。→ 窗口真實且預設可達。
嚴重度質疑：此工具是 demo 金鑰產生器（README/威脅模型：「demo keys 只適合教學與測試」），且需同主機非特權使用者（鄰近 non-goal）。但 write-then-chmod 是產品程式碼自製的 TOCTOU，與純 hardening（TS-05）不同。**維持中**；若要保守，可降為低—中，理由是 demo 情境。修補方向（`os.open(..., O_CREAT|O_EXCL, 0o600)` 或先 `os.umask(0o077)`）成立。

### TS-07　--overwrite 孤兒與整份取代 — 維持（PROVEN，低）

我方重現：已存在 `trust_store.yaml` 時不加 `--overwrite` 首次即 `FileExistsError`（與教學「首次照抄」不符）。整份取代、公鑰檔名與 source_id 無關亦屬實。demo 工具易用性問題，低嚴重度恰當。**維持。**

### TS-08　換鑰後 sequence 回退被判 REPLAY — 維持

未另跑節點，但程式碼邏輯一致：`replay_window` 以 `(source_id, key_id)` 計數（`replay_window.py:80`），signer 每次啟動 `self._sequence = 0`（`signer_node.py:46`），沿用同一 `key_id` 換鑰後低 sequence 落在已見窗口下緣 → `RESULT_REPLAY`（`verifier_node.py:141`）。可用性缺口，中嚴重度恰當。**維持。**

### TS-09／TS-10　信任邊界 — 皆維持

- TS-09：`signer_node.py:65-71` 對 `/cmd_vel/raw` 任何發布者無差別簽章。威脅模型把保護範圍界定在 `raw→verified`、`raw` 即未受保護輸入，且 security note 要求正式環境另用 DDS-Security。屬**已說明的設計邊界**，判定正確。**維持。**
- TS-10：我核對 `docs/threat_model_en.md`：攻擊者能力列為「publish forged SignedTwist」「modify payload」「replay」「expired」「untrusted key/source id」，**未**涵蓋「直接對 `/cmd_vel/verified` 發布」。`message_spec` 的「Only RESULT_OK publishes /cmd_vel/verified」只描述 verifier 行為，未聲明該 topic 僅有 verifier 一個發布者。故確為**文件未明說的設計邊界**，且整條 PQC 鏈可被對輸出 topic 的直接發布旁路。此為原報告的實質貢獻。**維持。** 建議採納其在威脅模型補記的建議。

### TS-11　public_key_path 路徑 — 維持（低/資訊）

我方重現：絕對路徑可指向 store 目錄外。能寫 store 者本就決定信任哪把公鑰，非權限提升，資訊級恰當。**維持。**

### TS-12　.gitignore 僅涵蓋固定路徑 — 維持（PROVEN）

我以 `git check-ignore`（權威）獨立判定：`src/keys/signer/backup/mldsa44_private.key`、`demo_keys/signer/mldsa44_private.key`、`src/keys/signer/mldsa44_private.key.bak` **皆未被忽略**；`src/keys/signer/*.key` 固定路徑才被忽略。另查**全部 git 歷史無任何已追蹤的 `.key`/`.pem`，也無 2560-byte（ML-DSA-44 私鑰大小）blob**，即現況未外洩，但規則不足以防未來誤 commit。`src/keys/signer/README.md` 宣稱「.gitignore already excludes *.key and *.pem files here」只對該目錄本身為真，易給過度安全感。**維持中。**

---

## 抽查「已檢查但未發現問題」一節

以我方 `checks.py` 與程式碼核對，抽查結果與原報告「無問題」結論一致：
- digest 綁定 `topic_name`/`source_id`/`key_id`/`sequence`/`ttl_ms`（`twist_adapter.py:38-54`），signer 與 verifier 共用同一 `TwistAdapter`，跨 topic/身分竄改會 `DIGEST_MISMATCH`/`SIG_INVALID`。
- 演算法綁定：`sig_scheme` 需相符，查詢不符回 `None`（我方重現 `sig_scheme:99` 可載入但查 scheme=1 得 NOT_TRUSTED）。
- 格式錯誤 fail-closed：壞 store 使 `_trust_store=None`，之後每則回 `RESULT_INTERNAL_ERROR`（拒絕），節點不崩潰。
- `yaml.safe_load`（`key_store.py:40`）拒 `!!python/object` tag，無反序列化 RCE。
未發現原報告在此節有遺漏或誤判。

## 限制與未執行

- 我方 `checks.py` 為**元件層**（直接呼叫產品 API），未重跑節點層 DDS 場景（TS-08/09/10 的 node 行為沿用原報告節點層輸出＋程式碼邏輯裁決，未親自以 DDS 重現）。
- 未做簽章偽造，故 TS-03「舊 wrapper 下 0-byte 公鑰可被無私鑰偽造通過」我未親自以偽造簽章觸發；該點的維持是基於版本時間線（git，PROVEN）＋ `create_string_buffer` 零填充語意（確定性）＋ 現行 wrapper 拒絕（我方 PROVEN）的邏輯裁決，非端到端重現。若需端到端證據，仍須原報告的 `empty_pub_old_wrapper` 場景。
- 同一 amd64 容器、單主機。arm64、跨主機、實機：未執行。
- TS-06 的 nobody 競爭我未重跑（原報告已證）；我只獨立確認「write 在前、chmod 在後、檔案於 chmod 前已完整且 0644」這個窗口存在的充分條件。

## 檔案

| 檔案 | 內容 |
|---|---|
| `checks.py` | 我方獨立元件層測試（13 項，不含偽造） |
| `data/checks.txt` | `checks.py` 實際輸出 |
| `data/version-timeline.txt` | liboqs-python git 查證（TS-03 版本相依） |
