#!/usr/bin/env python3
"""M5（call/cc＋dynamic-wind）の検証ドライバ。

合格条件：
  c01〜c06（raw call/cc）：結果・遷移数・PRINT がゴールデン
  （secd_sim.py）と一致すること。c05 は GC カウンタ 1 以上も
  含む（継続が GC を跨いで生きる）。
  w01〜w04（dynamic-wind、プリルード経由）：結果と PRINT
  トレース（before／after の実行順序）がゴールデンと一致
  すること。

RESULTS.md への M5 節の追記も行う。実行順は run_tests.py →
run_m2_tests.py → run_gc_tests.py → 本スクリプト。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import export_image  # noqa: E402
import golden  # noqa: E402
import run_tests  # noqa: E402

BUILD = os.path.join(HERE, 'build')
TB = None   # main で小ヒープ構成をビルドして差す


def run_rtl(hexpath):
    out = subprocess.run([TB, hexpath], check=True,
                         capture_output=True, text=True).stdout
    d = {}
    for line in out.splitlines():
        k, _, v = line.partition(' ')
        d[k] = v
    sval = int(d['SVAL'], 16)
    if sval & 1:
        sval_signed = sval - (1 << 32) if sval >= (1 << 31) else sval
        result = sval_signed >> 1
        result_fmt = str(result)
    else:
        result = None
        result_fmt = f"<raw {d['SVAL']}>"
    return {'result': result, 'result_fmt': result_fmt,
            'transitions': int(d['TRANS']), 'print': d.get('PRINT', ''),
            'cycles': int(d['CYCLES']), 'err': d['ERR'] == '1',
            'halted': d['HALTED'] == '1',
            'gc_count': int(d['GC_COUNT']), 'gc_freed': int(d['GC_FREED'])}


def main():
    global TB
    TB = run_tests.build_tb_variant(
        'ccobj', 'secd_tb_cc', ['-GHCELLS=8192'])
    goldens = golden.all_cc_golden()
    rows = []
    all_ok = True
    for g in goldens:
        outbase = os.path.join(BUILD, g['slug'])
        export_image.export(g['expr'], g['cont'], outbase)
        rtl = run_rtl(outbase + '.hex')
        ok = (rtl['halted'] and not rtl['err']
              and rtl['result'] == g['result']
              and rtl['transitions'] == g['transitions']
              and rtl['print'] == g['print']
              and rtl['gc_count'] >= g['gc_min'])
        all_ok = all_ok and ok
        rows.append((g, rtl, ok))
        print(f"[{'OK ' if ok else 'FAIL'}] {g['slug']} {g['name']}: "
              f"sim result={g['result_fmt']} trans={g['transitions']} "
              f"print={g['print']!r} | rtl result={rtl['result_fmt']} "
              f"trans={rtl['transitions']} print={rtl['print']!r} "
              f"gc={rtl['gc_count']} cycles={rtl['cycles']}")

    # M5 の節を差し替える（後ろの手書き節は保持する）
    results_path = os.path.join(HERE, 'RESULTS.md')
    tail = ''
    if os.path.exists(results_path):
        old = open(results_path).read()
        idx = old.find('\n## M5 ')
        if idx >= 0:
            nxt = old.find('\n## ', idx + 1)
            if nxt >= 0:
                tail = old[nxt:]
            open(results_path, 'w').write(old[:idx] + '\n')
    with open(results_path, 'a') as f:
        f.write("\n## M5 検証結果（Verilator、ゴールデン = secd_sim.py）\n\n")
        f.write("| # | テスト | sim 結果 | RTL 結果 | sim 遷移 | RTL 遷移 "
                "| PRINT (sim/RTL) | GC 回数 | サイクル | 判定 |\n")
        f.write("|---|---|---|---|---|---|---|---|---|---|\n")
        for g, rtl, ok in rows:
            f.write(f"| {g['slug']} | {g['name']} | {g['result_fmt']} | "
                    f"{rtl['result_fmt']} | {g['transitions']} | "
                    f"{rtl['transitions']} | "
                    f"{g['print']!r} / {rtl['print']!r} | "
                    f"{rtl['gc_count']} | {rtl['cycles']} | "
                    f"{'OK' if ok else 'FAIL'} |\n")
        f.write("\n全テスト一致\n" if all_ok else "\n不一致あり\n")
        if tail:
            f.write(tail)
    print("ALL OK" if all_ok else "SOME FAILED")
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
