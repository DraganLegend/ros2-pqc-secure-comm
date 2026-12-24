# SROS2 設定

應用層簽章只保護 signer 到 verifier 之間。下列三項需要 DDS 存取控制：

- 只有 commander 可以發佈 `/cmd_vel/raw`
- 只有 verifier 可以發佈 `/cmd_vel/verified`
- 只有 signer 可以發佈 `/cmd_vel/signed`，沒有憑證的節點無法灌送

權限寫在 `src/ros2_pqc_bringup/security/policy.xml`，每個節點一個 enclave，也沒有任何 enclave 可以呼叫參數服務。

## 建立 keystore

先設好部署時要用的 `ROS_DOMAIN_ID`。它會寫死在 keystore 的權限與治理檔；之後換 domain，節點會啟動失敗並顯示
`Not found topic access rule for topic ros_discovery_info`，必須以新的 domain 重新建立 keystore。

```bash
source /opt/ros/humble/setup.bash
source install/setup.bash
export ROS_DOMAIN_ID=0                      # 改成部署時使用的值，執行時也要相同
export KEYSTORE=$HOME/ros2_pqc_keystore      # 放在 repo 以外
POLICY=$(ros2 pkg prefix ros2_pqc_bringup)/share/ros2_pqc_bringup/security/policy.xml

ros2 security create_keystore "$KEYSTORE"
for name in commander signer verifier consumer; do
  ros2 security create_enclave "$KEYSTORE" /ros2_pqc/$name
  ros2 security create_permission "$KEYSTORE" /ros2_pqc/$name "$POLICY"
done
```

keystore 含有私鑰，不可提交。部署時每台主機只放自己節點的 enclave，`private/` 目錄（CA 私鑰）不要放到機器人上。

## 啟動

```bash
export ROS_SECURITY_KEYSTORE=$KEYSTORE
export ROS_SECURITY_ENABLE=true
export ROS_SECURITY_STRATEGY=Enforce
export ROS_LOCALHOST_ONLY=0                  # 節點分散在多台主機時才需要；載入工作區會設為 1
ros2 launch ros2_pqc_bringup app_sig.launch.py keys_dir:=/ros2_ws/src/keys
```

`app_sig.launch.py` 已指定各節點的 enclave。`ROS_SECURITY_STRATEGY` 必須是 `Enforce`：
設成 `Permissive` 時，找不到憑證的節點仍會以沒有保護的方式啟動。

## 換成自己的節點

- 命令來源使用 `/ros2_pqc/commander`，馬達端使用 `/ros2_pqc/consumer`，節點名稱要與 policy 中的相同，或修改 policy。
- 節點有 namespace 時，policy 的 `ns` 與 topic 名稱要一起修改。
- 新增節點時建立新的 enclave，不要共用。
- 一對多時，每台機器人的 verifier 使用自己的 enclave，policy 只允許它發佈自己的輸出：複製 policy，把 enclave 路徑改為例如
  `/robot1/verifier`，把 `cmd_vel/verified` 與 `pqc/verify_event` 改為 `robot1/cmd_vel/verified` 與 `robot1/pqc/verify_event`，
  啟動時指定 `robot_id:=robot1` 與 `--enclave /robot1/verifier`。馬達端的 consumer 也要做相同修改。

## 限制

- 持有 commander 憑證的節點可以送出任何命令，signer 會照簽。
- 持有 signer 憑證的主機被入侵後，仍可灌送 `/cmd_vel/signed`。
- 網路層的阻斷（例如佔滿頻寬）不在防護範圍，需要網路隔離。
- 啟用後會變慢：雲端單機、100 Hz 下，端到端 p50 多約 0.45 ms、p99 多約 0.60 ms；啟動時不等配對就送的命令也遺失更多。跨主機與 arm64 未量測。見[量測報告](../review/phase3-latency/SROS2-REPORT.md)。
- 憑證使用的是 SROS2 的傳統橢圓曲線簽章，不是後量子演算法。
- `bench_*.launch.py` 沒有指定 enclave，啟用安全時不能直接使用。

攻擊測試：`tests/fixes/run.sh -k p1_`。
