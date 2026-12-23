"""由 baseline.json 產生 58 個測試的逐列表（TABLE.md）與分類數量。斷言與訊息取自實際執行，原因與分類由查核者判定。"""
import collections, json, re, sys

V, SG, B = 'verifier_node.py', 'signer_node.py', 'latency_runner.py'
K, G, RW = 'key_store.py', 'generate_demo_keys.py', 'replay_window.py'
# 編號（可加測試名稱片段）: (分類 1/2, 依據, 產品行號, 失敗原因)
J = {
    '01': (2, '採用（部署邊界）', f'{SG}:65-71；{V}:79', 'raw 與 verified 都是一般 topic，沒有存取控制，任何節點都能發佈。文件建議另外搭配 DDS-Security'),
    '02': (1, '採用', f'{SG}:46；{RW}:23-29', 'signer 重啟後序號從 0 重來，verifier 仍記得舊的最高序號，因此新命令全被判 REPLAY'),
    '03': (1, '威脅模型「過期命令拒絕」', f'{V}:90,138', '`max(0, …)` 把負的 age 變成 0，來自未來的時間戳永遠不會過期'),
    '04_remote_use_sim_time_does_not_dis': (1, '威脅模型「過期命令拒絕」', f'{V}:88,90', '節點時鐘接受遠端設定 `use_sim_time`，時間變成 0 後 age 固定為 0，TTL 失效'),
    '04_remote_use_sim_time_does_not_yie': (1, '威脅模型「過期命令拒絕」', f'{SG}:83-84', '簽章時間取自可被遠端改成模擬時間的節點時鐘，因此可取得未來時間的合法簽章'),
    '05': (2, '採用', f'{RW}:26-29', '視窗刻意接受 64 筆內的亂序。規格只要求拒絕「重複或過舊」，沒有要求依序執行'),
    '06': (2, '採用', f'{V}:46,124；{SG}:43,87', '簽章綁定參數中的 topic 名稱，不含 namespace。規格沒有定義以 namespace 區分機器人'),
    '07': (1, '威脅模型「replay 防護」', f'{V}:52；{RW}:18', 'replay 狀態只在記憶體，verifier 重啟後清空，TTL 內的舊訊息可再執行'),
    '08': (1, '採用（攻擊者能力含重送舊命令）', f'{RW}:26-29,32-33', '沒有 session 概念。雙方重啟後，一筆舊的高序號訊息會抬高門檻，擋住新命令'),
    '09_disabled': (2, '採用', f'{V}:54-55', 'trust store 只在啟動時載入。文件稱為「static trust store」，沒有承諾即時停用'),
    '09_trust': (1, '採用', f'{V}:43,55', '參數設定回報成功，實際上沒有生效，回報與事實不符'),
    '10': (1, '威脅模型「只信任啟用的 key」', f'{K}:55', '`bool("false")` 為 True，非空字串一律視為啟用'),
    '11': (2, '採用', f'{K}:47-66', '重複 id 由後者覆蓋，未知欄位直接忽略。文件沒有定義 `not_after`、`revoked` 欄位'),
    '12_wrong': (2, '採用（長度依 FIPS 204）', f'{K}:80；`oqs_backend.py:31-33`', '產品本身不檢查公鑰長度。測試用不檢查長度的替身 wrapper；目前安裝的 wrapper 自己會拒絕'),
    '12_docker': (2, '採用', 'Dockerfile:34', '`git clone --depth 1` 沒有指定版本。這是靜態檢查，不是執行期行為'),
    '13': (1, '採用', f'{G}:41-42', '先以預設權限 0644 寫入私鑰，之後才 chmod 成 0600，中間有空窗'),
    '14': (1, '`src/keys/signer/README.md` 要求不提交私鑰', '.gitignore:40-47', '規則只涵蓋固定目錄與副檔名，子目錄、`demo_keys/`、`.bak` 都沒有被忽略'),
    '15': (2, '採用（DoS 為威脅模型非目標）', f'{V}:62-66', '佇列深度 10、單執行緒處理，灌送時合法命令被擠掉。送達筆數取決於主機'),
    '16': (2, '採用', f'{SG}:83-84', '`Twist` 沒有時間戳，signer 以簽章時刻起算。規格把 `source_stamp` 定義為簽章時間'),
    '17': (1, '採用', f'{B}:63,68-79', 'timer 一啟動就發佈，沒有等 signer 配對，開頭的命令遺失'),
    '18': (1, 'README「end-to-end command delivery time」', f'{B}:112', '`e2e_ns` 直接填 `age_ns`，從簽章時刻起算，不含簽章前的等待'),
    '19': (1, '採用', f'{B}:138-140,149-150', '結束條件只有「記錄數達到 count」，少一筆就永遠不結束'),
    '20': (1, 'benchmark 計畫「command sequence」', f'{B}:99-103', '把 signer 的序號當成自己的命令編號，兩者因啟動遺失而錯開'),
    '21': (1, '採用', 'scripts/run_and_plot_benchmark.py:263-272', '分母是 CSV 列數，遺失的命令沒有列，因此不計入'),
    '22': (2, '採用', f'{V}:97-112,144-147', '驗證只看簽章、時間與序號，不看數值。規格沒有數值範圍要求'),
    '24': (2, '欄位定義；README 已揭露固定為 0', f'{B}:109', 'v1 沒有傳遞簽章時間，直接填 0。這是已揭露的限制，第 3 階段會取代'),
    '25': (2, '採用', f'{V}:138', '採用訊息自帶的 `ttl_ms`，沒有上限。需要合法 signer 簽出這個值'),
    '26': (2, '採用', f'{V}:88-90,138,147', 'age 在 callback 開頭取得，發佈前不再檢查。2 秒停頓由測試注入，自然發生仍是 NOT PROVEN'),
    '27': (1, '採用', f'{SG}:42', '`ttl_ms` 只在啟動時讀一次，但執行中設定仍回報成功'),
    '28': (2, '採用', f'{V}:79；{RW}:18', '兩個 verifier 各有自己的 replay 狀態，各轉送一次。屬部署設定'),
    '30_signer': (2, '採用', f'{SG}:52-58,74-75', '初始化失敗後節點續存，且每筆命令都靜默丟棄，不重試也不結束'),
    '30_verifier': (2, '採用', f'{V}:54-60,109-111', '初始化失敗後節點續存，一律回 INTERNAL_ERROR，不重試也不結束'),
    '31': (2, '採用', 'app_sig.launch.py:20-33', 'launch 沒有設定 respawn，verifier 也不會送停止命令。文件沒有定義由誰負責停車'),
    '32': (1, '`builtin_interfaces/msg/Time`', f'{V}:89', '秒與奈秒先相加再驗章，不同寫法得到相同 digest，因此非正規時間戳仍通過'),
    '33': (2, '採用', f'{V}:122-130；docs/message_spec_zh.md', '`header` 不在簽章內容中，文件也沒有明說。規格列出的簽章欄位本來就不含它'),
    '34': (2, '採用', f'{V}:127,148-150；`twist_adapter.py:44`', '負值使 `struct.pack` 丟例外，被通用的 except 歸為 INTERNAL_ERROR。訊息仍被拒絕'),
    '35': (2, '採用（上限為任選）', f'{V}:102,120,158-160', '未受信任的字串原樣放進 event，沒有截斷或清理'),
    '36_signer': (2, '採用', f'{SG}:53', '載入私鑰時不檢查檔案權限'),
    '36_verifier': (2, '採用', f'{V}:55', '載入 trust store 時不檢查檔案權限'),
    '37_over': (2, '採用', f'{G}:45-56', '`--overwrite` 重寫整份 trust store，只留下新的一項。demo 工具的行為'),
    '37_public': (2, '採用', f'{G}:43', '`write_bytes` 先截斷再寫入，期間可讀到 0 bytes'),
    '38': (2, '採用（8 倍門檻為任選）', f'{RW}:36-38', '每筆都重建整個集合，成本隨視窗大小增加。預設 64 時影響很小'),
    '39': (2, '採用', 'test/test_crypto_core.py:32-41', '既有測試沒有固定的編碼向量，16 種突變漏掉 14 種。這是測試覆蓋不足，不是執行期缺陷'),
    '40': (2, '採用（監管程式慣例）', f'{SG}:121-124；{V}:170-173', '只攔 KeyboardInterrupt，SIGTERM 觸發的 ExternalShutdownException 使離開碼為 1'),
}
NO_FIX = {'01': '未做', '15': '未做', '16': '未做（作者修補後通過）', '24': '未做'}
FLAG = {'02': '①', '18': '②', '19': '③', '20': '③④'}


