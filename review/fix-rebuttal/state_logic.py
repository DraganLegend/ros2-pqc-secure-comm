#!/usr/bin/env python3
"""時鐘狀態檔（91b753e 起預設開啟），模擬時鐘、真實檔案。1ded93d 為預設關閉的對照。用法：state_logic.py <keys_dir>"""
import os
import pathlib
import tempfile

from logic import S, T, Host, Signer, Verifier, adv, case, recover


def fresh():
    os.environ['ROS_HOME'] = tempfile.mkdtemp()


def save(v):
    v.n._save_clock_state()
    if getattr(v.n, '_clock_writer', None):
        v.n._clock_writer.join()


def path(v):
    return v.n._clock_state_path


def run(h, s, v, sec, hz=10, phase=0):
    """正常運作 sec 秒，每秒整存檔一次；回傳 (送出時的時鐘, 命令, 判定)。"""
    r = []
    for i in range(int(sec * hz)):
        if i % hz == phase:
            v.tick()
            save(v)
        m = s.sign(100 + i)
        r.append((T[0] + h.offset, m, v.feed(m)))
        adv(1 / hz)
    return r


def replay(h, v, rec):
    """依原節奏重送。"""
    ok = 0
    for at, m, _ in rec:
        if at > T[0] + h.offset:
            T[0] = at - h.offset
        ok += v.feed(m) == 'OK'
    return f'{ok}/{len(rec)}'


print('-- 停機期間時鐘倒退')
fresh()
h = Host()
s, v = Signer(h), Verifier(h)
adv(.2)
rec = run(h, s, v, 20)
h.offset -= 25 * S
v = Verifier(h)
case('C1', f'運作 20 s 後停止，時鐘倒退 25 s，依原節奏重放：{replay(h, v, rec)}')
for extra in (0, 5, 30):
    fresh()
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(.2)
    rec = run(h, s, v, 20)
    for i in range(extra * 10):                               # 這段期間的寫檔尚未落到磁碟
        m = s.sign(500 + i)
        rec.append((T[0] + h.offset, m, v.feed(m)))
        adv(.1)
    h.offset -= (25 + extra) * S
    v = Verifier(h)
    case('C2', f'最後一次存檔後又運作約 {.9 + extra:.1f} s 才斷電：重放 {replay(h, v, rec)}')

print('-- 檔案內容異常（重放的是倒退 5 s 前錄下的命令）')
NOW = str(T[0])
for name, text in (('空檔', ''), ('NUL', '\0' * 19), ('文字', 'garbage'), ('被截斷的數字', NOW[:7]), ('負數', '-5'),
                   ('400 位數', '9' * 400), ('5000 位數', '9' * 5000), ('遺失', None),
                   ('18 位數', NOW[:18]), ('20 位數', NOW + '0'), ('19 位數最大值', '9' * 19), ('結尾多換行', NOW + '\n')):
    fresh()
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(.2)
    rec = run(h, s, v, 5)
    if path(v) is None:
        print('（此版本預設關閉，略過）')
        break
    path(v).unlink()
    if text is not None:
        path(v).write_text(text)
    h.offset -= 8 * S
    try:
        v = Verifier(h)
        case('C3', f'{name}：重放 {replay(h, v, rec)}')
    except Exception as exc:
        case('C3', f'{name}：verifier 無法啟動，{type(exc).__name__}: {exc}')

print('-- 時鐘曾超前')


def ahead(sec):
    fresh()
    h = Host()
    s, v = Signer(h), Verifier(h)
    adv(.2)
    run(h, s, v, 3)
    h.offset = int(sec * S)
    rec = run(h, s, v, 2)
    h.offset = 0
    adv(1)
    v.tick()
    save(v)
    return h, v, rec


for sec, name in ((3600, '1 小時'), (73 * 365 * 86400, '73 年')):
    h, v, rec = ahead(sec)
    s, v = Signer(h), Verifier(h)
    adv(.2)
    case('C4', f'同機時鐘快 {name}（2 s）後校正，整機重開：{recover(s, v, 7200, 10)}')
h, v, rec = ahead(3600)
s, v = Signer(h), Verifier(h)
case('C5', f'同上（1 小時），未刪檔、未換 key_id：超前期間的錄音重放 {replay(h, v, rec)}')
h, v, rec = ahead(3600)
if path(v):
    path(v).unlink()
s, v = Signer(h), Verifier(h)
adv(.2)
a = v.feed(s.sign())
case('C5', f'同上，刪檔、未換 key_id：正常命令 {a}；錄音重放 {replay(h, v, rec)}')

print('-- 沒有時鐘電池、也沒有網路對時的機器人')
fresh()
h, out = Host(), []
T0 = T[0]
for up in (600, 600, 600, 1300, 600):
    h.offset = T0 - T[0]                                      # 每次開機時鐘都回到同一個值
    s, v = Signer(h), Verifier(h)
    adv(.2)
    r = [c for _, _, c in run(h, s, v, up, hz=2)]
    out.append(f'{up}s={r.count("OK") * 100 // len(r)}%')
case('C6', f'每次開機時鐘都回到同一時刻，各次運作時間與命令通過率：{" ".join(out)}')

fresh()
h = Host()
s, v = Signer(h), Verifier(h)
adv(.2)
run(h, s, v, 600, hz=2)
h.offset -= 700 * S
s, v = Signer(h), Verifier(h)
adv(.2)
a = {c for _, _, c in run(h, s, v, 30, hz=2)}
h.offset = 0
case('C7', f'開機時鐘落後約 700 s，30 s 後完成網路對時：對時前 {a}；對時後 {recover(s, v, 7200, 1)}')

print('-- 版本升級與接近 1970 年的時鐘')
fresh()
h = Host()
s, v = Signer(h), Verifier(h)
adv(.2)
rec = run(h, s, v, 5)
if path(v) is not None:
    path(v).write_text(str(T[0] + h.offset + S // 10))            # 91b753e 的寫法：不補零
    h.offset -= 8 * S
    v = Verifier(h)
    case('C8', f'91b753e 寫的檔案（{len(path(v).read_text())} 位數），升級後倒退 8 s：重放 {replay(h, v, rec)}')
    for zero in (False, True):
        fresh()
        h = Host(-T[0] + 3600 * S)                             # 時鐘為 1970-01-01 01:00
        s, v = Signer(h), Verifier(h)
        adv(.2)
        rec = run(h, s, v, 5)
        if not zero:
            path(v).write_text(str(T[0] + h.offset + S // 10))
        n = len(path(v).read_text())
        h.offset -= 8 * S
        v = Verifier(h)
        case('C8', f'時鐘在 1970 年，{"本版寫的" if zero else "91b753e 寫的"}檔案（{n} 位數），倒退 8 s：重放 {replay(h, v, rec)}')
