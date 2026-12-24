# 新設計的正式量測

產品程式碼與 `5c3482b` 相同（`9d15cb7` 只改了 `tunnel_run.txt`）。逐筆數據：`run3.tar.xz`。

## 主機一（雲端開發主機）
```
commit 9d15cb7
Architecture:                            x86_64
CPU(s):                                  4
Model name:                              Intel(R) Xeon(R) Processor @ 2.10GHz
Thread(s) per core:                      1
Hypervisor vendor:                       KVM
               total        used        free      shared  buff/cache   available
Mem:            15Gi       592Mi        14Gi        16Mi       1.0Gi        15Gi
6.18.44-fc-v5705
0.62 0.81 0.78 1/209 24535
== local 07:22:11 load 0.62 0.81 0.78 1/210 24565
== irregular 08:23:04 load 2.01 1.16 0.82 1/203 28212
ALLDONE
```

### local

| condition | round | n | lost | p50 | p95 | p99 | max (us) |
|---|---|---|---|---|---|---|---|
| existing_cpp | 0 | 10000 | 0 | 2418.4 | 2829.4 | 3090.4 | 5901.6 |
| existing_cpp | 1 | 10000 | 0 | 2806.5 | 3524.6 | 4084.9 | 41768.0 |
| existing_cpp | 2 | 10000 | 0 | 2581.0 | 3201.8 | 3685.1 | 31348.6 |
| existing_cpp | 3 | 10000 | 0 | 2553.0 | 3061.9 | 3591.0 | 62732.5 |
| existing_cpp | 4 | 10000 | 0 | 2606.0 | 3040.4 | 3332.8 | 9613.3 |
| existing_py | 0 | 10000 | 0 | 2490.9 | 3064.1 | 3456.7 | 14049.0 |
| existing_py | 1 | 10000 | 0 | 3037.4 | 3535.6 | 3994.9 | 10354.3 |
| existing_py | 2 | 10000 | 0 | 2742.2 | 3336.9 | 3863.5 | 6281.7 |
| existing_py | 3 | 10000 | 0 | 2919.6 | 3460.8 | 3867.9 | 8314.9 |
| existing_py | 4 | 10000 | 0 | 2887.8 | 3465.8 | 3959.2 | 7438.1 |
| fast_shm_cpp | 0 | 10000 | 0 | 38.4 | 65.5 | 79.2 | 3742.3 |
| fast_shm_cpp | 1 | 10000 | 0 | 34.8 | 49.6 | 63.3 | 3211.8 |
| fast_shm_cpp | 2 | 10000 | 0 | 39.9 | 61.1 | 155.9 | 2858.9 |
| fast_shm_cpp | 3 | 10000 | 0 | 32.4 | 48.0 | 114.3 | 7921.8 |
| fast_shm_cpp | 4 | 10000 | 0 | 35.3 | 47.8 | 60.5 | 4836.5 |
| fast_shm_py | 0 | 10000 | 0 | 77.4 | 111.4 | 138.2 | 50165.2 |
| fast_shm_py | 1 | 10000 | 0 | 57.1 | 73.4 | 109.3 | 2380.4 |
| fast_shm_py | 2 | 10000 | 0 | 70.1 | 108.5 | 309.0 | 4259.8 |
| fast_shm_py | 3 | 10000 | 0 | 52.3 | 70.6 | 101.2 | 7207.2 |
| fast_shm_py | 4 | 10000 | 0 | 53.9 | 68.5 | 87.5 | 845.4 |
| fast_udp_cpp | 0 | 10000 | 0 | 80.6 | 106.3 | 128.9 | 3946.4 |
| fast_udp_cpp | 1 | 10000 | 0 | 83.1 | 110.6 | 254.0 | 2946.4 |
| fast_udp_cpp | 2 | 10000 | 0 | 77.6 | 110.9 | 242.8 | 6054.5 |
| fast_udp_cpp | 3 | 10000 | 0 | 65.4 | 83.8 | 101.0 | 3609.7 |
| fast_udp_cpp | 4 | 10000 | 0 | 71.7 | 98.6 | 128.0 | 2497.6 |
| spin_shm_cpp | 0 | 10000 | 0 | 24.6 | 37.8 | 45.8 | 2490.9 |
| spin_shm_cpp | 1 | 10000 | 0 | 27.0 | 41.3 | 51.2 | 946.9 |
| spin_shm_cpp | 2 | 10000 | 0 | 31.7 | 62.4 | 85.4 | 2612.4 |
| spin_shm_cpp | 3 | 10000 | 0 | 26.7 | 47.3 | 62.9 | 26237.7 |
| spin_shm_cpp | 4 | 10000 | 0 | 26.5 | 40.3 | 56.9 | 5278.6 |
| spin_udp_cpp | 0 | 10000 | 0 | 49.0 | 68.6 | 88.6 | 862.7 |
| spin_udp_cpp | 1 | 10000 | 0 | 52.4 | 72.9 | 91.1 | 976.2 |
| spin_udp_cpp | 2 | 10000 | 0 | 56.0 | 77.0 | 96.9 | 16135.2 |
| spin_udp_cpp | 3 | 10000 | 0 | 56.8 | 88.0 | 113.3 | 53921.0 |
| spin_udp_cpp | 4 | 10000 | 0 | 60.6 | 89.6 | 116.5 | 2307.2 |

