"""用法：python3 scenarios.py <情境名稱>；每個情境需使用各自的 ROS_DOMAIN_ID。"""
import os, signal, subprocess, sys, time
from harness import KEYS, Bench, log, qos

KILL, INT, TERM = signal.SIGKILL, signal.SIGINT, signal.SIGTERM
SHIM = {'LD_PRELOAD': '/tmp/clock_shim.so'}


def transport():
    return 'UDP only' if 'FASTRTPS_DEFAULT_PROFILES_FILE' in os.environ else 'default transports'


def signer_restart(n, hz, sig):
    """R1：只重啟 signer。kill 後不間斷地送 raw，看拒收何時開始、持續多久、何時恢復。"""
    b = Bench(f'signer_restart n={n} hz={hz} {sig.name}')
    s, v = b.signer(), b.verifier(); b.wait_match()
    b.send(n, hz); time.sleep(.3)
    H = max(e[1] for e in b.events)
    log('  重啟前:', b.codes(b.events), 'highest seq H =', H)
    rc = s.kill(sig); t = time.time(); s = b.signer()
    while time.time() - t < 60 and not any(e[2] == 0 for e in b.since(t)): b.send(1, hz)
    b.send(10, hz); time.sleep(.3)
    ev = b.since(t)
    rej = [e for e in ev if e[2] == 5]; ok = [e for e in ev if e[2] == 0]
    log(f'  signer exit={rc}; 重啟後:', b.codes(ev), 'signer log errors:', s.output())
    log(f'  拒收 seq {rej[0][1]}..{rej[-1][1]} 共 {len(rej)} 筆; 首次恢復 seq={ok[0][1]}')
    log(f'  kill 後 {rej[0][0] - t:.2f}s 收到第一筆拒收, {ok[0][0] - t:.2f}s 恢復; '
        f'拒收歷時 {ok[0][0] - rej[0][0]:.2f}s, (H+1)/rate={(H + 1) / hz:.2f}s')
    b.close()


def signer_restart_then_verifier():
    """R1b：拒收期間重啟 verifier 是否立刻恢復。"""
    b = Bench('signer_restart_then_verifier')
    s, v = b.signer(), b.verifier(); b.wait_match()
    b.send(200, 50); s.kill(); s = b.signer(); b.signer_ready()
    t = time.time(); b.send(20, 50); time.sleep(.3)
    log('  signer 重啟後:', b.codes(b.since(t)))
    v.kill(); v = b.verifier(); b.verifier_ready()
    t = time.time(); b.send(20, 50); time.sleep(.3)
    log('  再重啟 verifier 後:', b.codes(b.since(t)), 'seq', [e[1] for e in b.since(t)][:3], '...')
    b.close()


def signer_restart_gaps():
    """R1c：重啟前視窗內有缺號（過期而未登錄）時，新 session 是否零星放行。"""
    b = Bench('signer_restart_gaps')
    s, v = b.signer(), b.verifier(); b.wait_match()
    b.send(80, 50)
    v.p.send_signal(signal.SIGSTOP); b.send(5, 50); time.sleep(.8); v.p.send_signal(signal.SIGCONT)
    time.sleep(.3); b.send(20, 50); time.sleep(.3)
    gaps = [e[1] for e in b.events if e[2] != 0]
    log('  重啟前:', b.codes(b.events), '未登錄 seq:', gaps, 'highest:', max(e[1] for e in b.events))
    s.kill(); t = time.time(); s = b.signer(); b.signer_ready(); b.send(115, 50); time.sleep(.3); ev = b.since(t)
    log('  重啟後:', b.codes(ev), '放行 seq:', [e[1] for e in ev if e[2] == 0])
    b.close()


