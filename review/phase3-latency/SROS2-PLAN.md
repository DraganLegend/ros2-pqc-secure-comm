# SROS2 開關比較：量測計畫

在正式量測前寫定。目的：同一版程式，啟用 SROS2 會讓延遲與啟動遺失改變多少。最終 commit 是 `91b753e`（分支 `claude/security-hardening-v1`）。正式量測在本頁 push 之後才開始。

```bash
SROS2=1 AFTER=91b753e bash review/phase3-latency/run_ab.sh
```

| 項目 | 設定 |
|---|---|
| A | 不啟用 SROS2 |
| B | 啟用 SROS2，`ROS_SECURITY_STRATEGY=Enforce` |
| 兩版的差別 | 只有三個 `ROS_SECURITY_*` 環境變數。同一份安裝、同一組金鑰、同樣的 `--enclave` 參數 |
| 筆數 | 與先前的 A/B 相同：6 輪；穩定期每輪每版 10,000 筆，拆 5 段交替，計時關與開；冷啟動每輪每版 100 次、每次 100 筆；100 Hz |
| 主要指標 | 與先前相同：計時關閉的穩定期 p50、p99，冷啟動遺失筆數 |
| 裁決規則 | `analyze_ab.py`，沒有更動。任一版在穩定期有遺失、非 OK、重複或未就緒，就不給延遲裁決 |

## 怎麼確認防護真的生效

1. **每次啟動**都檢查日誌：B 的 signer、verifier 與 runner 都必須從自己的 enclave 載入憑證，A 一個都不能。不符就中止。
2. **量測前後各一次**生效檢查，結果存成 `sros2-check-before.json` 與 `sros2-check-after.json`。一個沒有憑證的節點同時竊聽三個 topic、發佈假的 raw 與 verified：
   - A 必須攻擊成功，且共享記憶體裡找得到 signed 訊息的明文。否則 B 的「被擋下」沒有意義。
   - B 必須完全收不到、插不進假命令、找不到明文，且合法命令沒有遺失。
3. 這只測沒有憑證的攻擊者。持有其他 enclave 憑證的攻擊者由 `tests/fixes/test_sros2.py` 測試，不在這裡重複。

## 與實際部署的差異

- signer 與 verifier 使用產品的 `policy.xml`。runner 一個行程同時是命令來源與接收端，所以另有合併兩者權限的 `sros2_bench_policy.xml`。
- 工具產生的 governance 與 permissions 會寫死建立當下的 `ROS_DOMAIN_ID`。量測每次啟動都換 domain，所以把這個欄位改成 1 到 100 的範圍並重新簽章，其他規則不變。
- 節點直接以執行檔啟動，不經 launch。`91b753e` 的時鐘狀態檔預設值寫在節點參數，直接執行也會生效（已核對）。
- 單機、共享記憶體傳輸。跨主機的加密成本：未執行。
- keystore 只存在於容器內，不寫入結果目錄。

## 時鐘狀態檔

- `91b753e` 預設每秒寫一次狀態檔並 `fsync`。每次啟動都用新的 `ROS_HOME`，前一次留下的檔案不會影響下一次。
- 目錄放在容器的磁碟，不放 tmpfs，否則 `fsync` 沒有實際成本。開跑前量 200 次 `fsync` 並記在 `environment.txt`。雲端磁碟的 `fsync` 很快，不能代表機器人常用的 SD 卡。
- 每次啟動都記錄有沒有寫出狀態檔。SROS2 比較的兩版都應該有；修正前後 A/B 只有修正後有。

## 接著執行：修正前後 A/B

（SROS2 量測後更新）最終產品版本改為 `309e8cb`。為了縮短時間，修正前後 A/B 改由另一個討論串在自己的環境執行：`AFTER=309e8cb bash review/phase3-latency/run_ab.sh`，A 版仍是 `8a226d5`，兩版都不啟用 SROS2。`309e8cb` 相對 `91b753e` 只改狀態檔的寫入與讀取檢查，所以 SROS2 比較沒有重跑。

## 試跑

以 `1ded93d` 試跑 2 輪、每輪 500 筆、4 次冷啟動：能跑完，生效檢查前後都通過，穩定期遺失與非 OK 都是 0。筆數太少，不是效能數據。

再以 `91b753e` 試跑兩種模式各 1 輪：都能跑完，狀態檔的有無符合預期。同樣不是效能數據。
