#!/usr/bin/env python3
"""M3（GC）の検証ドライバ。

合格条件：
  g01〜g04：総確保量が 8,192 セルを大きく超えるプログラムが、
  結果・遷移数・PRINT がゴールデン（secd_sim.py、GC なし）と
  一致して完走し、GC カウンタが 1 回以上を示すこと。
  g05（RTL のみ）：生存集合が育ち続けるプログラムが真の枯渇で
  err ハルトすること（ハングでも破損でもなく、明示的に止まる）。

RESULTS.md への M3 節の追記も行う。実行順は run_tests.py →
run_m2_tests.py → 本スクリプト（M1／M2 の節はそれぞれの
ドライバが生成する）。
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
        'gcobj', 'secd_tb_gc', ['-GHCELLS=8192'])
    goldens = golden.all_gc_golden()
    rows = []
    all_ok = True
    for g, (_, expr, _) in zip(goldens, golden.GC_TESTS):
        outbase = os.path.join(BUILD, g['slug'])
        export_image.export(expr, [('STOP',)], outbase)
        rtl = run_rtl(outbase + '.hex')
        ok = (rtl['halted'] and not rtl['err']
              and rtl['result'] == g['result']
              and rtl['transitions'] == g['transitions']
              and rtl['print'] == g['print']
              and rtl['gc_count'] >= 1)
        all_ok = all_ok and ok
        rows.append((g, rtl, ok))
        print(f"[{'OK ' if ok else 'FAIL'}] {g['slug']} {g['name']}: "
              f"sim result={g['result_fmt']} trans={g['transitions']} | "
              f"rtl result={rtl['result_fmt']} trans={rtl['transitions']} "
              f"gc={rtl['gc_count']} freed_last={rtl['gc_freed']} "
              f"cycles={rtl['cycles']}")

    # g05：真の枯渇（RTL のみ）。生存リストが育ち続けるので GC
    # でも空きは作れず、err で止まらなければならない。
    mk = ['letrec',
          [['mk', ['lambda', ['n'],
                   ['if', ['=', 'n', 0], ['quote', None],
                    ['cons', 'n', ['mk', ['-', 'n', 1]]]]]]],
          ['mk', 5000]]
    outbase = os.path.join(BUILD, 'g05')
    export_image.export(mk, [('STOP',)], outbase)
    rtl05 = run_rtl(outbase + '.hex')
    ok05 = rtl05['halted'] and rtl05['err'] and rtl05['gc_count'] >= 1
    all_ok = all_ok and ok05
    print(f"[{'OK ' if ok05 else 'FAIL'}] g05 heap exhaustion: "
          f"err={rtl05['err']} halted={rtl05['halted']} "
          f"gc={rtl05['gc_count']} cycles={rtl05['cycles']}")

    # M3 の節を差し替える（後ろの手書き節は保持する）
    results_path = os.path.join(HERE, 'RESULTS.md')
    tail = ''
    if os.path.exists(results_path):
        old = open(results_path).read()
        idx = old.find('\n## M3 ')
        if idx >= 0:
            nxt = old.find('\n## ', idx + 1)
            if nxt >= 0:
                tail = old[nxt:]
            open(results_path, 'w').write(old[:idx] + '\n')
    with open(results_path, 'a') as f:
        f.write("\n## M3 検証結果（Verilator、ゴールデン = secd_sim.py）\n\n")
        f.write("| # | テスト | sim 結果 | RTL 結果 | sim 遷移 | RTL 遷移 "
                "| GC 回数 | 最終 GC の回収 | サイクル | 判定 |\n")
        f.write("|---|---|---|---|---|---|---|---|---|---|\n")
        for g, rtl, ok in rows:
            f.write(f"| {g['slug']} | {g['name']} | {g['result_fmt']} | "
                    f"{rtl['result_fmt']} | {g['transitions']} | "
                    f"{rtl['transitions']} | {rtl['gc_count']} | "
                    f"{rtl['gc_freed']} | {rtl['cycles']} | "
                    f"{'OK' if ok else 'FAIL'} |\n")
        f.write(f"| g05 | heap exhaustion (RTL only) | — | "
                f"err={1 if rtl05['err'] else 0} | — | "
                f"{rtl05['transitions']} | {rtl05['gc_count']} | — | "
                f"{rtl05['cycles']} | {'OK' if ok05 else 'FAIL'} |\n")
        f.write("\n全テスト一致\n" if all_ok else "\n不一致あり\n")
        if tail:
            f.write(tail)
    print("ALL OK" if all_ok else "SOME FAILED")
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
