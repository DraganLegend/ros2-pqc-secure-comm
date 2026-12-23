#!/usr/bin/env python3
"""時間戳在未來的合法簽章會用掉 sequence：誰能觸發、停擺多久。三個版本都能執行。用法：future_seq.py <keys_dir>"""
from logic import S, T, Host, Signer, Verifier, adv, case, recover

FAR = 600


def setup():
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(1)
    v.feed(s.sign(0))
    adv(.1)
    return h, s, v


def forge(ahead, seq, x=9):
    """持有私鑰者任意指定時間戳與 sequence。"""
    k = Signer(Host(ahead * S))
    k.n._sequence = seq
    return k.sign(x)


print('-- 持有私鑰')
h, s, v = setup()
a = v.feed(forge(FAR, T[0] + FAR * S))
case('K1', f'時間戳與 sequence 都在未來 10 分鐘：{a}；之後正常命令：{recover(s, v, 7200, 5)}')
h, s, v = setup()
a = v.feed(forge(FAR, 2**64 - 1))
case('K2', f'時間戳在未來 10 分鐘，sequence 為最大值：{a}；之後正常命令：{recover(s, v, 7200, 5)}')
h, s, v = setup()
a = v.feed(forge(0, 2**64 - 1))
case('K3', f'時間戳正常，sequence 為最大值：{a}；之後正常命令：{recover(s, v, 7200, 5)}')

print('-- 沒有私鑰')
h, s, v = setup()
m = s.sign(9, raw_stamp=T[0] + FAR * S)
d = m.source_stamp.sec * S + m.source_stamp.nanosec - T[0]
case('N1', f'raw 的 DDS 來源時間寫成未來 10 分鐘：簽出的時間戳領先 {d / S:.0f} s，{v.feed(m)}；之後正常命令：{recover(s, v, 7200, 5)}')
h, s, v = setup()
m = s.sign(9)
v.feed(m)
adv(2)
r = [v.feed(m)]
s, v = Signer(h), Verifier(h)
adv(.2)
r.append(v.feed(m))
case('N2', f'時鐘都正常，重送舊錄音（原 verifier、兩端重啟後）：{r}；之後正常命令：{recover(s, v, 7200, 5)}')


def glitch():
    """signer 曾快 10 分鐘並被錄下一筆，之後校正。"""
    hs, hv = Host(FAR * S), Host()
    s, v = Signer(hs), Verifier(hv)
    adv(1)
    for _ in range(300):                                   # 修正前的 sequence 從 0 計數，先累積到 300
        m = s.sign(9)
    v.feed(m)
    hs.offset = 0
    adv(1)
    return hs, hv, s, v, m


hs, hv, s, v, m = glitch()
case('N3', f'signer 曾快 10 分鐘，校正未重啟，重送錄音：{v.feed(m)}；之後正常命令：{recover(s, v, 7200, 5)}')
hs, hv, s, v, m = glitch()
s, v = Signer(hs), Verifier(hv)
adv(.2)
a = v.feed(s.sign(0))
case('N4', f'  同上，但兩端都已重啟：正常命令 {a}；重送錄音 {v.feed(m)}；之後正常命令：{recover(s, v, 7200, 5)}')