Speed-up over existing_cpp: geometric mean of the per-round ratios [95% interval]

| condition | p50 | p95 | p99 |
|---|---|---|---|
| existing_py | 0.9x [0.9, 1.0] | 0.9x [0.9, 1.0] | 0.9x [0.8, 1.0] |
| fast_shm_cpp | 71.8x [62.5, 82.6] | 57.9x [45.3, 74.0] | 40.0x [24.1, 66.5] |
| fast_shm_py | 42.2x [32.6, 54.6] | 37.0x [26.0, 52.6] | 26.7x [14.3, 49.6] |
| fast_udp_cpp | 34.3x [30.4, 38.8] | 30.8x [26.6, 35.6] | 22.2x [14.3, 34.5] |
| spin_shm_cpp | 95.2x [84.9, 106.7] | 69.4x [54.5, 88.3] | 60.0x [45.2, 79.5] |
| spin_udp_cpp | 47.3x [42.5, 52.6] | 39.6x [33.1, 47.5] | 35.2x [28.4, 43.6] |

時間、負載與 CPU 秒數：
```
07:24:04 existing_cpp.0.txt exit [0, 0] load 0.24755859375 cpu_s sender,receiver,signer,verifier [1.53, 1.9, 14.1, 13.08]
07:25:52 existing_py.0.txt exit [0, 0] load 0.2158203125 cpu_s sender,receiver,signer,verifier [2.8, 6.19, 13.46, 12.29]
07:27:35 fast_shm_cpp.0.txt exit [0, 0] load 0.138671875 cpu_s sender,receiver,signer,verifier [11.4, 10.22]
07:29:18 fast_shm_py.0.txt exit [0, 0] load 0.4072265625 cpu_s sender,receiver,signer,verifier [14.18, 10.98]
07:31:00 fast_udp_cpp.0.txt exit [0, 0] load 0.2060546875 cpu_s sender,receiver,signer,verifier [12.64, 11.65]
07:32:43 spin_shm_cpp.0.txt exit [0, 0] load 1.66455078125 cpu_s sender,receiver,signer,verifier [103.38, 102.61]
07:34:26 spin_udp_cpp.0.txt exit [0, 0] load 1.9306640625 cpu_s sender,receiver,signer,verifier [103.73, 102.61]
07:36:08 spin_udp_cpp.1.txt exit [0, 0] load 1.98974609375 cpu_s sender,receiver,signer,verifier [103.82, 102.64]
07:37:51 spin_shm_cpp.1.txt exit [0, 0] load 2.0 cpu_s sender,receiver,signer,verifier [103.51, 102.64]
07:39:34 fast_udp_cpp.1.txt exit [0, 0] load 0.60888671875 cpu_s sender,receiver,signer,verifier [15.06, 17.81]
07:41:16 fast_shm_py.1.txt exit [0, 0] load 0.3759765625 cpu_s sender,receiver,signer,verifier [14.21, 14.11]
07:42:59 fast_shm_cpp.1.txt exit [0, 0] load 0.36572265625 cpu_s sender,receiver,signer,verifier [9.65, 9.1]
07:44:47 existing_py.1.txt exit [0, 0] load 0.14990234375 cpu_s sender,receiver,signer,verifier [3.54, 7.53, 15.4, 14.73]
07:46:35 existing_cpp.1.txt exit [0, 0] load 0.302734375 cpu_s sender,receiver,signer,verifier [1.84, 2.31, 16.04, 14.89]
07:48:23 existing_cpp.2.txt exit [0, 0] load 0.1943359375 cpu_s sender,receiver,signer,verifier [1.64, 2.17, 15.04, 13.92]
07:50:11 existing_py.2.txt exit [0, 0] load 0.2646484375 cpu_s sender,receiver,signer,verifier [2.92, 6.95, 14.42, 13.24]
07:51:54 fast_shm_cpp.2.txt exit [0, 0] load 0.37109375 cpu_s sender,receiver,signer,verifier [14.67, 17.25]
07:53:37 fast_shm_py.2.txt exit [0, 0] load 0.31396484375 cpu_s sender,receiver,signer,verifier [18.56, 18.04]
07:55:19 fast_udp_cpp.2.txt exit [0, 0] load 0.43994140625 cpu_s sender,receiver,signer,verifier [16.33, 14.95]
07:57:02 spin_shm_cpp.2.txt exit [0, 0] load 1.73193359375 cpu_s sender,receiver,signer,verifier [103.33, 102.59]
07:58:45 spin_udp_cpp.2.txt exit [0, 0] load 1.95263671875 cpu_s sender,receiver,signer,verifier [103.51, 102.39]
08:00:27 spin_udp_cpp.3.txt exit [0, 0] load 1.99462890625 cpu_s sender,receiver,signer,verifier [103.59, 102.37]
08:02:10 spin_shm_cpp.3.txt exit [0, 0] load 2.0732421875 cpu_s sender,receiver,signer,verifier [103.41, 102.67]
08:03:53 fast_udp_cpp.3.txt exit [0, 0] load 0.55517578125 cpu_s sender,receiver,signer,verifier [13.61, 12.56]
08:05:35 fast_shm_py.3.txt exit [0, 0] load 0.3583984375 cpu_s sender,receiver,signer,verifier [15.22, 15.6]
08:07:18 fast_shm_cpp.3.txt exit [0, 0] load 0.35302734375 cpu_s sender,receiver,signer,verifier [14.6, 15.55]
08:09:06 existing_py.3.txt exit [0, 0] load 0.28955078125 cpu_s sender,receiver,signer,verifier [3.09, 7.33, 14.8, 14.06]
08:10:54 existing_cpp.3.txt exit [0, 0] load 0.228515625 cpu_s sender,receiver,signer,verifier [1.62, 2.08, 14.8, 13.68]
08:12:42 existing_cpp.4.txt exit [0, 0] load 0.45849609375 cpu_s sender,receiver,signer,verifier [1.83, 2.13, 14.87, 14.2]
08:14:30 existing_py.4.txt exit [0, 0] load 0.24658203125 cpu_s sender,receiver,signer,verifier [3.23, 7.24, 15.0, 14.15]
08:16:13 fast_shm_cpp.4.txt exit [0, 0] load 0.0751953125 cpu_s sender,receiver,signer,verifier [10.17, 11.15]
08:17:56 fast_shm_py.4.txt exit [0, 0] load 0.10986328125 cpu_s sender,receiver,signer,verifier [11.68, 12.4]
08:19:38 fast_udp_cpp.4.txt exit [0, 0] load 0.28662109375 cpu_s sender,receiver,signer,verifier [12.83, 12.02]
08:21:21 spin_shm_cpp.4.txt exit [0, 0] load 1.6796875 cpu_s sender,receiver,signer,verifier [103.44, 102.63]
08:23:04 spin_udp_cpp.4.txt exit [0, 0] load 2.009765625 cpu_s sender,receiver,signer,verifier [103.86, 102.68]
```

