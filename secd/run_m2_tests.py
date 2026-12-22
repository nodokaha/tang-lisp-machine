#!/usr/bin/env python3
"""M2（SD 起動）の検証ドライバ。

ケース：
  A SD 起動：実カード形状の FAT32 イメージ（SECDIMG.BIN =
     fib 10 + PRINT）から起動し、"55" が PRINT され、遷移数が
     ゴールデン（2,879、PRINT 込み）と一致すること。
  B ファイルなし → UART フォールバックで t12 が "42" を返す。
  C 破損イメージ（チェックサム不一致）→ 同上。
  D カードなし → 同上。
  E 複合順序：SD 起動成功→実行→STOP の後に UART で t12 を
     送り、"55" に続いて "42" が返ること（M3 実機デバッグで
     見つかったトップの競合の回帰ケース）。
  F 複合順序＋GC：同じく SD 起動の後に UART で g01（PRINT
     付き）を送り、"1125750" が返り遷移数が一致すること。

RESULTS.md への M2 節の追記も行う（M1 の表は run_tests.py が
生成するので、実行順は run_tests.py → 本スクリプト）。
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import export_image  # noqa: E402
import golden  # noqa: E402
import secd_sim  # noqa: E402

BUILD = os.path.join(HERE, 'build')
TBDIR = os.path.join(BUILD, 'sdobj')
TB = os.path.join(TBDIR, 'sd_tb')
OSS = os.path.expanduser('~/workspace/oss-cad/oss-cad-suite/bin')


def build_tb():
    if os.path.exists(TB):
        return
    os.makedirs(TBDIR, exist_ok=True)
    env = dict(os.environ)
    env['PATH'] = OSS + ':' + env['PATH']
    subprocess.run(
        ['verilator', '--cc',
         os.path.join(HERE, 'secd_cpu.v'), os.path.join(HERE, 'secd_pager.v'),
         os.path.join(HERE, 'uart.v'),
         os.path.join(HERE, 'tlhs_sink.v'), os.path.join(HERE, 'sd_boot.v'),
         os.path.join(HERE, 'sd_spi.v'),
         os.path.join(HERE, 'sdram_ctrl.v'), os.path.join(HERE, 'sdram_model.v'),
         os.path.join(HERE, 'secd_top.v'), os.path.join(HERE, 'tb_top.v'),
         '--top-module', 'tb_top', '--exe', os.path.join(HERE, 'tb_sd.cpp'),
         '-o', 'sd_tb', '-Mdir', TBDIR, '-Wno-fatal', '-GPRINT_STATS=0'],
        check=True, env=env, cwd=BUILD, stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', TBDIR, '-f', 'Vtb_top.mk'],
                   check=True, env=env)


def run_tb(fatimg, uartbin, outname):
    out = os.path.join(BUILD, outname)
    r = subprocess.run([TB, fatimg, uartbin, out],
                       check=True, capture_output=True, text=True)
    info = {}
    for line in r.stdout.splitlines():
        k, _, v = line.partition(' ')
        info[k] = v
    with open(out, 'rb') as f:
        tx = f.read()
    return info, tx


def make_img(tlhs, name, opts=()):
    out = os.path.join(BUILD, name)
    subprocess.run([sys.executable,
                    os.path.join(HERE, 'make_sd_image.py'),
                    tlhs, out, *opts], check=True,
                   capture_output=True, text=True)
    return out


def main():
    build_tb()
    # fib 10（letrec）+ PRINT のイメージとゴールデン遷移数
    expr = secd_sim.TESTS[7][1]
    cont = [('PRINT',), ('STOP',)]
    g = golden.golden_for(expr, cont)
    assert g['print'] == '55'
    fibp = os.path.join(BUILD, 'fibp')
    export_image.export(expr, cont, fibp)
    # UART フォールバック確認用の t12
    t12 = os.path.join(BUILD, 't12')
    export_image.export(secd_sim.TESTS[0][1], cont, t12)

    img_ok = make_img(fibp + '.bin', 'sd_ok.img')
    img_nofile = make_img(fibp + '.bin', 'sd_nofile.img', ['--no-file'])
    img_corrupt = make_img(fibp + '.bin', 'sd_corrupt.img', ['--corrupt'])

    cases = []
    info, tx = run_tb(img_ok, 'NONE', 'm2_a.out')
    cases.append(('A SD起動（fib 10）', tx == b'55' and
                  int(info.get('TRANS', '-1')) == g['transitions'],
                  f"tx={tx!r} trans={info.get('TRANS')} "
                  f"golden={g['transitions']}"))
    info, tx = run_tb(img_nofile, t12 + '.bin', 'm2_b.out')
    cases.append(('B ファイルなし→UART', tx == b'42', f"tx={tx!r}"))
    info, tx = run_tb(img_corrupt, t12 + '.bin', 'm2_c.out')
    cases.append(('C 破損イメージ→UART', tx == b'42', f"tx={tx!r}"))
    info, tx = run_tb('NONE', t12 + '.bin', 'm2_d.out')
    cases.append(('D カードなし→UART', tx == b'42', f"tx={tx!r}"))
    # E/F：複合順序（SD 起動で 1 本走らせた後の UART 第2イメージ）。
    # tb_sd は tstate=1 を待ってから UART を流すので、SD 起動が
    # 成功して戻ってきた場合もそのまま第2イメージを送れる。
    info, tx = run_tb(img_ok, t12 + '.bin', 'm2_e.out')
    cases.append(('E SD起動→UART t12', tx == b'5542' and
                  int(info.get('TRANS', '-1')) == 11,
                  f"tx={tx!r} trans={info.get('TRANS')}"))
    g01expr = golden.GC_TESTS[0][1]
    g01g = golden.golden_gc_for(g01expr, cont)
    g01p = os.path.join(BUILD, 'g01p')
    export_image.export(g01expr, cont, g01p)
    info, tx = run_tb(img_ok, g01p + '.bin', 'm2_f.out')
    cases.append(('F SD起動→UART g01', tx == b'551125750' and
                  int(info.get('TRANS', '-1')) == g01g['transitions'],
                  f"tx={tx!r} trans={info.get('TRANS')} "
                  f"golden={g01g['transitions']}"))

    all_ok = True
    for name, ok, detail in cases:
        all_ok = all_ok and ok
        print(f"[{'OK ' if ok else 'FAIL'}] {name}: {detail}")

    # 既存の M2 節があれば差し替える（再実行で重複させない）。
    # M2 節より後ろの節（実機確認や M3）は残す。
    results_path = os.path.join(HERE, 'RESULTS.md')
    tail = ''
    if os.path.exists(results_path):
        old = open(results_path).read()
        idx = old.find('\n## M2 検証結果')
        if idx >= 0:
            nxt = old.find('\n## ', idx + 1)
            if nxt >= 0:
                tail = old[nxt:]
            open(results_path, 'w').write(old[:idx] + '\n')
    with open(results_path, 'a') as f:
        f.write("\n## M2 検証結果（Verilator、SD カードモデル＋実カード形状の FAT32 イメージ）\n\n")
        f.write("| ケース | 内容 | 期待 | 結果 | 判定 |\n")
        f.write("|---|---|---|---|---|\n")
        exp = {'A': '"55"、遷移数 2,879', 'B': '"42"（UART）',
               'C': '"42"（UART）', 'D': '"42"（UART）',
               'E': '"5542"、遷移数 11', 'F': '"551125750"、遷移数 33,021'}
        for name, ok, detail in cases:
            key = name.split(' ')[0]
            f.write(f"| {key} | {name[2:]} | {exp[key]} | {detail} | "
                    f"{'OK' if ok else 'FAIL'} |\n")
        f.write("\n全ケース一致\n" if all_ok else "\n不一致あり\n")
        if tail:
            f.write(tail)
    print("ALL OK" if all_ok else "SOME FAILED")
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
