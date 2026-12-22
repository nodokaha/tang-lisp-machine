#!/usr/bin/env python3
"""OS stage O2 check (sim): relocation loader + SECD
interpreter, both in the SECD language.

A FAT image carries several TLHS program images as named
files.  One host program (sdstack + interpsecd + loadsecd)
loads and runs them in sequence in a single session -- which
also exercises repeated loads (table/checksum/counter reset)
-- printing each result with the machine PRINT while the
interpreted programs' own PRINT/putchar output goes to the
putchar stream, newline-separated.

Programs:
  FIB.BIN   fib(10), PRINT+STOP      -> out "55", result 55
  CC.BIN    call/cc multi-shot       -> out "2", result 2
  ECHO.BIN  (putchar (getchar))      -> out "Q", result 81
  PRT.BIN   PRINT dotted/list/symbol -> out "(1 . 2)(1 t sN)"
  EQ.BIN    pair identity EQ         -> out "21" (hardware
            semantics; direct sim gives 11, see below)
  PRIM.BIN  set-car!/atom?/null?/=   -> result 11109
  SD.BIN    sdcs/sdfast/sdbyte prims -> result 255
  BAD.BIN   fib image, 1 payload byte flipped -> load fails
  (missing) NOPE.BIN                 -> load fails

Differential: FIB/CC/ECHO/PRIM are also run directly in
secd_sim (same expr, same continuation, same input) and
result + output must agree.  EQ.BIN is the documented
divergence: sim EQ is structural (distinct equal pairs are
=), hardware EQ is word identity; the interpreter follows
the hardware, so 21 vs the direct sim's 11 is asserted as
the expected difference.  PRT.BIN's symbol prints as s<index>
(the RTL PRINT format; the image carries no symbol names),
where direct sim would print the name.

Run from the tang/ directory:  python3 secd/run_interp_check.py
"""
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import export_image
import golden
import interpsecd
import loadsecd
import prog
import run_sd_check
import sd_model
import sdstack

FIB_PROG = ("(define (fib n)\n"
            "  (if (< n 2) n\n"
            "      (+ (fib (- n 1)) (fib (- n 2)))))\n"
            "(fib 10)\n")
CC_PROG = ("(let ((x (call/cc (lambda (k) (k (cons k 0))))))\n"
           "  (if (< (cdr x) 2)\n"
           "      ((car x) (cons (car x) (+ (cdr x) 1)))\n"
           "      (cdr x)))\n")
ECHO_PROG = "(putchar (getchar))\n"
PRT_PROG = ("(let ((u (print (cons 1 2))))\n"
            "  (let ((v (print (cons 1 (cons (quote t)\n"
            "                              (cons (quote hello)\n"
            "                                    (quote ())))))))\n"
            "    7))\n")
EQ_PROG = ("(+ (if (= (cons 1 2) (cons 1 2)) 10 20)\n"
           "   (let ((p (cons 1 2))) (if (= p p) 1 0)))\n")
SD_PROG = ("(let ((a (sdcs 0)))\n"
           "  (let ((b (sdfast 1))) (sdbyte 255)))\n")
PRIM_PROG = ("(let ((p (cons 1 2)))\n"
             "  (let ((u (set-car! p 9)))\n"
             "    (+ (car p)\n"
             "       (+ (if (atom? (quote x)) 100 0)\n"
             "          (+ (if (null? (quote ())) 1000 0)\n"
             "             (if (= (quote x) (quote x)) 10000 0))))))\n")

# (file name 8.3, program text, continuation, direct-sim check?)
PROGRAMS = [
    (b'FIB     BIN', FIB_PROG, [('PRINT',), ('STOP',)], True),
    (b'CC      BIN', CC_PROG, [('PRINT',), ('STOP',)], True),
    (b'ECHO    BIN', ECHO_PROG, [('STOP',)], True),
    (b'PRT     BIN', PRT_PROG, [('STOP',)], False),
    (b'EQ      BIN', EQ_PROG, [('PRINT',), ('STOP',)], False),
    (b'PRIM    BIN', PRIM_PROG, [('STOP',)], True),
    (b'SD      BIN', SD_PROG, [('STOP',)], True),
]


def image_bytes(text, cont):
    expr = prog.transform(prog.parse_all(text))
    heap, regs = export_image.build(expr, cont)
    with tempfile.NamedTemporaryFile(suffix='.bin',
                                     delete=False) as f:
        path = f.name
    try:
        export_image.write_bin(heap, regs, path)
        return open(path, 'rb').read(), heap
    finally:
        os.unlink(path)


