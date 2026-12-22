#!/usr/bin/env python3
"""Standard-boot chain on the Verilator top (tb_chain.cpp).

Card starts as tonight's hardware did: SECDIMG.BIN holds the
old fib image (SD boot prints 55). The boot image (compiler
environment) is UART-loaded and fed the fib program text:
it compiles, writes PROG.BIN, swaps the directory names and
prints 1080 / 777. A second run fed "(swap)" must swap the
names back.

Run from the tang/ directory:  python3 secd/run_boot_tests.py
"""
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import export_image
import prog
import run_boot_check as rbc
import run_chain_check as rcc
import run_chain_tests as rct
import run_sd_check
import secd_sim

BUILD = os.path.join(HERE, 'build')
TB = rct.TB


def old_fib():
    heap, regs = export_image.build(
        secd_sim.TESTS[7][1], [('PRINT',), ('STOP',)])
    p = os.path.join(BUILD, 'boot_oldfib.bin')
    export_image.write_bin(heap, regs, p)
    return open(p, 'rb').read()


def ref_image():
    expr = prog.transform(prog.parse_all(rcc.FIB_PROG))
    heap, regs = export_image.build(expr, [('PRINT',), ('STOP',)])
    p = os.path.join(BUILD, 'boot_ref.bin')
    export_image.write_bin(heap, regs, p)
    return open(p, 'rb').read()


def boot_image():
    p = os.path.join(BUILD, 'boot_hw.bin')
    code, cexpr = prog.compile_program_text(rbc.BOOT_TEXT,
                                            [('STOP',)])
    heap, regs = export_image.build(cexpr, [('STOP',)])
    export_image.write_bin(heap, regs, p)
    return p


def fat_with_oldfib(old):
    img = rbc.build_image2()
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    coff = (datab + (3 - 2) * spc) * 512
    img[coff:coff + len(old)] = old
    struct.pack_into('<I', img, datab * 512 + 28, len(old))
    return img


def run_tb(img_bin, inp_text, fat, tag):
    inp = os.path.join(BUILD, 'boot_%s_in.txt' % tag)
    outp = os.path.join(BUILD, 'boot_%s_out.txt' % tag)
    imgout = os.path.join(BUILD, 'boot_%s_img.bin' % tag)
    open(inp, 'w').write(inp_text)
    fatp = os.path.join(BUILD, 'boot_%s_fat.img' % tag)
    open(fatp, 'wb').write(bytes(fat))
    r = subprocess.run([TB, img_bin, inp, fatp, outp, imgout,
                        '5000000'],
                       capture_output=True, text=True,
                       timeout=7200)
    if r.returncode != 0:
        print(tag, 'TB FAILED', r.returncode, r.stderr[-300:])
        return None, None
    return open(outp, 'rb').read(), open(imgout, 'rb').read()


def main():
    rct.build_tb()
    old = old_fib()
    want = ref_image()
    bimg = boot_image()
    print('boot image:', os.path.getsize(bimg), 'bytes')

    fat0 = fat_with_oldfib(old)
    tx1, img1 = run_tb(bimg, rcc.FIB_PROG + ' *eof*\n', fat0, 'r1')
    if tx1 is None:
        return 1
    s_sz, s_ct = rbc.file_by_name(bytearray(img1),
                                  b'SECDIMG BIN')
    p_sz, p_ct = rbc.file_by_name(bytearray(img1),
                                  b'PROG    BIN')
    ok1 = (b'1080' in tx1 and b'777' in tx1
           and s_sz == len(want) and s_ct == want
           and p_sz == len(old) and p_ct == old)
    print('run1 TX:', tx1)
    print('run1 SECDIMG:', s_sz, s_ct == want,
          'PROG:', p_sz, p_ct == old)

    tx2, img2 = run_tb(bimg, '(swap) *eof*\n',
                       bytearray(img1), 'r2')
    if tx2 is None:
        return 1
    s2_sz, s2_ct = rbc.file_by_name(bytearray(img2),
                                    b'SECDIMG BIN')
    p2_sz, p2_ct = rbc.file_by_name(bytearray(img2),
                                    b'PROG    BIN')
    ok2 = (b'777' in tx2
           and s2_sz == len(old) and s2_ct == old
           and p2_sz == len(want) and p2_ct == want)
    print('run2 TX:', tx2)
    print('run2 SECDIMG:', s2_sz, s2_ct == old,
          'PROG:', p2_sz, p2_ct == want)

    ok = ok1 and ok2
    print('BOOT RTL:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
