#!/usr/bin/env python3
"""M4（SDRAM ページング）の検証ドライバ。

ケース：
  m4a 100,000 セルのリストを構築して合計する。128 フレーム
       （標準）と 16 フレーム（退避・書き戻しを強制）の両構成で
       結果・遷移数がゴールデンと一致し、フォルト > 0、
       書き戻し > 0 であること。
  m4b 生存 ~50,000 セルを保持して総確保 ~800k セル。GC が
       発火し（GC_COUNT >= 1）、枯渇せず結果・遷移数が一致
       すること。両構成で同じ。
  top SoC トップ（PRINT_STATS=1、SDRAM ピンモデル付き）で
       実機用イメージ（~50,000 セル＋PRINT）を UART 実行し、
       TX が "50000" の後に "FAULTS <n> WB <n>" の統計行を
       含み、遷移数がゴールデンと一致すること。

実機用イメージ build/m4_hw.bin もここで生成する（親エージェ
ントが実機で流す）。RESULTS.md への M4 節の追記も行う。
実行順は run_tests.py → run_m2_tests.py → run_gc_tests.py →
run_cc_tests.py → 本スクリプト。
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import export_image  # noqa: E402
import golden  # noqa: E402
import run_tests  # noqa: E402

BUILD = os.path.join(HERE, 'build')
SDDIR = os.path.join(BUILD, 'm4sdobj')
SDTB = os.path.join(SDDIR, 'sd_tb')
OSS = os.path.expanduser('~/workspace/oss-cad/oss-cad-suite/bin')
HW_BASE = os.path.join(BUILD, 'm4_hw')


def run_rtl(tb, hexpath):
    out = subprocess.run([tb, hexpath], check=True,
                         capture_output=True, text=True).stdout
    d = {}
    for line in out.splitlines():
        k, _, v = line.partition(' ')
        d[k] = v
    sval = int(d['SVAL'], 16)
    if sval & 1:
        sval_signed = sval - (1 << 32) if sval >= (1 << 31) else sval
        result = sval_signed >> 1
    else:
        result = None
    return {'result': result,
            'transitions': int(d['TRANS']), 'print': d.get('PRINT', ''),
            'cycles': int(d['CYCLES']), 'err': d['ERR'] == '1',
            'halted': d['HALTED'] == '1',
            'gc_count': int(d['GC_COUNT']),
            'faults': int(d['FAULTS']), 'evict': int(d['EVICT']),
            'wb': int(d['WB']), 'load_ovf': int(d['LOAD_OVF'])}


def build_sd_tb():
    if os.path.exists(SDTB):
        return
    os.makedirs(SDDIR, exist_ok=True)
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
         '-o', 'sd_tb', '-Mdir', SDDIR, '-Wno-fatal'],
        check=True, env=env, cwd=BUILD, stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', SDDIR, '-f', 'Vtb_top.mk'],
                   check=True, env=env)


def main():
    run_tests.build_tb()
    tb128 = run_tests.TB
    tb16 = run_tests.build_tb_variant('m4obj', 'secd_tb_f16',
                                      ['-GNFRAMES=16'])
    goldens = golden.all_m4_golden()
    rows = []
    all_ok = True

    for g in goldens:
        outbase = os.path.join(BUILD, g['slug'])
        expr = golden.M4_TESTS[ord(g['slug'][2]) - ord('a')][1]
        export_image.export(expr, [('STOP',)], outbase)
        for label, tb in (('128f', tb128), ('16f', tb16)):
            rtl = run_rtl(tb, outbase + '.hex')
            ok = (rtl['halted'] and not rtl['err']
                  and rtl['result'] == g['result']
                  and rtl['transitions'] == g['transitions']
                  and rtl['print'] == g['print']
                  and rtl['load_ovf'] == 0
                  and rtl['faults'] > 0 and rtl['wb'] > 0)
            if g['slug'] == 'm4b':
                ok = ok and rtl['gc_count'] >= 1
            all_ok = all_ok and ok
            rows.append((g['slug'], g['name'], label, rtl, ok))
            print(f"[{'OK ' if ok else 'FAIL'}] {g['slug']} {label}: "
                  f"result={rtl['result']} trans={rtl['transitions']} "
                  f"gc={rtl['gc_count']} faults={rtl['faults']} "
                  f"evict={rtl['evict']} wb={rtl['wb']} "
                  f"cycles={rtl['cycles']}")

    # ---- 実機用イメージ生成＋トップレベル統計行テスト ----
    hw_g = golden.golden_m4_for(golden.M4_HW_EXPR, [('PRINT',), ('STOP',)])
    export_image.export(golden.M4_HW_EXPR, [('PRINT',), ('STOP',)], HW_BASE)
    build_sd_tb()
    out = os.path.join(BUILD, 'm4_top.out')
    r = subprocess.run([SDTB, 'NONE', HW_BASE + '.bin', out],
                       check=True, capture_output=True, text=True)
    info = {}
    for line in r.stdout.splitlines():
        k, _, v = line.partition(' ')
        info[k] = v
    tx = open(out, 'rb').read()
    m = re.fullmatch(rb'50000FAULTS (\d+) WB (\d+)\n', tx)
    top_ok = (m is not None and int(m.group(1)) > 0 and int(m.group(2)) > 0
              and int(info.get('TRANS', '-1')) == hw_g['transitions'])
    all_ok = all_ok and top_ok
    print(f"[{'OK ' if top_ok else 'FAIL'}] top stats: tx={tx!r} "
          f"trans={info.get('TRANS')} golden={hw_g['transitions']}")

    # ---- RESULTS.md の M4 節 ----
    results_path = os.path.join(HERE, 'RESULTS.md')
    old = open(results_path).read() if os.path.exists(results_path) else ''
    idx = old.find('\n## M4 検証結果')
    head = old[:idx] + '\n' if idx >= 0 else old
    with open(results_path, 'w') as f:
        f.write(head)
        f.write("\n## M4 検証結果（Verilator、ゴールデン = secd_sim.py）\n\n")
        f.write("論理ヒープ 262,144 セル（2MB、SDRAM 裏付け）。128 フレーム"
                "（標準）と 16 フレーム（退避強制）の両構成で、結果・遷移数は"
                "ゴールデンと完全一致。\n\n")
        f.write("| テスト | 内容 | 構成 | 結果 | 遷移数 | GC | フォルト | 退避 | 書戻し | サイクル | 判定 |\n")
        f.write("|---|---|---|---|---|---|---|---|---|---|---|\n")
        for slug, name, label, rtl, ok in rows:
            f.write(f"| {slug} | {name} | {label} | {rtl['result']} | "
                    f"{rtl['transitions']} | {rtl['gc_count']} | "
                    f"{rtl['faults']} | {rtl['evict']} | {rtl['wb']} | "
                    f"{rtl['cycles']} | {'OK' if ok else 'FAIL'} |\n")
        f.write(f"| top | 実機用イメージ（50k セル＋PRINT）＋統計行 | "
                f"SoC | 50000 | {info.get('TRANS')} | - | "
                f"{m.group(1).decode() if m else '-'} | - | "
                f"{m.group(2).decode() if m else '-'} | - | "
                f"{'OK' if top_ok else 'FAIL'} |\n")
        f.write("\n全ケース一致\n" if all_ok else "\n不一致あり\n")
    print("ALL OK" if all_ok else "SOME FAILED")
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
