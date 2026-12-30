#!/usr/bin/env python3
"""OS stage O3 check (sim): the resident monitor.

The monitor program (monitorsecd.full_text()) runs in the
simulator against a FAT card carrying SECDIMG.BIN /
PROG.BIN patterns (run_boot_check.build_image2) plus
FIB.BIN (STOP-only fib image) and BAD.BIN (same, one
payload byte flipped).  Four sessions:

1. command tour: (ls), (run fib), (run FIB.BIN), corrupt /
   missing / malformed runs, (save bar) + program, (run
   bar), overwrite save, (rm bar), unknown command,
   guarded (rm secdimg) and (save prog), (free), (ls).
   Exact putchar stream asserted; final FAT state checked
   host-side (patterns intact, BAR gone, free count).
2. save content: BAR.BIN bytes must equal the host
   reference image (STOP-only), as in C3c-2.
3. (swap) compat: names exchanged, 777 printed, halt.
4. bare-program compat: fib text + *eof* compiles to
   PROG.BIN, swaps, prints size + 777, halt -- the old
   standard-boot flow unchanged.

Run from the tang/ directory:  python3 secd/run_monitor_check.py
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
import monitorsecd
import prog
import run_boot_check as rbc
import run_chain_check as rcc
import run_sd_check
import sd_model

SQ_PROG = "(define (sq x) (* x x))\n(sq 12)\n"
CUBE_PROG = "(define (sq x) (* x (* x x)))\n(sq 3)\n"

_CODE = None


def image_bytes(text, cont):
    expr = prog.transform(prog.parse_all(text))
    heap, regs = export_image.build(expr, cont)
    with tempfile.NamedTemporaryFile(suffix='.bin',
                                     delete=False) as f:
        path = f.name
    try:
        export_image.write_bin(heap, regs, path)
        return open(path, 'rb').read()
    finally:
        os.unlink(path)


def add_file(img, name, content, cluster):
    """One-cluster root file on the run_sd_check geometry."""
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    fatb = run_sd_check.FATB
    fatsz = run_sd_check.FATSZ
    assert len(content) <= spc * 512
    for f in range(run_sd_check.NFATS):
        base = (fatb + f * fatsz) * 512
        struct.pack_into('<I', img, base + cluster * 4, 0x0FFFFFFF)
    s = (datab + (cluster - 2) * spc) * 512
    img[s:s + len(content)] = content
    d = datab * 512
    for i in range(16 * spc):
        if img[d + i * 32] == 0:
            off = d + i * 32
            break
    img[off:off + 11] = name
    img[off + 11] = 0x20
    struct.pack_into('<H', img, off + 26, cluster)
    struct.pack_into('<I', img, off + 28, len(content))
    return img


def build_card(fib):
    img = rbc.build_image2()
    bad = bytearray(fib)
    bad[600] ^= 0xFF
    img = add_file(img, b'FIB     BIN', fib, 7)
    img = add_file(img, b'BAD     BIN', bytes(bad), 8)
    return img


def free_count(img):
    """Host-side free clusters, mirroring fs-mnt's MAXC."""
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    part = run_sd_check.PART
    fatsz = run_sd_check.FATSZ
    tot = struct.unpack_from('<I', img, part * 512 + 32)[0]
    nc = (tot - (datab - part)) // spc
    maxc = min(nc + 1, fatsz * 128 - 1)
    fatb = run_sd_check.FATB
    return sum(1 for c in range(2, maxc + 1)
               if struct.unpack_from(
                   '<I', img, fatb * 512 + c * 4)[0] == 0)


def run_monitor(img_bytes, text):
    global _CODE
    if _CODE is None:
        _CODE, _ = prog.compile_program_text(
            monitorsecd.full_text(), [('STOP',)])
    card = sd_model.SDCard(bytearray(img_bytes))
    m = golden.PrintSECD(_CODE)
    m.input = [ord(c) for c in text]
    m.sd_hook = card.exchange
    m.run(limit=2_000_000_000)
    return m, bytes(card.img)