### irregular

| condition | round | n | lost | p50 | p95 | p99 | max (us) |
|---|---|---|---|---|---|---|---|
| existing_cpp | 0 | 3000 | 0 | 2738.2 | 3449.4 | 4177.1 | 71719.2 |
| existing_cpp | 1 | 3000 | 0 | 3016.2 | 3815.9 | 4647.1 | 10570.6 |
| existing_cpp | 2 | 3000 | 0 | 2926.7 | 3652.6 | 4025.8 | 7796.0 |
| existing_cpp | 3 | 3000 | 0 | 2827.5 | 3625.9 | 4298.6 | 10403.7 |
| existing_cpp | 4 | 3000 | 0 | 2454.8 | 3132.8 | 3598.4 | 14940.4 |
| fast_shm_cpp | 0 | 3000 | 0 | 177.9 | 285.3 | 342.0 | 28371.9 |
| fast_shm_cpp | 1 | 3000 | 0 | 189.5 | 297.1 | 366.1 | 2212.6 |
| fast_shm_cpp | 2 | 3000 | 0 | 202.5 | 309.1 | 370.9 | 2713.6 |
| fast_shm_cpp | 3 | 3000 | 0 | 227.4 | 344.9 | 432.8 | 3151.1 |
| fast_shm_cpp | 4 | 3000 | 0 | 198.2 | 298.9 | 367.0 | 1913.9 |
| fast_udp_cpp | 0 | 3000 | 0 | 206.8 | 313.4 | 370.1 | 1542.9 |
| fast_udp_cpp | 1 | 3000 | 0 | 189.9 | 294.1 | 357.9 | 2366.6 |
| fast_udp_cpp | 2 | 3000 | 0 | 208.4 | 324.1 | 411.9 | 2143.2 |
| fast_udp_cpp | 3 | 3000 | 0 | 245.6 | 388.5 | 621.0 | 9897.2 |
| fast_udp_cpp | 4 | 3000 | 0 | 218.4 | 316.6 | 370.8 | 2524.4 |
| spin_shm_cpp | 0 | 3000 | 0 | 34.7 | 55.5 | 77.6 | 1784.0 |
| spin_shm_cpp | 1 | 3000 | 0 | 32.5 | 53.9 | 76.9 | 983.3 |
| spin_shm_cpp | 2 | 3000 | 0 | 38.9 | 61.3 | 95.3 | 1930.6 |
| spin_shm_cpp | 3 | 3000 | 0 | 29.1 | 47.3 | 64.1 | 815.6 |
| spin_shm_cpp | 4 | 3000 | 0 | 27.1 | 43.1 | 84.6 | 2044.5 |

