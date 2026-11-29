#!/usr/bin/env python3
"""RTL 検証ドライバ：ゴールデン生成→イメージ書き出し→
Verilator 実行→一致確認→RESULTS.md の結果表。

合格条件（LISP-CPU-DESIGN.md の検証計画 1・2）：
11 テスト＋PRINT スモークについて、結果・PRINT 出力・
遷移カウンタが secd_sim.py と一致すること。
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import export_image  # noqa: E402
import golden  # noqa: E402
import secd_sim  # noqa: E402

BUILD = os.path.join(HERE, 'build')
TB = os.path.join(BUILD, 'obj', 'secd_tb')
OSS = os.path.expanduser('~/workspace/oss-cad/oss-cad-suite/bin')


def build_tb():
    if os.path.exists(TB):
        return
    os.makedirs(os.path.join(BUILD, 'obj'), exist_ok=True)
    env = dict(os.environ)
    env['PATH'] = OSS + ':' + env['PATH']
    subprocess.run(
        ['verilator', '--cc', os.path.join(HERE, 'secd_cpu.v'),
         os.path.join(HERE, 'secd_pager.v'),
         '--top-module', 'secd_cpu', '--exe',
         os.path.join(HERE, 'tb_main.cpp'), '-o', 'secd_tb',
         '-Mdir', os.path.join(BUILD, 'obj'), '-Wno-fatal'],
        check=True, env=env, cwd=BUILD,
        stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', os.path.join(BUILD, 'obj'),
                    '-f', 'Vsecd_cpu.mk'], check=True, env=env)


def build_tb_variant(dirname, tbname, gflags):
    """パラメータ違いの CPU テストベンチを別ディレクトリに作る
    （M4：GC/CC スイートは論理ヒープ 8,192 セルの構成で M3 時代の
    アロケータ条件を再現する。run_m4_tests.py はフレーム数違い）。"""
    tb = os.path.join(BUILD, dirname, tbname)
    if os.path.exists(tb):
        return tb
    os.makedirs(os.path.join(BUILD, dirname), exist_ok=True)
    env = dict(os.environ)
    env['PATH'] = OSS + ':' + env['PATH']
    subprocess.run(
        ['verilator', '--cc', os.path.join(HERE, 'secd_cpu.v'),
         os.path.join(HERE, 'secd_pager.v'),
         '--top-module', 'secd_cpu', '--exe',
         os.path.join(HERE, 'tb_main.cpp'), '-o', tbname,
         '-Mdir', os.path.join(BUILD, dirname), '-Wno-fatal'] + gflags,
        check=True, env=env, cwd=BUILD,
        stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', os.path.join(BUILD, dirname),
                    '-f', 'Vsecd_cpu.mk'], check=True, env=env)
    return tb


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
            'halted': d['HALTED'] == '1'}


def main():
    build_tb()
    goldens = golden.all_golden()
    tests = list(secd_sim.TESTS)
    rows = []
    all_ok = True
    for g in goldens:
        if g['slug'] == 't12':
            expr = tests[0][1]
            cont = [('PRINT',), ('STOP',)]
        else:
            expr = tests[int(g['slug'][1:]) - 1][1]
            cont = [('STOP',)]
        outbase = os.path.join(BUILD, g['slug'])
        export_image.export(expr, cont, outbase)
        rtl = run_rtl(outbase + '.hex')
        ok = (rtl['halted'] and not rtl['err']
              and rtl['result'] == g['result']
              and rtl['transitions'] == g['transitions']
              and rtl['print'] == g['print'])
        all_ok = all_ok and ok
        rows.append((g, rtl, ok))
        print(f"[{'OK ' if ok else 'FAIL'}] {g['slug']} {g['name']}: "
              f"sim result={g['result_fmt']} trans={g['transitions']} | "
              f"rtl result={rtl['result_fmt']} trans={rtl['transitions']} "
              f"cycles={rtl['cycles']}")
    # 既存の追記節（## 見出し以降：実機確認や M2 の結果）は残す
    results_path = os.path.join(HERE, 'RESULTS.md')
    tail = ''
    if os.path.exists(results_path):
        old = open(results_path).read()
        idx = old.find('\n## ')
        if idx >= 0:
            tail = old[idx:]
    with open(results_path, 'w') as f:
        f.write("# M1 検証結果（Verilator、ゴールデン = secd_sim.py）\n\n")
        f.write("| # | テスト | sim 結果 | RTL 結果 | sim 遷移 | "
                "RTL 遷移 | PRINT (sim/RTL) | サイクル | 判定 |\n")
        f.write("|---|---|---|---|---|---|---|---|---|\n")
        for g, rtl, ok in rows:
            f.write(f"| {g['slug']} | {g['name']} | {g['result_fmt']} | "
                    f"{rtl['result_fmt']} | {g['transitions']} | "
                    f"{rtl['transitions']} | "
                    f"{g['print']!r} / {rtl['print']!r} | "
                    f"{rtl['cycles']} | {'OK' if ok else 'FAIL'} |\n")
        f.write("\n全テスト一致\n" if all_ok else "\n不一致あり\n")
        f.write(tail)
    print("ALL OK" if all_ok else "SOME FAILED")
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
