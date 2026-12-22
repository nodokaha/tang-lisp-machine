#!/usr/bin/env python3
"""C3c-2b: the on-machine TLHS encoder (imgsecd.py), checked
in the simulator: read an expr, compile it with the on-machine
compiler, emit the image with the on-machine encoder, stream
the bytes out with putchar -- and compare byte-for-byte with
export_image.build of the same expr.

Run from the tang/ directory:  python3 secd/run_img_check.py
"""
import os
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
import sdstack
import secd_sim

MAIN = r"""
(define (outb l)
  (if (null? l) 0 (let ((u (putchar (car l)))) (outb (cdr l)))))
(define (go)
  (let ((e (read-expr)))
  (let ((code (compile e)))
  (let ((r (emit-img code)))
  (outb (cdr r))))))
(go)
"""

TEXT = (reader.READER_TEXT + sdstack.SD_TEXT
        + compsecd.COMPS_TEXT + imgsecd.IMG_TEXT + MAIN)


def normalize(e):
    """Mirror run_comp_check.normalize: () params read as None
    become [] for compile_expr."""
    if isinstance(e, list):
        if e and e[0] == 'lambda' and len(e) >= 2:
            params = e[1] if e[1] is not None else []
            return ['lambda', params] + [normalize(x) for x in e[2:]]
        return [normalize(x) for x in e]
    return e


def main():
    cases = []
    for i, (name, expr, _exp) in enumerate(secd_sim.TESTS):
        cases.append((f'TESTS[{i}] {name}', expr))
    return run(cases)


def run(cases):
    code, _ = prog.compile_program_text(TEXT, [('STOP',)])
    ok = 0
    tmp = os.path.join(HERE, 'build', 'img_ref.bin')
    for name, expr in cases:
        text = prog.render(expr)
        heap, regs = export_image.build(
            normalize(prog.parse_all(text)[0]), [('STOP',)])
        export_image.write_bin(heap, regs, tmp)
        want = open(tmp, 'rb').read()
        m = golden.PrintSECD(code)
        m.input = [ord(ch) for ch in text] + [32]
        m.run(limit=2_000_000_000)
        got = bytes(m.out_chars)
        good = got == want
        ok += good
        print(f'{name}: {"OK" if good else "MISMATCH"} '
              f'({len(got)} vs {len(want)} bytes)')
        if not good:
            for i, (a, b) in enumerate(zip(got, want)):
                if a != b:
                    print(f'  first diff at {i}: got {a} want {b}')
                    break
    print(f'IMG ENCODER: {ok}/{len(cases)} cases match')
    return 0 if ok == len(cases) else 1


if __name__ == '__main__':
    sys.exit(main())