Speed-up over existing_cpp: geometric mean of the per-round ratios [95% interval]

| condition | p50 | p95 | p99 |
|---|---|---|---|
| fast_shm_cpp | 14.0x [12.1, 16.2] | 11.5x [10.3, 12.9] | 11.0x [9.5, 12.8] |
| fast_udp_cpp | 13.1x [10.9, 15.6] | 10.8x [9.2, 12.7] | 9.9x [7.4, 13.3] |
| spin_shm_cpp | 86.5x [75.5, 99.2] | 68.1x [59.6, 77.7] | 52.3x [40.4, 67.7] |

時間、負載與 CPU 秒數：
```
08:23:45 existing_cpp.0.txt exit [0, 0] load 1.306640625 cpu_s sender,receiver,signer,verifier [0.6, 0.71, 5.01, 4.74]
08:24:18 fast_shm_cpp.0.txt exit [0, 0] load 0.875 cpu_s sender,receiver,signer,verifier [9.09, 5.38]
08:24:51 fast_udp_cpp.0.txt exit [0, 0] load 0.58251953125 cpu_s sender,receiver,signer,verifier [9.26, 5.42]
08:25:24 spin_shm_cpp.0.txt exit [0, 0] load 1.2109375 cpu_s sender,receiver,signer,verifier [33.05, 32.58]
08:25:57 spin_shm_cpp.1.txt exit [0, 0] load 1.52294921875 cpu_s sender,receiver,signer,verifier [33.01, 32.58]
08:26:30 fast_udp_cpp.1.txt exit [0, 0] load 0.98388671875 cpu_s sender,receiver,signer,verifier [9.26, 5.44]
08:27:03 fast_shm_cpp.1.txt exit [0, 0] load 0.65283203125 cpu_s sender,receiver,signer,verifier [9.09, 5.37]
08:27:41 existing_cpp.1.txt exit [0, 0] load 0.7255859375 cpu_s sender,receiver,signer,verifier [0.65, 0.77, 5.51, 5.11]
08:28:19 existing_cpp.2.txt exit [0, 0] load 0.47314453125 cpu_s sender,receiver,signer,verifier [0.64, 0.76, 5.35, 5.11]
08:28:52 fast_shm_cpp.2.txt exit [0, 0] load 0.662109375 cpu_s sender,receiver,signer,verifier [9.06, 5.36]
08:29:24 fast_udp_cpp.2.txt exit [0, 0] load 0.56005859375 cpu_s sender,receiver,signer,verifier [9.31, 5.45]
08:29:57 spin_shm_cpp.2.txt exit [0, 0] load 1.12841796875 cpu_s sender,receiver,signer,verifier [33.02, 32.57]
08:30:30 spin_shm_cpp.3.txt exit [0, 0] load 1.5830078125 cpu_s sender,receiver,signer,verifier [33.02, 32.69]
08:31:03 fast_udp_cpp.3.txt exit [0, 0] load 1.291015625 cpu_s sender,receiver,signer,verifier [9.27, 5.4]
08:31:36 fast_shm_cpp.3.txt exit [0, 0] load 0.91748046875 cpu_s sender,receiver,signer,verifier [9.03, 5.37]
08:32:14 existing_cpp.3.txt exit [0, 0] load 0.517578125 cpu_s sender,receiver,signer,verifier [0.6, 0.73, 5.24, 4.89]
08:32:52 existing_cpp.4.txt exit [0, 0] load 0.49853515625 cpu_s sender,receiver,signer,verifier [0.54, 0.64, 4.57, 4.23]
08:33:25 fast_shm_cpp.4.txt exit [0, 0] load 0.53515625 cpu_s sender,receiver,signer,verifier [9.05, 5.33]
08:33:58 fast_udp_cpp.4.txt exit [0, 0] load 0.55810546875 cpu_s sender,receiver,signer,verifier [9.21, 5.39]
08:34:31 spin_shm_cpp.4.txt exit [0, 0] load 1.19775390625 cpu_s sender,receiver,signer,verifier [32.95, 32.52]
```