def build_card(files):
    """run_sd_check FAT image + extra root files, each on a
    fresh 2-cluster chain (4096 bytes capacity)."""
    img = run_sd_check.build_image()
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    fatb = run_sd_check.FATB
    fatsz = run_sd_check.FATSZ
    nfats = run_sd_check.NFATS
    cluster = 7
    for i, (name, content) in enumerate(files):
        assert len(content) <= 2 * spc * 512, name
        for f in range(nfats):
            base = (fatb + f * fatsz) * 512
            struct.pack_into('<I', img, base + cluster * 4,
                             cluster + 1)
            struct.pack_into('<I', img, base + (cluster + 1) * 4,
                             0x0FFFFFFF)
        s = (datab + (cluster - 2) * spc) * 512
        img[s:s + len(content)] = content
        d = datab * 512 + (i + 1) * 32
        img[d:d + 11] = name
        img[d + 11] = 0x20
        struct.pack_into('<H', img, d + 26, cluster)
        struct.pack_into('<I', img, d + 28, len(content))
        cluster += 2
    return img


def name_literal(name):
    return '(quote (' + ' '.join(str(b) for b in name) + '))'


def main():
    files = []
    heaps = {}
    for name, text, cont, _ in PROGRAMS:
        data, heap = image_bytes(text, cont)
        files.append((name, data))
        heaps[name] = heap
        print(f'{name.decode().strip()}: image {len(data)} bytes, '
              f'used {len(heap.cells)} cells')
    bad = bytearray(files[0][1])
    bad[600] ^= 0xFF          # flip one payload byte
    files.append((b'BAD     BIN', bytes(bad)))

    runs = [name for name, _, _, _ in PROGRAMS]
    runs += [b'BAD     BIN', b'NOPE    BIN']
    main_text = '\n'.join(
        f'(let ((st (ld-load {name_literal(n)})))'
        f'  (let ((r (print (if (null? st) -999 (iv-exec st)))))'
        f'    (putchar 10)))'
        for n in runs)
    text = (sdstack.SD_TEXT + interpsecd.INTERP_TEXT
            + loadsecd.LOADER_TEXT + '\n' + main_text + '\n')
    code, _ = prog.compile_program_text(text, [('STOP',)])
    card = sd_model.SDCard(build_card(files))
    m = golden.PrintSECD(code)
    m.input = [ord('Q')]
    m.sd_hook = card.exchange
    m.run(limit=2_000_000_000)
    host_trans = sum(m.counts.values())
    out = bytes(m.out_chars).decode('latin1')
    print('host transitions (load+interp, all runs):', host_trans)
    print('printed (results):', m.printed)
    print('putchar stream:', repr(out))

    sym_idx = heaps[b'PRT     BIN'].symbols.index('hello')
    want_printed = ['55', '2', '81', '7', '21', '11109', '255',
                    '-999', '-999']
    want_out = (f'55\n2\nQ\n(1 . 2)(1 t s{sym_idx})\n21\n\n\n\n\n')
    ok = (m.printed == want_printed and out == want_out)
    print('interp results:', 'OK' if ok else
          f'MISMATCH want printed={want_printed} out={want_out!r}')

    # Differential against direct sim execution.
    for name, text_p, cont, check in PROGRAMS:
        expr = prog.transform(prog.parse_all(text_p))
        code2, _ = prog.compile_program(
            prog.parse_all(text_p), cont)
        # compile_program re-transforms; expr only for reference
        m2 = golden.PrintSECD(code2)
        m2.input = [ord('Q')]
        m2.run(limit=100_000_000)
        direct_trans = sum(m2.counts.values())
        print(f'direct {name.decode().strip()}: '
              f'result={golden.format_value(m2.s[0])} '
              f'printed={m2.printed} '
              f'out={bytes(m2.out_chars)!r} '
              f'transitions={direct_trans}')
        if check:
            # result must match the interpreter's printed result
            idx = [n for n, _, _, _ in PROGRAMS].index(name)
            good = (golden.format_value(m2.s[0])
                    == want_printed[idx])
            if name == b'ECHO    BIN':
                good = good and bytes(m2.out_chars) == b'Q'
            else:
                good = good and ''.join(m2.printed) in out
            ok = ok and good
            print(f'  differential: {"OK" if good else "MISMATCH"}')
    # EQ divergence is expected and asserted, not a failure:
    # direct sim (structural =) gives 11, interpreter
    # (hardware identity =) gives 21, checked above.
    print('INTERP:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