def verifier_restart(ttl, cycles, sig=KILL, udp=False):
    """R2：只重啟 verifier，攻擊者每 5 ms 重送「已被舊 verifier 接受」的最新訊息。"""
    if udp: os.environ['FASTRTPS_DEFAULT_PROFILES_FILE'] = '/src/review/restart/udp_only.xml'
    b = Bench(f'verifier_restart ttl={ttl}ms cycles={cycles} {sig.name} {transport()}')
    s, v = b.signer(ttl_ms=ttl), b.verifier(); b.wait_match()
    ready, wins = [], 0
    for _ in range(cycles):
        b.send(10, 50); time.sleep(.05)
        done = {e[1] for e in b.events if e[2] == 0}
        victim = [m for _, m in b.signed if m.sequence in done][-1]
        t0 = time.time(); v.kill(sig); v = b.verifier()
        while time.time() - t0 < 1.5:
            b.inject.publish(victim); time.sleep(.005)
        ev = b.since(t0)
        dup = [e for e in ev if e[2] == 0 and e[1] == victim.sequence]
        ready.append(ev[0][0] - t0 if ev else None)
        try: b.verifier_ready(timeout=8)
        except TimeoutError: log('    8s 內未恢復通訊, 改用 SIGINT 重啟'); v.kill(INT); v = b.verifier(); b.verifier_ready()
        wins += bool(dup)
        if dup: log(f'    seq={victim.sequence} 第二次被接受, age={dup[0][3] / 1e6:.0f}ms')
    r = sorted(x for x in ready if x is not None)
    if r: log(f'  {sig.name} 到新 verifier 首個 event (s): min={r[0]:.3f} median={r[len(r) // 2]:.3f} max={r[-1]:.3f}')
    log(f'  1.5s 內有 event 的次數 {len(r)}/{cycles}')
    log(f'  重放成功 {wins}/{cycles} 次; 全程結果碼 {b.codes(b.events)}')
    x = [x for _, x in b.verified]
    log(f'  /cmd_vel/verified 重複執行的指令數: {len(x) - len(set(x))}')
    b.close()


def verifier_overlap():
    """R2b：舊 verifier 結束前就啟動新的（滾動重啟／熱備援），預設 TTL。"""
    b = Bench('verifier_overlap ttl=500ms')
    s, v = b.signer(), b.verifier(); b.wait_match()
    b.send(20, 20)
    v2 = b.verifier(); b.verifier_ready(2)
    n0 = len(b.verified); b.send(10, 20); time.sleep(.2)
    log('  重疊期間送 10 筆, /cmd_vel/verified 收到', len(b.verified) - n0, '筆')
    b.close()


def downtime_loss():
    """R2c：verifier 停機期間的訊息是否補送給新實例。"""
    b = Bench('downtime_loss')
    s, v = b.signer(ttl_ms=60000), b.verifier(); b.wait_match()
    b.send(20, 50); time.sleep(.2); v.kill()
    t = time.time(); b.send(20, 50); v = b.verifier(); b.verifier_ready(); time.sleep(1)
    late = b.since(t)
    b.send(10, 50); time.sleep(.3)
    log(f'  停機期間送 20 筆 (TTL 60s, 排除過期因素), 新 verifier 補收 {len(late)} 筆; 之後 10 筆:', b.codes(b.since(t)))
    s.kill(); b.send(20, 50); n = len(b.signed); s = b.signer(); time.sleep(4)
    log(f'  signer 停機期間送 20 筆 raw, 新 signer 補簽 {len(b.signed) - n} 筆')
    b.close()


def durability():
    """R2d：攻擊者用 TRANSIENT_LOCAL 預存訊息，能否讓 DDS 自動送給重啟後的 verifier。"""
    from rclpy.qos import DurabilityPolicy
    from ros2_pqc_interfaces.msg import SignedTwist
    b = Bench('durability')
    s, v = b.signer(ttl_ms=60000), b.verifier(); b.wait_match()
    b.send(10, 50); time.sleep(.2)
    v.kill()
    tl = b.node.create_publisher(SignedTwist, '/cmd_vel/signed', qos(100, DurabilityPolicy.TRANSIENT_LOCAL))
    for _, m in b.signed: tl.publish(m)
    t = time.time(); v = b.verifier(); b.verifier_ready(); time.sleep(3)
    log('  TRANSIENT_LOCAL 預存 10 筆, verifier 就緒後再等 3s 共收到', len(b.since(t)), '筆')
    t = time.time(); b.inject.publish(b.signed[-1][1]); time.sleep(.3)
    log('  對照: verifier 就緒後直接重送 1 筆:', b.codes(b.since(t)))
    for topic in ('/cmd_vel/raw', '/cmd_vel/signed', '/cmd_vel/verified', '/pqc/verify_event'):
        for i in b.node.get_publishers_info_by_topic(topic) + b.node.get_subscriptions_info_by_topic(topic):
            if i.node_name.startswith('ros2_pqc'):
                q = i.qos_profile
                log(f'  {topic} {i.node_name} {i.endpoint_type.name}: {q.reliability.name} {q.durability.name} '
                    f'lifespan={q.lifespan.nanoseconds} deadline={q.deadline.nanoseconds} liveliness={q.liveliness.name}')
    b.close()