## 主機二（GitHub Actions 主機，執行 51534424535）
```
Linux runnervmdxvd2 7.0.0-1020-azure #21~24.04.2-Ubuntu SMP PREEMPT Tue Nov 10 01:36:36 UTC 2026 x86_64 x86_64 x86_64 GNU/Linux
Architecture:                            x86_64
CPU(s):                                  4
Model name:                              AMD EPYC 9V74 80-Core Processor
Thread(s) per core:                      2
Hypervisor vendor:                       Microsoft
Mem:            15Gi       876Mi        14Gi        41Mi       805Mi        14Gi
 07:19:45 up 3 min,  0 users,  load average: 3.45, 1.54, 0.59
```

| condition | round | n | lost | p50 | p95 | p99 | max (us) |
|---|---|---|---|---|---|---|---|
| wg_existing_cpp | 0 | 10000 | 0 | 1129.4 | 1224.2 | 1451.4 | 3119.0 |
| wg_existing_cpp | 1 | 10000 | 0 | 1178.6 | 1488.1 | 1776.7 | 3352.2 |
| wg_existing_cpp | 2 | 10000 | 0 | 1422.4 | 1789.6 | 1975.2 | 5752.3 |
| wg_existing_cpp | 3 | 10000 | 0 | 1146.9 | 1419.1 | 1590.0 | 2823.9 |
| wg_existing_cpp | 4 | 10000 | 0 | 1172.5 | 1547.8 | 1704.8 | 3057.0 |
| ipsec_existing_cpp | 0 | 10000 | 0 | 1039.0 | 1243.2 | 1639.1 | 4982.2 |
| ipsec_existing_cpp | 1 | 10000 | 0 | 1057.0 | 1353.1 | 1585.1 | 3968.3 |
| ipsec_existing_cpp | 2 | 10000 | 0 | 1222.6 | 1652.2 | 1884.4 | 4142.6 |
| ipsec_existing_cpp | 3 | 10000 | 0 | 1054.5 | 1298.8 | 1487.4 | 3028.6 |
| ipsec_existing_cpp | 4 | 10000 | 0 | 1065.5 | 1400.0 | 1560.4 | 2802.9 |
| wg_fast_cpp | 0 | 10000 | 0 | 174.8 | 226.0 | 285.8 | 2283.7 |
| wg_fast_cpp | 1 | 10000 | 0 | 163.5 | 188.4 | 201.8 | 2840.1 |
| wg_fast_cpp | 2 | 10000 | 0 | 175.1 | 218.4 | 280.7 | 2126.8 |
| wg_fast_cpp | 3 | 10000 | 0 | 168.2 | 201.8 | 232.6 | 2289.6 |
| wg_fast_cpp | 4 | 10000 | 0 | 167.4 | 200.6 | 244.1 | 2047.3 |
| kwg_fast_cpp | 0 | 10000 | 0 | 112.3 | 950.6 | 1926.6 | 2976.2 |
| kwg_fast_cpp | 1 | 10000 | 0 | 125.7 | 1290.0 | 1336.0 | 3517.3 |
| kwg_fast_cpp | 2 | 10000 | 0 | 108.2 | 651.9 | 1648.1 | 2789.2 |
| kwg_fast_cpp | 3 | 10000 | 0 | 115.3 | 687.7 | 1680.1 | 2812.9 |
| kwg_fast_cpp | 4 | 10000 | 0 | 112.4 | 1346.7 | 1383.2 | 3364.5 |
| kwg_spin_cpp | 0 | 10000 | 0 | 102.2 | 1102.5 | 1121.3 | 4147.9 |
| kwg_spin_cpp | 1 | 10000 | 0 | 91.6 | 967.3 | 1916.9 | 4959.1 |
| kwg_spin_cpp | 2 | 10000 | 0 | 98.6 | 848.7 | 1824.0 | 4622.3 |
| kwg_spin_cpp | 3 | 10000 | 0 | 88.0 | 676.2 | 1654.8 | 3665.9 |
| kwg_spin_cpp | 4 | 10000 | 0 | 87.4 | 266.0 | 2259.5 | 5248.1 |
| ipsec_fast_cpp | 0 | 10000 | 0 | 71.4 | 129.3 | 162.0 | 422.2 |
| ipsec_fast_cpp | 1 | 10000 | 0 | 64.2 | 120.0 | 131.4 | 198.2 |
| ipsec_fast_cpp | 2 | 10000 | 0 | 68.9 | 128.1 | 147.3 | 474.6 |
| ipsec_fast_cpp | 3 | 10000 | 0 | 64.1 | 121.0 | 130.7 | 214.1 |
| ipsec_fast_cpp | 4 | 10000 | 0 | 64.9 | 122.0 | 134.3 | 194.8 |
| ipsec_spin_cpp | 0 | 10000 | 0 | 55.9 | 70.1 | 80.7 | 2942.2 |
| ipsec_spin_cpp | 1 | 10000 | 0 | 53.0 | 62.8 | 70.8 | 2946.9 |
| ipsec_spin_cpp | 2 | 10000 | 0 | 55.1 | 67.9 | 78.2 | 2950.9 |
| ipsec_spin_cpp | 3 | 10000 | 0 | 52.9 | 62.9 | 69.1 | 2835.0 |
| ipsec_spin_cpp | 4 | 10000 | 0 | 52.5 | 62.8 | 67.8 | 2956.1 |
| wire_spin_cpp | 0 | 10000 | 0 | 42.1 | 51.3 | 56.7 | 238.9 |
| wire_spin_cpp | 1 | 10000 | 0 | 41.6 | 49.7 | 55.8 | 132.0 |
| wire_spin_cpp | 2 | 10000 | 0 | 41.9 | 52.3 | 57.2 | 191.2 |
| wire_spin_cpp | 3 | 10000 | 0 | 41.2 | 49.1 | 55.2 | 90.9 |
| wire_spin_cpp | 4 | 10000 | 0 | 41.5 | 48.2 | 53.1 | 171.7 |

