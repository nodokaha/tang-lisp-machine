#!/usr/bin/env python3
"""Standard-boot REPRODUCTION test (Verilator top, tb_boot.cpp).

The card's SECDIMG.BIN holds the full compiler image
(102,064 bytes, a 50-cluster chain at sim geometry). The
machine must SD-boot it directly, read the fib program text,
compile, write PROG.BIN, swap names and print 1080 / 777.

On real hardware (2026-12-07) this exact setup stopped with
only "FAULTS 6 WB 6" while the same image ran fine when
UART-loaded. This test tells us whether the fault is in the
RTL/sink/sd_boot logic (reproduces here) or specific to the
real board's timing.

Run from the tang/ directory:  python3 secd/run_bootbig_tests.py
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
import run_sd_check

BUILD = os.path.join(HERE, 'build')
OBJ = os.path.join(BUILD, 'bootobj')
TB = os.path.join(OBJ, 'boot_tb')

FIRST = 3          # first cluster of SECDIMG.BIN
NCLU_IMG = 50      # clusters for the 102,064-byte image
PROG_CLU = FIRST + NCLU_IMG   # 53


def build_tb():
    if os.path.exists(TB):
        return
    os.makedirs(OBJ, exist_ok=True)
    env = dict(os.environ)
    env['PATH'] = os.path.expanduser(
        '~/workspace/oss-cad/oss-cad-suite/bin') + ':' + env['PATH']
    files = ['secd_cpu.v', 'secd_pager.v', 'uart.v', 'tlhs_sink.v',
             'sd_boot.v', 'sd_spi.v', 'sdram_ctrl.v',
             'sdram_model.v', 'secd_top.v', 'tb_top.v']
    cmd = (['verilator', '--cc']
           + [os.path.join(HERE, f) for f in files]
           + ['--top-module', 'tb_top', '--exe',
              os.path.join(HERE, 'tb_boot.cpp'),
              '-o', 'boot_tb', '-Mdir', OBJ, '-Wno-fatal'])
    subprocess.run(cmd, check=True, env=env,
                   stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', OBJ, '-f', 'Vtb_top.mk'],
                   check=True, env=env, stdout=subprocess.DEVNULL)


def build_fat(boot_bytes):
    img = run_sd_check.build_image()
    spc = run_sd_check.SPC
    datab = run_sd_check.DATAB
    fatb = run_sd_check.FATB
    fatsz = run_sd_check.FATSZ
    nfats = run_sd_check.NFATS
    csize = spc * 512

    def coff(c):
        return (datab + (c - 2) * spc) * 512

    # SECDIMG.BIN: chain FIRST .. FIRST+NCLU_IMG-1, real content
    for i, c in enumerate(range(FIRST, FIRST + NCLU_IMG)):
        chunk = boot_bytes[i * csize:(i + 1) * csize]
        img[coff(c):coff(c) + len(chunk)] = chunk
    # PROG.BIN: 2 clusters at PROG_CLU, size 4096, zeros
    for f in range(nfats):
        base = (fatb + f * fatsz) * 512
        for c in range(FIRST, FIRST + NCLU_IMG - 1):
            struct.pack_into('<I', img, base + c * 4, c + 1)
        struct.pack_into('<I', img,
                         base + (FIRST + NCLU_IMG - 1) * 4,
                         0x0FFFFFFF)
        struct.pack_into('<I', img, base + PROG_CLU * 4,
                         PROG_CLU + 1)
        struct.pack_into('<I', img, base + (PROG_CLU + 1) * 4,
                         0x0FFFFFFF)
    d = datab * 512
    struct.pack_into('<I', img, d + 28, len(boot_bytes))
    d2 = d + 32
    img[d2:d2 + 11] = b'PROG    BIN'
    img[d2 + 11] = 0x20
    struct.pack_into('<H', img, d2 + 26, PROG_CLU)
    struct.pack_into('<I', img, d2 + 28, 4096)
    return img


def ref_image():
    expr = prog.transform(prog.parse_all(rcc.FIB_PROG))
    heap, regs = export_image.build(expr, [('PRINT',), ('STOP',)])
    p = os.path.join(BUILD, 'boot_ref.bin')
    export_image.write_bin(heap, regs, p)
    return open(p, 'rb').read()


def main():
    build_tb()
    boot_bytes = open(os.path.join(BUILD, 'boot_hw.bin'),
                      'rb').read()
    want = ref_image()
    fat = build_fat(boot_bytes)
    fatp = os.path.join(BUILD, 'bootbig_fat.img')
    open(fatp, 'wb').write(bytes(fat))
    empty = os.path.join(BUILD, 'bootbig_empty.bin')
    open(empty, 'wb').close()
    inp = os.path.join(BUILD, 'bootbig_in.txt')
    open(inp, 'w').write(rcc.FIB_PROG + ' *eof*\n')
    outp = os.path.join(BUILD, 'bootbig_out.txt')
    imgout = os.path.join(BUILD, 'bootbig_img.bin')
    r = subprocess.run([TB, empty, inp, fatp, outp, imgout,
                        '5000000'],
                       capture_output=True, text=True,
                       timeout=7200)
    print(r.stdout[-600:])
    if r.returncode != 0:
        print('TB FAILED', r.returncode, r.stderr[-300:])
        return 1
    tx = open(outp, 'rb').read()
    img2 = open(imgout, 'rb').read()
    s_sz, s_ct = rbc.file_by_name(bytearray(img2),
                                  b'SECDIMG BIN')
    p_sz, p_ct = rbc.file_by_name(bytearray(img2),
                                  b'PROG    BIN')
    ok = (b'1080' in tx and b'777' in tx
          and s_sz == len(want) and s_ct == want
          and p_sz == len(boot_bytes) and p_ct == boot_bytes)
    print('TX:', tx)
    print('SECDIMG:', s_sz, s_ct == want,
          'PROG:', p_sz, p_ct == boot_bytes)
    print('BOOTBIG RTL:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
