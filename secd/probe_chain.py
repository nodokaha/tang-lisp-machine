#!/usr/bin/env python3
"""C3c-2 chain divergence bisect: run chain stages in sim and RTL.

Stages: R = read-all only, T = + transform, C = full chain main
but printing the emit-img byte count instead of writing to SD.
Same input (FIB_PROG + ' *eof*\\n') on both sides.

Run from tang/:  python3 secd/probe_chain.py [R|T|C ...]
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import compsecd
import export_image
import golden
import imgsecd
import prog
import reader
import run_chain_check as rcc
import sdstack
import transform as transform_mod

BUILD = os.path.join(HERE, 'build')
IODIR = os.path.join(BUILD, 'ioobj')
IOTB = os.path.join(IODIR, 'io_tb')
OSS = os.path.expanduser('~/workspace/oss-cad/oss-cad-suite/bin')
INPUT = rcc.FIB_PROG + ' *eof*\n'

READ_ALL_DEF = """
(define (sym=? a b)
  (if (null? a) (if (null? b) 1 0)
  (if (null? b) 0
  (if (= (car a) (car b)) (sym=? (cdr a) (cdr b)) 0))))
(define (read-all)
  (let ((e (read-expr)))
    (if (= (sym=? e EOF-SYM) 1) (quote ())
        (cons e (read-all)))))
"""

STAGES = {
    'R': (reader.READER_TEXT + READ_ALL_DEF
          + "\n(print (read-all))\n"),
    # NOTE: TRAN_TEXT needs sym=? + S-*/O-* consts (compsecd.COMPS_TEXT)
    # and rev (sdstack.SD_TEXT). Stage T is therefore CHAIN_TEXT with
    # only the entry point replaced -- the same prefix stage C uses --
    # so T and C differ only in their final main expression.
    'T': (reader.READER_TEXT + sdstack.SD_TEXT + compsecd.COMPS_TEXT
          + imgsecd.IMG_TEXT + transform_mod.TRAN_TEXT
          + "\n(print (transform (read-all)))\n"),
    'C': (rcc.CHAIN_TEXT.replace(
        rcc.CHAIN_MAIN,
        """
(define (chain)
  (let ((forms (read-all)))
  (let ((e (transform forms)))
  (let ((code (comp e (quote ())
                     (cons (quote (80 82 73 78 84))
                           (cons (quote (83 84 79 80))
                                 (quote ())))
                     0)))
  (let ((r (emit-img code)))
  (print (car r)))))))
(chain)
""")),
}


def build_io_tb():
    if os.path.exists(IOTB):
        return
    os.makedirs(IODIR, exist_ok=True)
    env = dict(os.environ)
    env['PATH'] = OSS + ':' + env['PATH']
    files = ['secd_cpu.v', 'secd_pager.v', 'uart.v', 'tlhs_sink.v',
             'sd_boot.v', 'sd_spi.v', 'sdram_ctrl.v',
             'sdram_model.v', 'secd_top.v', 'tb_top.v']
    subprocess.run(['verilator', '--cc']
                   + [os.path.join(HERE, f) for f in files]
                   + ['--top-module', 'tb_top', '--exe',
                      os.path.join(HERE, 'tb_io.cpp'),
                      '-o', 'io_tb', '-Mdir', IODIR, '-Wno-fatal'],
                   check=True, env=env, cwd=BUILD,
                   stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', IODIR, '-f', 'Vtb_top.mk'],
                   check=True, env=env)


def sim_run(text):
    code, _ = prog.compile_program_text(text, [('STOP',)])
    m = golden.PrintSECD(code)
    m.input = [ord(c) for c in INPUT]
    m.run(limit=2_000_000_000)
    return ''.join(m.printed), -1


def rtl_run(text, tag):
    expr = prog.transform(prog.parse_all(text))
    heap, regs = export_image.build(expr, [('STOP',)])
    img = os.path.join(BUILD, f'probe_{tag}.bin')
    export_image.write_bin(heap, regs, img)
    inp = os.path.join(BUILD, 'probe_input.txt')
    with open(inp, 'w') as f:
        f.write(INPUT)
    out = os.path.join(BUILD, f'probe_{tag}.out')
    gap = os.environ.get('PROBE_GAP', '100000')
    subprocess.run([IOTB, img, inp, out, gap],
                   capture_output=True, text=True, timeout=3600)
    tx = open(out, 'rb').read().decode('latin1')
    body = tx.split('FAULTS')[0]
    return body, tx


def main():
    tags = sys.argv[1:] or ['R', 'T', 'C']
    build_io_tb()
    for tag in tags:
        text = STAGES[tag]
        s_out, steps = sim_run(text)
        r_out, tx = rtl_run(text, tag)
        same = s_out == r_out
        print(f'== stage {tag}: sim steps={steps} '
              f'sim len={len(s_out)} rtl len={len(r_out)} '
              f'{"SAME" if same else "DIFFER"}')
        if not same:
            for i, (a, b) in enumerate(zip(s_out, r_out)):
                if a != b:
                    print(f'  first diff at char {i}:')
                    print(f'  sim: ...{s_out[max(0,i-60):i+60]}...')
                    print(f'  rtl: ...{r_out[max(0,i-60):i+60]}...')
                    break
            else:
                print('  one is a prefix of the other')
                longer = s_out if len(s_out) > len(r_out) else r_out
                who = 'sim' if len(s_out) > len(r_out) else 'rtl'
                print(f'  {who} extra: {longer[min(len(s_out), len(r_out)):][:200]}')
            print(f'  rtl TX tail: {tx[-80:]!r}')


if __name__ == '__main__':
    main()