Speed-up over wg_existing_cpp: geometric mean of the per-round ratios [95% interval]

| condition | p50 | p95 | p99 |
|---|---|---|---|
| ipsec_existing_cpp | 1.1x [1.1, 1.1] | 1.1x [1.0, 1.1] | 1.0x [0.9, 1.2] |
| wg_fast_cpp | 7.1x [6.4, 7.9] | 7.2x [5.8, 8.8] | 6.8x [5.4, 8.7] |
| kwg_fast_cpp | 10.5x [8.9, 12.4] | 1.6x [1.0, 2.6] | 1.1x [0.8, 1.4] |
| kwg_spin_cpp | 12.9x [11.4, 14.6] | 2.1x [1.0, 4.6] | 1.0x [0.8, 1.3] |
| ipsec_fast_cpp | 18.1x [16.1, 20.4] | 12.0x [10.0, 14.3] | 12.0x [9.7, 14.8] |
| ipsec_spin_cpp | 22.4x [20.0, 25.0] | 22.7x [18.7, 27.6] | 23.1x [19.3, 27.7] |
| wire_spin_cpp | 28.9x [25.8, 32.5] | 29.6x [25.0, 35.0] | 30.4x [26.3, 35.1] |

Speed-up over ipsec_existing_cpp: geometric mean of the per-round ratios [95% interval]