def judge(name):
    n = re.search(r'p1_(\d\d\w*)', name).group(1)
    hits = [k for k in J if n.startswith(k)]
    assert len(hits) == 1, (name, hits)
    return J[hits[0]]


base = json.load(open(sys.argv[1]))
rows = sorted((k, v) for k, v in base.items() if not k.startswith('test_control'))
clean = lambda s: ' '.join(s.split()).replace('|', '\\|').replace('`', "'")
print('| # | 測試（省略 `test_`） | 編號 | 實際失敗的斷言 | 實際訊息（第 1 次） | 失敗原因 | 產品行號 | 依據 | 最小修補後 | 分類 |\n|---|---|---|---|---|---|---|---|---|---|')
tally, ids = collections.Counter(), collections.defaultdict(set)
for i, (name, rs) in enumerate(rows, 1):
    cls, basis, where, why = judge(name)
    n = re.search(r'p1_(\d\d)', name).group(1)
    r = rs[0]
    tally[cls] += 1
    ids[cls].add(n)
    cond = r['source'].split("', f")[0]
    cond = re.split(r", \\? ?f'|, f\"", r['source'])[0]
    after = NO_FIX.get(n, '仍失敗（見 ④）' if n == '20' else '通過')
    print(f"| {i} | `{name[5:]}` | P1-{n}{FLAG.get(n, '')} | `{r['file']}:{r['line']}` `{clean(cond)[:140]}` | {clean(r['msg'])[:170]} | {why} | {where if '`' in where else '`' + where + '`'} | {basis} | {after} | {cls} |")
print(f"\n合計 {len(rows)}：分類 1 有 {tally[1]} 個（{len(ids[1])} 個編號），分類 2 有 {tally[2]} 個（{len(ids[2])} 個編號），分類 3 有 0 個，分類 4 有 0 個。"
      f"P1-{'、P1-'.join(sorted(ids[1] & ids[2]))} 的兩個測試分屬不同分類。")
