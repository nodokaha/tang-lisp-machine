#!/usr/bin/env python3
"""C3b-1 (GETCHAR / PUTCHAR) -- Verilator top-level check.

Builds the SoC top with tb_io.cpp (tb_soc.cpp plus a post-load
input stream), loads the echo program over the UART transfer
path, feeds it "Hiq" once it is running, and checks the TX
stream: the echoes "Hi", the final (print count) "2", then the
stats line. Also writes the hardware image build/io_hw.bin.

Run from the tang/ directory:  python3 secd/run_io_tests.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import eval as ev_mod
import export_image
import golden
import prog
import reader
from run_reader_check import conv

BUILD = os.path.join(HERE, 'build')
IODIR = os.path.join(BUILD, 'ioobj')
IOTB = os.path.join(IODIR, 'io_tb')
OSS = os.path.expanduser('~/workspace/oss-cad/oss-cad-suite/bin')

ECHO_TEXT = """
(define (echo n)
  (let ((c (getchar)))
    (if (= c 113) n
        (let ((u (putchar c))) (echo (+ n 1))))))
(print (echo 0))
"""


def build_io_tb():
    if os.path.exists(IOTB):
        return
    os.makedirs(IODIR, exist_ok=True)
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
         '--top-module', 'tb_top', '--exe', os.path.join(HERE, 'tb_io.cpp'),
         '-o', 'io_tb', '-Mdir', IODIR, '-Wno-fatal'],
        check=True, env=env, cwd=BUILD, stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', IODIR, '-f', 'Vtb_top.mk'],
                   check=True, env=env)


def main():
    build_io_tb()
    # the (print ...) is inside the program; the continuation
    # after it is just STOP.
    expr = prog.transform(prog.parse_all(ECHO_TEXT))
    heap, regs = export_image.build(expr, [('STOP',)])
    img = os.path.join(BUILD, 'io_hw.bin')
    export_image.write_bin(heap, regs, img)
    inp = os.path.join(BUILD, 'io_input.txt')
    with open(inp, 'wb') as f:
        f.write(b'Hiq')
    out = os.path.join(BUILD, 'io_top.out')
    r = subprocess.run([IOTB, img, inp, out], capture_output=True,
                       text=True)
    print(r.stdout.strip())
    tx = open(out, 'rb').read()
    print('TX:', tx)
    ok = tx.startswith(b'Hi2FAULTS ') and tx.endswith(b'\n')
    print('io-top:', 'OK' if ok else 'FAIL')

    # C3b-2: the reader program on the same top. It prints the
    # parsed form of its input in PRINT form; the golden is the
    # same rendering of prog.py's parse.
    expr = prog.transform(prog.parse_all(
        reader.READER_TEXT + reader.MAIN_PRINT))
    heap, regs = export_image.build(expr, [('STOP',)])
    rimg = os.path.join(BUILD, 'reader_hw.bin')
    export_image.write_bin(heap, regs, rimg)
    src = '(define (f x) (* x x)) '
    rin = os.path.join(BUILD, 'reader_input.txt')
    with open(rin, 'wb') as f:
        f.write(src.encode())
    rout = os.path.join(BUILD, 'reader_top.out')
    subprocess.run([IOTB, rimg, rin, rout, '100000'],
                   capture_output=True, text=True)
    tx = open(rout, 'rb').read()
    want = golden.format_value(conv(prog.parse_all(src)[0]))
    print('reader TX:', tx)
    print('reader want prefix:', want)
    ok2 = tx.startswith(want.encode() + b'FAULTS ') \
        and tx.endswith(b'\n')
    print('reader-top:', 'OK' if ok2 else 'FAIL')

    # C3b-3: the REPL program (reader + evaluator). The script
    # defines fib in the interpreted language and calls it;
    # define prints the name's char list, then the result.
    expr = prog.transform(prog.parse_all(ev_mod.program_text()))
    heap, regs = export_image.build(expr, [('STOP',)])
    pimg = os.path.join(BUILD, 'repl_hw.bin')
    export_image.write_bin(heap, regs, pimg)
    # \x01 = the TB's wait-for-response marker: the sender
    # holds the next form until the REPL has answered the
    # previous one (interactive pacing; bytes sent during a
    # long eval would fall out of the 1-byte holding register).
    script = (b'(define (fib n) (if (= n 0) 0 (if (= n 1) 1 '
              b'(+ (fib (- n 1)) (fib (- n 2)))))) \x01'
              b'(fib 7) \x01'
              b'quit ')
    pin = os.path.join(BUILD, 'repl_input.txt')
    with open(pin, 'wb') as f:
        f.write(script)
    pout = os.path.join(BUILD, 'repl_top.out')
    subprocess.run([IOTB, pimg, pin, pout, '100000', '10000000'],
                   capture_output=True, text=True)
    tx = open(pout, 'rb').read()
    print('repl TX:', tx)
    ok3 = tx.startswith(b'(102 105 98)\n13\nFAULTS ')
    print('repl-top:', 'OK' if ok3 else 'FAIL')

    # C3c-1: the compiler written in the SECD language. It reads
    # the fib letrec and prints the compiled code (prv printer,
    # no depth cap); the golden is the simulator's output for
    # the same input.
    import compsecd
    import secd_sim
    cexpr = prog.transform(prog.parse_all(compsecd.program_text()))
    heap, regs = export_image.build(cexpr, [('STOP',)])
    cimg = os.path.join(BUILD, 'comp_hw.bin')
    export_image.write_bin(heap, regs, cimg)
    ctext = prog.render(secd_sim.TESTS[7][1])
    m = golden.PrintSECD(
        prog.compile_program_text(compsecd.program_text(),
                                  [('STOP',)])[0])
    m.input = [b for b in (ctext + ' ').encode()]
    m.run(limit=100_000_000)
    cgold = bytes(m.out_chars)
    cin = os.path.join(BUILD, 'comp_input.txt')
    with open(cin, 'wb') as f:
        f.write((ctext + ' ').encode())
    cout = os.path.join(BUILD, 'comp_top.out')
    subprocess.run([IOTB, cimg, cin, cout, '100000', '10000000'],
                   capture_output=True, text=True)
    tx = open(cout, 'rb').read()
    print('comp TX head:', tx[:80])
    ok4 = tx.startswith(cgold) and b'FAULTS ' in tx
    print('comp-top:', 'OK' if ok4 else 'FAIL')
    return 0 if (ok and ok2 and ok3 and ok4) else 1


if __name__ == '__main__':
    sys.exit(main())