| condition | p50 | p95 | p99 |
|---|---|---|---|
| wg_existing_cpp | 0.9x [0.9, 0.9] | 0.9x [0.9, 1.0] | 1.0x [0.9, 1.1] |
| wg_fast_cpp | 6.4x [6.0, 6.9] | 6.7x [5.7, 7.8] | 6.6x [5.7, 7.6] |
| kwg_fast_cpp | 9.5x [8.3, 10.8] | 1.5x [0.9, 2.4] | 1.0x [0.8, 1.3] |
| kwg_spin_cpp | 11.6x [10.5, 12.8] | 2.0x [1.0, 4.1] | 1.0x [0.7, 1.3] |
| ipsec_fast_cpp | 16.3x [14.9, 17.8] | 11.1x [9.8, 12.7] | 11.6x [10.4, 12.9] |
| ipsec_spin_cpp | 20.2x [18.6, 21.8] | 21.2x [18.4, 24.5] | 22.2x [20.5, 24.1] |
| wire_spin_cpp | 26.1x [24.0, 28.3] | 27.6x [24.4, 31.2] | 29.3x [26.7, 32.1] |

時間、負載與 CPU 秒數：
```
07:21:37 wg_existing_cpp.0.txt exit [0, 0] load 1.0361328125 cpu_s sender,receiver,signer,verifier [0.72, 0.69, 8.29, 6.14]
07:23:25 ipsec_existing_cpp.0.txt exit [0, 0] load 0.3818359375 cpu_s sender,receiver,signer,verifier [0.73, 0.7, 8.06, 6.44]
07:25:13 wg_fast_cpp.0.txt exit [0, 0] load 0.17529296875 cpu_s sender,receiver,signer,verifier [7.96, 8.35]
07:26:55 kwg_fast_cpp.0.txt exit [0, 0] load 0.48779296875 cpu_s sender,receiver,signer,verifier [7.99, 19.78]
07:28:38 kwg_spin_cpp.0.txt exit [0, 0] load 1.95263671875 cpu_s sender,receiver,signer,verifier [103.27, 102.43]
07:30:21 ipsec_fast_cpp.0.txt exit [0, 0] load 0.44677734375 cpu_s sender,receiver,signer,verifier [7.92, 7.41]
07:32:03 ipsec_spin_cpp.0.txt exit [0, 0] load 1.771484375 cpu_s sender,receiver,signer,verifier [103.32, 102.54]
07:33:46 wire_spin_cpp.0.txt exit [0, 0] load 2.1181640625 cpu_s sender,receiver,signer,verifier [103.34, 102.51]
07:35:29 wire_spin_cpp.1.txt exit [0, 0] load 2.14697265625 cpu_s sender,receiver,signer,verifier [103.34, 102.51]
07:37:11 ipsec_spin_cpp.1.txt exit [0, 0] load 2.2255859375 cpu_s sender,receiver,signer,verifier [103.3, 102.52]
07:38:54 ipsec_fast_cpp.1.txt exit [0, 0] load 0.5986328125 cpu_s sender,receiver,signer,verifier [8.24, 7.27]
07:40:37 kwg_spin_cpp.1.txt exit [0, 0] load 1.86279296875 cpu_s sender,receiver,signer,verifier [103.28, 102.54]
07:42:19 kwg_fast_cpp.1.txt exit [0, 0] load 0.48779296875 cpu_s sender,receiver,signer,verifier [9.94, 19.75]
07:44:02 wg_fast_cpp.1.txt exit [0, 0] load 0.29443359375 cpu_s sender,receiver,signer,verifier [7.58, 8.65]
07:45:50 ipsec_existing_cpp.1.txt exit [0, 0] load 0.2177734375 cpu_s sender,receiver,signer,verifier [0.76, 0.73, 8.27, 6.54]
07:47:38 wg_existing_cpp.1.txt exit [0, 0] load 0.1884765625 cpu_s sender,receiver,signer,verifier [0.77, 0.72, 8.45, 6.7]
07:49:26 wg_existing_cpp.2.txt exit [0, 0] load 0.298828125 cpu_s sender,receiver,signer,verifier [0.93, 0.86, 9.79, 7.82]
07:51:13 ipsec_existing_cpp.2.txt exit [0, 0] load 0.263671875 cpu_s sender,receiver,signer,verifier [0.89, 0.85, 9.57, 7.04]
07:52:56 wg_fast_cpp.2.txt exit [0, 0] load 0.24462890625 cpu_s sender,receiver,signer,verifier [8.05, 8.23]
07:54:39 kwg_fast_cpp.2.txt exit [0, 0] load 0.33740234375 cpu_s sender,receiver,signer,verifier [7.55, 19.38]
07:56:21 kwg_spin_cpp.2.txt exit [0, 0] load 1.9140625 cpu_s sender,receiver,signer,verifier [103.26, 102.44]
07:58:04 ipsec_fast_cpp.2.txt exit [0, 0] load 0.57470703125 cpu_s sender,receiver,signer,verifier [8.68, 7.57]
07:59:47 ipsec_spin_cpp.2.txt exit [0, 0] load 1.7822265625 cpu_s sender,receiver,signer,verifier [103.31, 102.54]
08:01:29 wire_spin_cpp.2.txt exit [0, 0] load 2.09912109375 cpu_s sender,receiver,signer,verifier [103.35, 102.51]
08:03:12 wire_spin_cpp.3.txt exit [0, 0] load 2.06103515625 cpu_s sender,receiver,signer,verifier [103.34, 102.51]
08:04:55 ipsec_spin_cpp.3.txt exit [0, 0] load 2.060546875 cpu_s sender,receiver,signer,verifier [103.29, 102.52]
08:06:37 ipsec_fast_cpp.3.txt exit [0, 0] load 0.4912109375 cpu_s sender,receiver,signer,verifier [8.16, 7.16]
08:08:20 kwg_spin_cpp.3.txt exit [0, 0] load 2.05859375 cpu_s sender,receiver,signer,verifier [103.26, 102.37]
08:10:03 kwg_fast_cpp.3.txt exit [0, 0] load 0.921875 cpu_s sender,receiver,signer,verifier [7.85, 19.23]
08:11:46 wg_fast_cpp.3.txt exit [0, 0] load 0.37744140625 cpu_s sender,receiver,signer,verifier [7.87, 7.19]
08:13:33 ipsec_existing_cpp.3.txt exit [0, 0] load 0.310546875 cpu_s sender,receiver,signer,verifier [0.75, 0.72, 8.28, 6.35]
08:15:21 wg_existing_cpp.3.txt exit [0, 0] load 0.20751953125 cpu_s sender,receiver,signer,verifier [0.75, 0.7, 8.17, 6.52]
08:17:09 wg_existing_cpp.4.txt exit [0, 0] load 0.30712890625 cpu_s sender,receiver,signer,verifier [0.78, 0.73, 8.51, 6.72]
08:18:57 ipsec_existing_cpp.4.txt exit [0, 0] load 0.1650390625 cpu_s sender,receiver,signer,verifier [0.76, 0.7, 8.52, 6.35]
08:20:40 wg_fast_cpp.4.txt exit [0, 0] load 0.17578125 cpu_s sender,receiver,signer,verifier [7.35, 7.32]
08:22:22 kwg_fast_cpp.4.txt exit [0, 0] load 0.2568359375 cpu_s sender,receiver,signer,verifier [7.67, 19.59]
08:24:05 kwg_spin_cpp.4.txt exit [0, 0] load 1.8583984375 cpu_s sender,receiver,signer,verifier [103.28, 102.37]
08:25:48 ipsec_fast_cpp.4.txt exit [0, 0] load 0.56787109375 cpu_s sender,receiver,signer,verifier [7.57, 7.02]
08:27:30 ipsec_spin_cpp.4.txt exit [0, 0] load 1.90771484375 cpu_s sender,receiver,signer,verifier [103.29, 102.52]
08:29:13 wire_spin_cpp.4.txt exit [0, 0] load 2.15625 cpu_s sender,receiver,signer,verifier [103.34, 102.5]
```

線路檢查（`tunnel_check.sh`）：
```
wire: 497 packets, not ESP or IKE: 497, identity names in clear: 2
ipsec: 630 packets, not ESP or IKE: 0, identity names in clear: 0
peer policies left without charon: 0
ping: connect: Operation not permitted
3 packets transmitted, 0 received, 100% packet loss, time 412ms
down: plaintext packets on the link: 0
```