def both_restart():
    """R3：兩者都重啟；以及順序不同、或舊 session 高序號訊息先到。"""
    b = Bench('both_restart')
    s, v = b.signer(), b.verifier(); b.wait_match(); b.send(150, 50); time.sleep(.2)
    s.kill(); v.kill(); s, v = b.signer(), b.verifier(); b.verifier_ready()
    t = time.time(); b.signer_ready(); b.send(20, 50); time.sleep(.3)
    log('  同時重啟, 無攻擊者:', b.codes(b.since(t)))
    b.send(130, 50)
    v.kill(); v = b.verifier(); b.verifier_ready(); b.send(1, 50); time.sleep(.2)   # 舊 signer 的一筆先到
    s.kill(); s = b.signer()
    t = time.time(); b.signer_ready(); b.send(20, 50); time.sleep(.3)
    log('  先重啟 verifier, 收到舊 signer 一筆, 再重啟 signer:', b.codes(b.since(t)))
    b.close()


def both_restart_poison(ttl):
    b = Bench(f'both_restart_poison ttl={ttl}ms')
    s, v = b.signer(ttl_ms=ttl), b.verifier(); b.wait_match(); b.send(200, 50); time.sleep(.1)
    m = b.signed[-1][1]; s.kill(); v.kill(); t = time.time()
    s, v = b.signer(ttl_ms=ttl), b.verifier()
    while time.time() - t < 4: b.inject.publish(m); time.sleep(.01)
    hit = [e for e in b.since(t) if e[1] == m.sequence and e[2] == 0]
    log(f'  重放舊 session seq={m.sequence}: 接受 {len(hit)} 次; 結果碼', b.codes(b.since(t)))
    t = time.time(); b.signer_ready(); b.send(220, 50); time.sleep(.3); ev = b.since(t)
    log('  新 session 約 220 筆:', b.codes(ev), '首個 OK seq =', next((e[1] for e in ev if e[2] == 0), None))
    b.close()


def clock_rollback():
    """R4：重啟時 verifier 時鐘倒退（例如無 RTC 主機開機、NTP 尚未同步），預設 TTL。"""
    b = Bench('clock_rollback ttl=500ms')
    f = f'/tmp/off-{os.getpid()}'; open(f, 'w').write('0')
    env = {**SHIM, 'CLOCK_OFFSET_FILE': f}
    s, v = b.signer(), b.verifier(env); b.wait_match(); b.send(100, 50); time.sleep(.2); s.kill()
    old = [m for _, m in b.signed]; time.sleep(5)

    def replay(label):
        t = time.time()
        for m in old: b.inject.publish(m); time.sleep(.01)
        time.sleep(.3); log(f'  {label}:', b.codes(b.since(t)))
    replay('時鐘正常, 未重啟, 重放 100 筆 5s 前的訊息')
    open(f, 'w').write(str(-3600 * 10**9)); replay('時鐘倒退 1h, 未重啟')
    open(f, 'w').write('0'); v.kill(); v = b.verifier(env); b.verifier_ready(); replay('時鐘正常, 已重啟')
    open(f, 'w').write(str(-3600 * 10**9)); v.kill(); v = b.verifier(env); b.verifier_ready()
    n = len(b.verified); replay('時鐘倒退 1h, 已重啟'); log('  /cmd_vel/verified 新增', len(b.verified) - n, '筆')
    s = b.signer(); t = time.time(); b.signer_ready(); b.send(20, 50); time.sleep(.3)
    log('  其後新 signer session 約 20 筆:', b.codes(b.since(t)))
    b.close()


