#!/usr/bin/env python3
"""C3a の RTL 検証：プログラム単位コンパイルのイメージを
Verilator TB で実行し、ゴールデン（secd_sim.py）と比べる。

対象：WIND 4本（プログラムテキスト経由の変換）と
run_prog_check の事例 p1..p7。合格条件は結果・遷移数・
PRINT の一致（run_cc_tests.py と同じ TB 構成）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import export_image  # noqa: E402
import golden  # noqa: E402
import prelude  # noqa: E402
import prog  # noqa: E402
import run_cc_tests  # noqa: E402
import run_prog_check  # noqa: E402
import run_tests  # noqa: E402

BUILD = os.path.join(HERE, 'build')
STOP = [('STOP',)]
PRINT_STOP = [('PRINT',), ('STOP',)]


def main():
    run_cc_tests.TB = run_tests.build_tb_variant(
        'ccobj', 'secd_tb_cc', ['-GHCELLS=8192'])
    cases = []
    prog_text = '\n'.join(
        f'(define {name} {prog.render(value)})'
        for name, value in prelude.BINDINGS)
    base_forms = prog.parse_all(prog_text)
    for i, (name, uexpr, expected, trace) in \
            enumerate(golden.WIND_TESTS):
        expr = prog.transform(base_forms + [uexpr])
        g = golden.golden_cc_for(prelude.wrap(uexpr), STOP)
        cases.append((f'w{i + 1:02d}', f'prog {name}', expr, STOP, g))
    for name, text, want_result, want_prints in \
            run_prog_check.CASES:
        expr = prog.transform(prog.parse_all(text))
        cont = PRINT_STOP if name.startswith('p7') else STOP
        g = golden.golden_for(expr, cont)
        cases.append((f"pg-{name.split()[0]}", f'prog {name}',
                      expr, cont, g))
    all_ok = True
    for slug, name, expr, cont, g in cases:
        outbase = os.path.join(BUILD, slug)
        export_image.export(expr, cont, outbase)
        rtl = run_cc_tests.run_rtl(outbase + '.hex')
        ok = (rtl['halted'] and not rtl['err']
              and rtl['result'] == g['result']
              and rtl['transitions'] == g['transitions']
              and rtl['print'] == g['print'])
        all_ok = all_ok and ok
        print(f"[{'OK ' if ok else 'FAIL'}] {slug} {name}: "
              f"sim result={g['result_fmt']} trans={g['transitions']} "
              f"print={g['print']!r} | rtl result={rtl['result_fmt']} "
              f"trans={rtl['transitions']} print={rtl['print']!r} "
              f"gc={rtl['gc_count']} cycles={rtl['cycles']}")
    print('ALL OK' if all_ok else 'SOME FAILED')
    return 0 if all_ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
