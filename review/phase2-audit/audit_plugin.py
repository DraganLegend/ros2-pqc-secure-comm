"""pytest 外掛：記錄每個測試實際失敗的位置與斷言原文，不依賴作者的 conftest 分類。"""
import ast
import json
import os

import pytest


def statement(path, line):
    """回傳包含該行的最內層敘述原文。"""
    src = open(path, encoding='utf-8').read()
    best = None
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.stmt) and node.lineno <= line <= node.end_lineno:
            if best is None or node.lineno >= best.lineno:
                best = node
    return type(best).__name__, ' '.join(ast.get_source_segment(src, best).split())


last_csv = []


def pytest_collection_modifyitems(items):
    for m in {i.module for i in items if i.module.__name__ == 'test_bench'}:
        rows = m.rows
        def spy(path, rows=rows):
            last_csv[:] = rows(path)
            return list(last_csv)
        m.rows = spy


def evidence(rig):
    """benchmark 測試的原始資料，用來判斷通過或失敗的真正原因。"""
    gaps = [(b - a, m.sequence) for a, b, m in zip(rig.signed_t, rig.signed_t[1:], rig.signed[1:])]
    top = max(last_csv, key=lambda x: int(x['e2e_ns']), default={})
    ages = {e.sequence: e.age_ns / 1e6 for e in rig.events}
    # 以旁聽到的 SignedTwist 把序號還原成命令編號：哪些命令被簽出、有回應、通過
    cmd = {m.sequence: m.command.linear.x for m in rig.signed}
    answered = {e.sequence: e.result_code for e in rig.events}
    # P1-02：signer 重啟後序號從 0 重來，同一序號在兩段各出現一次，所以要看該序號的 event 次數
    seen = [e.sequence for e in rig.events]
    ten = [(m.command.linear.x, m.sequence, seen.count(m.sequence)) for m in rig.signed if 2000 <= m.command.linear.x < 2010]
    got = {m.linear.x for m in rig.verified}
    return dict(second_session=[(x, q, n, x in got) for x, q, n in ten], ok_commands=[cmd[k] for k, c in answered.items() if c == 0 and k in cmd],
                signed_unanswered=[cmd[k] for k in cmd if k not in answered],
                csv_ok=[int(x['sequence']) for x in last_csv if x['result_code'] == '0'],
                csv_not_ok=[(int(x['sequence']), int(x['result_code'])) for x in last_csv if x['result_code'] != '0'],
                csv=[int(x['sequence']) for x in last_csv], verified=[int(m.linear.x) for m in rig.verified],
                top_e2e_ms=int(top.get('e2e_ns', 0)) / 1e6, top_row=int(top.get('sequence', -1)),
                gap_ms=max(gaps, default=(0, None))[0] * 1e3, first_after_gap=max(gaps, default=(0, None))[1],
                slow_ages={k: round(v, 1) for k, v in ages.items() if v > 50}, signed=len(rig.signed), events=len(rig.events))


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    rep = (yield).get_result()
    if rep.when != 'call' and rep.passed:
        return
    rec = dict(test=item.name, when=rep.when, outcome=rep.outcome, sec=round(call.duration, 1))
    if call.excinfo:
        tb = call.excinfo.traceback[-1]
        path, line = str(tb.path), tb.lineno + 1
        kind, text = statement(path, line)
        rec.update(exc=call.excinfo.typename, file=os.path.basename(path), line=line, func=tb.name, stmt=kind,
                   source=text, msg=str(call.excinfo.value).split('\nassert')[0])
    if item.module.__name__ in ('test_bench', 'test_e2e') and 'rig' in item.funcargs:
        rec['evidence'] = evidence(item.funcargs['rig'])
    with open(os.environ['AUDIT_OUT'], 'a') as fh:
        fh.write(json.dumps(rec, ensure_ascii=False) + '\n')