def keys_state():
    """R5：金鑰更換、啟動時檔案缺失、私鑰截斷。會改寫容器內 KEYS 的私有副本。"""
    import shutil
    k = f'/tmp/keys-{os.getpid()}'; shutil.copytree(KEYS, k)
    prv, trust = f'{k}/signer/mldsa44_private.key', f'{k}/trust/trust_store.yaml'
    P, T = {'private_key_path': prv}, {'trust_store_path': trust}
    gen = lambda: subprocess.run(['ros2', 'run', 'ros2_pqc_crypto', 'pqc_generate_demo_keys', '--keys-dir', k,
                                  '--overwrite'], check=True, capture_output=True)
    b = Bench('keys_state')
    s, v = b.signer(**P), b.verifier(**T); b.wait_match(); b.send(50, 50); time.sleep(.2)

    def probe(label, n=20):
        t = time.time(); c = len(b.signed); b.send(n, 50); time.sleep(.3)
        log(f'  {label}: signed={len(b.signed) - c}', b.codes(b.since(t)))
    probe('基準'); gen(); probe('執行中換鑰, 都不重啟')
    s.kill(); s = b.signer(**P); b.signer_ready(); probe('換鑰後只重啟 signer')
    v.kill(); v = b.verifier(**T); b.verifier_ready(); probe('換鑰後兩者都重啟')
    txt = open(trust).read(); open(trust, 'w').write(txt.replace('enabled: true', 'enabled: false'))
    probe('停用金鑰, verifier 未重啟'); v.kill(); v = b.verifier(**T); b.verifier_ready(); probe('停用金鑰, verifier 已重啟')
    open(trust, 'w').write(txt)
    os.rename(trust, trust + '.bak'); v.kill(); v = b.verifier(**T); b.verifier_ready(); probe('啟動時缺 trust store')
    log('   程序存活:', v.p.poll() is None, v.output()[:1]); os.rename(trust + '.bak', trust)
    probe('檔案恢復, 未再重啟'); v.kill(); v = b.verifier(**T); b.verifier_ready()
    os.rename(prv, prv + '.bak'); s.kill(); s = b.signer(**P); time.sleep(4); probe('啟動時缺私鑰')
    log('   程序存活:', s.p.poll() is None, s.output()[:1]); os.rename(prv + '.bak', prv)
    probe('私鑰恢復, 未再重啟')
    raw = open(prv, 'rb').read()
    for size in (0, 1000):
        open(prv, 'wb').write(raw[:size]); s.kill(); s = b.signer(**P); time.sleep(4)
        probe(f'私鑰截斷為 {size} bytes'); log('   signer log:', s.output()[:1])
    b.close()


def signals():
    """R6：各種結束訊號的離開碼與殘留的 /dev/shm。"""
    b = Bench('signals')
    for sig in (INT, TERM, KILL):
        for kind in ('signer', 'verifier'):
            p = getattr(b, kind)(); time.sleep(2)
            log(f'  {kind} {sig.name}: exit={p.kill(sig)}', [l for l in open(p.log) if 'Error' in l or 'Exception' in l][-1:])
    b.close()


def shm():
    b = Bench('shm（kill -9 殘留）')
    def usage():
        fs = os.listdir('/dev/shm'); return len(fs), sum(os.stat(f'/dev/shm/{f}').st_blocks * 512 for f in fs) // 1024
    log('  前 (檔案數, KiB):', usage())
    for i in range(3):
        ps = [b.verifier() for _ in range(5)]; time.sleep(3)
        for p in ps: p.kill()
        log(f'  累計 kill -9 {5 * (i + 1)} 次:', usage())
    v, s = b.verifier(), b.signer(); b.wait_match(); t = time.time(); b.send(20, 50); time.sleep(.3)
    log('  之後新啟動的節點:', b.codes(b.since(t)), usage())
    b.close()


def launch_crash():
    """R7：依 repo 的 app_sig.launch.py 啟動，kill -9 單一節點後是否重生、是否有停止指令。"""
    b = Bench('launch_crash')
    lf = open('/tmp/launch_crash.log', 'w')
    L = subprocess.Popen(['ros2', 'launch', 'ros2_pqc_bringup', 'app_sig.launch.py'], stdout=lf, stderr=lf,
                         start_new_session=True)
    time.sleep(5)
    kids = subprocess.run(['pgrep', '-P', str(L.pid), '-af', 'signer_node'], capture_output=True, text=True).stdout.split()
    log('  crash 前 verified:', len(b.verified)); os.kill(int(kids[0]), KILL); time.sleep(.5)
    n, t = len(b.verified), time.time(); time.sleep(8)
    log(f'  signer kill -9 後 8s: verified 新增 {len(b.verified) - n}, event 新增 {len(b.since(t))}, launch 存活 {L.poll() is None}')
    log('  ', [l.strip() for l in open('/tmp/launch_crash.log') if 'died' in l or 'respawn' in l])
    log('  最後一筆 verified 是否為 0 速度:', b.verified[-1][1] == 0.0, 'linear.x =', b.verified[-1][1])
    L.send_signal(INT); L.wait(15); b.close()