def main():
    fib = image_bytes(rcc.FIB_PROG, [('STOP',)])
    bar1 = image_bytes(SQ_PROG, [('STOP',)])
    bar2 = image_bytes(CUBE_PROG, [('STOP',)])
    card = build_card(fib)
    ls_out = (f'SECDIMG.BIN {len(rbc.PAT_A)}\n'
              f'PROG.BIN {len(rbc.PAT_B)}\n'
              f'FIB.BIN {len(fib)}\n'
              f'BAD.BIN {len(fib)}\n')
    ok = True

    # --- session 1: command tour ---
    inp = ('(ls)\n(run fib)\n(run FIB.BIN)\n(run bad)\n(run)\n'
           '123\n(save)\n'
           '(save bar)\n' + SQ_PROG + '*eof*\n'
           '(run bar)\n'
           '(save bar)\n' + CUBE_PROG + '*eof*\n'
           '(run bar)\n(rm bar)\n(run bar)\n(run nope)\n'
           '(bogus)\n(rm secdimg)\n'
           '(save prog)\n(define (z) 1)\n(z)\n*eof*\n'
           ')\n(free)\n(ls)\n*eof*\n')
    want = ('mon> ' + ls_out
            + 'mon> 55\nmon> 55\n'
            + 'mon> ERR\n' * 4
            + 'mon> \n' + SQ_PROG + '*eof*\n'
            + f'{len(bar1)}\nmon> 144\n'
            + 'mon> \n' + CUBE_PROG + '*eof*\n'
            + f'{len(bar2)}\nmon> 27\n'
            + 'mon> OK\n'
            + 'mon> ERR\n' * 4
            + 'mon> \n(define (z) 1)\n(z)\n*eof*\nERR\n'
            + 'mon> ERR\n'
            + 'mon> {free}\n'
            + 'mon> ' + ls_out
            + 'mon> ')
    m1, after1 = run_monitor(card, inp)
    out1 = bytes(m1.out_chars).decode('latin1')
    free_host = free_count(bytearray(after1))
    want1 = want.format(free=free_host)
    s_sz, s_ct = rbc.file_by_name(bytearray(after1),
                                  b'SECDIMG BIN')
    p_sz, p_ct = rbc.file_by_name(bytearray(after1),
                                  b'PROG    BIN')
    b_sz, _ = rbc.file_by_name(bytearray(after1), b'BAR     BIN')
    ok1 = (out1 == want1 and m1.printed == []
           and s_ct == rbc.PAT_A and p_ct == rbc.PAT_B
           and b_sz is None)
    print('session1 transitions:', sum(m1.counts.values()))
    print('session1 output match:', out1 == want1,
          'free:', free_host, 'patterns intact:',
          s_ct == rbc.PAT_A and p_ct == rbc.PAT_B,
          'BAR gone:', b_sz is None)
    if out1 != want1:
        print(' got:', repr(out1))
        print(' want:', repr(want1))
    ok = ok and ok1

    # --- session 2: saved bytes identical to reference ---
    inp2 = '(save bar)\n' + SQ_PROG + '*eof*\n(run bar)\n*eof*\n'
    m2, after2 = run_monitor(card, inp2)
    out2 = bytes(m2.out_chars).decode('latin1')
    want2 = 'mon> \n' + SQ_PROG + f'*eof*\n{len(bar1)}\nmon> 144\nmon> '
    bb_sz, bb_ct = rbc.file_by_name(bytearray(after2),
                                    b'BAR     BIN')
    ok2 = out2 == want2 and bb_sz == len(bar1) and bb_ct == bar1
    print('session2 output match:', out2 == want2,
          'BAR.BIN bytes match:', bb_ct == bar1)
    ok = ok and ok2

    # --- session 3: (swap) compat ---
    m3, after3 = run_monitor(card, '(swap) *eof*\n')
    out3 = bytes(m3.out_chars).decode('latin1')
    s3_sz, s3_ct = rbc.file_by_name(bytearray(after3),
                                    b'SECDIMG BIN')
    p3_sz, p3_ct = rbc.file_by_name(bytearray(after3),
                                    b'PROG    BIN')
    ok3 = (m3.printed == ['777'] and out3 == 'mon> '
           and s3_ct == rbc.PAT_B and p3_ct == rbc.PAT_A)
    print('session3 swap printed:', m3.printed,
          'out:', repr(out3), 'names exchanged:',
          s3_ct == rbc.PAT_B and p3_ct == rbc.PAT_A)
    ok = ok and ok3

    # --- session 4: bare-program compat ---
    want4 = rbc.ref_image()
    m4, after4 = run_monitor(card, rcc.FIB_PROG + ' *eof*\n')
    out4 = bytes(m4.out_chars).decode('latin1')
    s4_sz, s4_ct = rbc.file_by_name(bytearray(after4),
                                    b'SECDIMG BIN')
    p4_sz, p4_ct = rbc.file_by_name(bytearray(after4),
                                    b'PROG    BIN')
    ok4 = (m4.printed == [str(len(want4)), '777']
           and out4 == 'mon> \n(fib 10)\n *eof*\n'
           and s4_ct == want4 and p4_ct == rbc.PAT_A)
    print('session4 bare printed:', m4.printed,
          'out:', repr(out4), 'SECDIMG is fib:', s4_ct == want4,
          'PROG pattern A:', p4_ct == rbc.PAT_A)
    ok = ok and ok4

    # --- session 5: OS commands help/cp/mv/cat ---
    inp5 = ('(help)\n(cp fib bak)\n(run bak)\n(mv bak bak2)\n'
            '(run bak)\n(run bak2)\n(cat nope)\n(cp fib secdimg)\n'
            '*eof*\n')
    m5, after5 = run_monitor(card, inp5)
    out5 = bytes(m5.out_chars).decode('latin1')
    want5 = ('mon> ls run save rm cat cp mv free eval help\n'
             'mon> OK\nmon> 55\nmon> OK\nmon> ERR\nmon> 55\n'
             'mon> ERR\nmon> ERR\nmon> ')
    ok5 = out5 == want5
    print('session5 os commands:', ok5)
    if not ok5:
        print(' got:', repr(out5))
    ok = ok and ok5

    # --- session 6: (eval FORM...) comp->iv-run ---
    inp6 = ('(eval (+ 1 2))\n'
            '(eval ((lambda (x) (* x x)) 7))\n'
            '(eval (define (sq x) (* x x)) (sq 9))\n'
            '(eval (cons 1 (cons 2 (quote ()))) )\n'
            '(eval (if (< 1 2) 10 20))\n'
            '(eval nosuchvar)\n'
            '(eval)\n'
            '(run fib)\n'
            '*eof*\n')
    m6, after6 = run_monitor(card, inp6)
    out6 = bytes(m6.out_chars).decode('latin1')
    want6 = ('mon> 3\nmon> 49\nmon> 81\nmon> (1 2)\n'
             'mon> 10\nmon> ERR\nmon> ERR\nmon> 55\nmon> ')
    ok6 = out6 == want6
    print('session6 eval:', ok6,
          'transitions:', sum(m6.counts.values()))
    if not ok6:
        print(' got:', repr(out6))
        print(' want:', repr(want6))
    ok = ok and ok6

    print('MONITOR:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
