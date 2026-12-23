"""用法：match_matrix.py <輸出 csv> <lane> <每條件次數> <條件...>；條件交錯執行。"""
import csv, os, random, subprocess, sys, time
L = '/src/review/latency-rebuttal/'
#         period wait extra 筆數 profile
C = {'imm20hz': (50, 'pub', 0, 8, None), 'both20hz': (50, 'both', 0, 8, None),
     'imm5hz': (200, 'pub', 0, 4, None), 'imm100hz': (10, 'pub', 0, 30, None),
     'ack10': (50, 'pub', 0, 8, 'ack10'), 'ack200': (50, 'pub', 0, 8, 'ack200'),
     'single': (50, 'pub', 0, 1, None)}
out, lane, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]); conds = sys.argv[4:]
R = random.Random(lane); B = '/tmp/mp/build/match_probe'
with open(out, 'w', newline='') as h:
    w = csv.writer(h); w.writerow(['cond', 'rep', 'pub_match', 'sub_match', 'idx', 'sent', 'recv'])
    for rep in range(n):
        for c in R.sample(conds, len(conds)):
            per, wait, extra, cnt, prof = C[c]
            env = {**os.environ, 'ROS_DOMAIN_ID': str(100 + lane)}
            if prof: env['FASTRTPS_DEFAULT_PROFILES_FILE'] = f'/tmp/mp/{prof}.xml'
            flag = f'/dev/shm/mp_{lane}_{rep}_{c}'
            a = lambda role: subprocess.Popen([B, role, flag] + ([str(1500)] if role == 'sub' else [str(per), wait, str(extra), str(cnt)]), env=env, stdout=subprocess.PIPE, text=True)
            order = R.sample(['sub', 'pub'], 2); p = {order[0]: a(order[0])}; time.sleep(R.uniform(0, .03)); p[order[1]] = a(order[1])
            o = {k: v.communicate()[0].split('\n') for k, v in p.items()}
            g = lambda role, tag: [l.split()[1:] for l in o[role] if l.startswith(tag + ' ')]
            pm, sm = g('pub', 'PM'), g('sub', 'SM'); rec = {i: t for i, t in g('sub', 'R')}
            for i, t in g('pub', 'S'): w.writerow([c, rep, pm[0][0], sm[0][0] if sm else '', i, t, rec.get(i, '')])
            h.flush()