def ready_time(sig, udp=False):
    """R8：verifier 結束後立刻重啟，到雙向可通訊所需時間。"""
    if udp: os.environ['FASTRTPS_DEFAULT_PROFILES_FILE'] = '/src/review/restart/udp_only.xml'
    b = Bench(f"ready_time {sig.name} {transport()}")
    v = b.verifier(); b.verifier_ready(); out = []; t0 = time.time()
    while len(out) < 12 and time.time() - t0 < 75:
        v.kill(sig); t = time.time(); v = b.verifier()
        try: b.verifier_ready(timeout=30); out.append(time.time() - t - .3)
        except TimeoutError: out.append(float('inf'))
    log('  每次秒數:', [round(x, 2) for x in out])
    log(f'  n={len(out)} median={sorted(out)[len(out) // 2]:.2f} max={max(out):.2f} 超過 3s: {sum(x > 3 for x in out)}')
    b.close()


def stuck_probe():
    """R8b：kill -9 後卡住時，是哪一端卡住、能否自行恢復。"""
    b = Bench('stuck_probe'); v = b.verifier(); b.verifier_ready()
    for i in range(12):
        v.kill(); t = time.time(); v = b.verifier()
        try: b.verifier_ready(timeout=6)
        except TimeoutError: break
    else:
        log('  12 次 kill -9 都在 6s 內恢復'); b.close(); return
    log(f'  第 {i + 1} 次 kill -9 後 6s 未恢復; verifier 程序存活: {v.p.poll() is None}, errors: {v.output()}')
    fresh = subprocess.run([sys.executable, __file__, 'fresh'], capture_output=True, text=True, timeout=30).stdout
    log('  另開全新程序去探測同一個 verifier:', fresh.strip().splitlines()[-1])
    try: b.verifier_ready(timeout=40); log(f'  原程序於 {time.time() - t:.1f}s 恢復')
    except TimeoutError: log(f'  原程序等到 {time.time() - t:.1f}s 仍未恢復')
    v.kill(INT); t = time.time(); v = b.verifier()
    try: b.verifier_ready(timeout=10); log(f'  再正常重啟 verifier: {time.time() - t:.1f}s 恢復')
    except TimeoutError: log('  再正常重啟 verifier: 10s 內仍未恢復')
    log('  /dev/shm 檔數:', len(os.listdir('/dev/shm')))
    b.close()


def fresh():
    b = Bench('fresh'); t = time.time()
    try: b.verifier_ready(timeout=10); log(f'{time.time() - t:.1f}s 內可通訊')
    except TimeoutError: log('10s 內無法通訊')
    b.close()


RUN = {
    'r8e': stuck_probe, 'fresh': fresh,
    'r8a': lambda: ready_time(KILL), 'r8b': lambda: ready_time(INT),
    'r8c': lambda: ready_time(KILL, True), 'r8d': lambda: ready_time(INT, True),
    'r1a': lambda: signer_restart(200, 20, KILL), 'r1b': lambda: signer_restart(400, 50, KILL),
    'r1c': lambda: signer_restart(30, 20, KILL), 'r1d': lambda: signer_restart(100, 20, INT),
    'r1e': signer_restart_then_verifier, 'r1f': signer_restart_gaps,
    'r2a': lambda: verifier_restart(500, 15, INT), 'r2a2': lambda: verifier_restart(500, 15, KILL, True),
    'r2a3': lambda: verifier_restart(500, 6, KILL),
    'r2b': lambda: verifier_restart(1000, 8, INT), 'r2c': lambda: verifier_restart(5000, 6, KILL), 'r2d': verifier_overlap, 'r2e': downtime_loss, 'r2f': durability,
    'r3a': both_restart, 'r3b': lambda: both_restart_poison(500), 'r3c': lambda: both_restart_poison(5000),
    'r4': clock_rollback, 'r5': keys_state, 'r6a': signals, 'r6b': shm, 'r7': launch_crash,
}
# 與傳輸層無關的狀態測試改用 UDP，避免 R8 的共享記憶體卡住現象混入結果。
UDP = {'r1a', 'r1b', 'r1c', 'r1e', 'r1f', 'r2c', 'r2d', 'r2e', 'r2f', 'r3a', 'r3b', 'r3c', 'r4', 'r5'}
if __name__ == '__main__':
    if sys.argv[1] in UDP:
        os.environ['FASTRTPS_DEFAULT_PROFILES_FILE'] = '/src/review/restart/udp_only.xml'
    RUN[sys.argv[1]]()
