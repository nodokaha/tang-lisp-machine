#!/usr/bin/env python3
"""OS stage O3 check (Verilator top, tb_monitor.cpp): the
resident monitor running on the RTL, answering commands.

NOTE -- this loads the monitor over UART instead of
SD-booting it.  That was forced by sd_boot.v counting
streamed file bytes in a 17-bit strm_cnt: at byte 131072
it wrapped to 0, the DEST_SINK magic check re-armed, a
payload byte failed the 'T' comparison, magic_bad latched
and the boot fell back to UART hunting, so SD boot only
worked for images under 128 KiB.  strm_cnt was widened
to 32 bits on 2026-12-14 and SD-booting the 214,808B
monitor image is now verified on RTL (mon> prompt, then
(run fib) -> 55; build/check_monboot.py, needs a cycle
cap well above 200M -- the command itself is slow).
Re-synthesis is still pending.  This test keeps the UART
path, verifying the monitor on the RTL through
the other load path, the one the restore flow uses: the
card SD-boots a small fib image (prints 55, halts), the
monitor image is TLHS-loaded over UART, then commands
(ls) and (run fib) -> 55 are fed line by line, synced
on the "mon> " prompt (tb_monitor.cpp; fixed pacing
would lose the next line's bytes in the UART's 1-byte
holding register while a command executes), with the
bootbig 5,000,000-cycle gap between characters of a
line, and *eof* halts the monitor.

Run from the tang/ directory:  python3 secd/run_monitor_tests.py
"""
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import monitorsecd
import run_chain_check as rcc
import run_monitor_check as rmc
import run_sd_check

BUILD = os.path.join(HERE, 'build')
OBJ = os.path.join(BUILD, 'monitorobj')
TB = os.path.join(OBJ, 'monitor_tb')

PART = run_sd_check.PART
SPC = run_sd_check.SPC
RES = run_sd_check.RES
NFATS = run_sd_check.NFATS
FATSZ = run_sd_check.FATSZ
FATB = PART + RES
DATAB = FATB + NFATS * FATSZ
NCLUST = 256


def build_tb():
    if os.path.exists(TB) and os.path.getmtime(TB) >= \
            os.path.getmtime(os.path.join(HERE, 'tb_monitor.cpp')):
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
              os.path.join(HERE, 'tb_monitor.cpp'),
              '-o', 'monitor_tb', '-Mdir', OBJ, '-Wno-fatal'])
    subprocess.run(cmd, check=True, env=env,
                   stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', OBJ, '-f', 'Vtb_top.mk'],
                   check=True, env=env, stdout=subprocess.DEVNULL)


def build_fat(files):
    """files: [(name11, data, n_clusters)] on fresh chains."""
    total = DATAB + NCLUST * SPC
    img = bytearray(total * 512)
    img[446] = 0x80
    img[446 + 4] = 0x0C
    struct.pack_into('<I', img, 446 + 8, PART)
    struct.pack_into('<I', img, 446 + 12, total - PART)
    img[510] = 0x55
    img[511] = 0xAA
    b = PART * 512
    struct.pack_into('<H', img, b + 11, 512)
    img[b + 13] = SPC
    struct.pack_into('<H', img, b + 14, RES)
    img[b + 16] = NFATS
    struct.pack_into('<I', img, b + 32, total - PART)
    struct.pack_into('<I', img, b + 36, FATSZ)
    struct.pack_into('<I', img, b + 44, 2)
    csize = SPC * 512
    for f in range(NFATS):
        base = (FATB + f * FATSZ) * 512
        struct.pack_into('<I', img, base + 0, 0x0FFFFFF8)
        struct.pack_into('<I', img, base + 4, 0x0FFFFFFF)
        struct.pack_into('<I', img, base + 8, 0x0FFFFFFF)
    first = 3
    for idx, (name, data, nclu) in enumerate(files):
        assert len(data) <= nclu * csize, name
        for f in range(NFATS):
            base = (FATB + f * FATSZ) * 512
            for c in range(first, first + nclu - 1):
                struct.pack_into('<I', img, base + c * 4, c + 1)
            struct.pack_into('<I', img,
                             base + (first + nclu - 1) * 4,
                             0x0FFFFFFF)
        for i in range(nclu):
            chunk = data[i * csize:(i + 1) * csize]
            s = (DATAB + (first + i - 2) * SPC) * 512
            img[s:s + len(chunk)] = chunk
        d = DATAB * 512 + idx * 32
        img[d:d + 11] = name
        img[d + 11] = 0x20
        struct.pack_into('<H', img, d + 20, first >> 16)
        struct.pack_into('<H', img, d + 26, first & 0xFFFF)
        struct.pack_into('<I', img, d + 28, len(data))
        first += nclu
    return img


def file_by_name(img, name):
    d = DATAB * 512
    for i in range(16 * SPC):
        off = d + i * 32
        if img[off] == 0:
            break
        if bytes(img[off:off + 11]) == name:
            cl = struct.unpack_from('<H', img, off + 26)[0]
            cl |= struct.unpack_from('<H', img, off + 20)[0] << 16
            size = struct.unpack_from('<I', img, off + 28)[0]
            out = bytearray()
            c = cl
            while 2 <= c < 0x0FFFFFF8:
                s = (DATAB + (c - 2) * SPC) * 512
                out += img[s:s + SPC * 512]
                c = struct.unpack_from('<I', img,
                                       FATB * 512 + c * 4)[0]
            return size, bytes(out[:size])
    return None, None


def main():
    build_tb()
    os.makedirs(BUILD, exist_ok=True)
    mon_path = os.path.join(BUILD, 'monitor_hw.bin')
    size, cells = monitorsecd.build_image(mon_path)
    fib_print = rmc.image_bytes(rcc.FIB_PROG,
                                [('PRINT',), ('STOP',)])
    fib = rmc.image_bytes(rcc.FIB_PROG, [('STOP',)])
    print(f'monitor image: {size} bytes, {cells} cells; '
          f'fib image: {len(fib)} bytes')
    fat = build_fat([(b'SECDIMG BIN', fib_print, 1),
                     (b'PROG    BIN', bytes(4096), 2),
                     (b'FIB     BIN', fib, 1)])
    fatp = os.path.join(BUILD, 'monitor_fat.img')
    open(fatp, 'wb').write(bytes(fat))
    inp = os.path.join(BUILD, 'monitor_in.txt')
    open(inp, 'w').write('(ls)\n(run fib)\n*eof*\n')
    outp = os.path.join(BUILD, 'monitor_out.txt')
    imgout = os.path.join(BUILD, 'monitor_img.bin')
    # TB stdout is inherited so progress prints stream live
    # (the UART image send alone is ~0.93e9 cycles).
    r = subprocess.run([TB, mon_path, inp, fatp, outp, imgout,
                        '5000000'],
                       timeout=7200)
    if r.returncode != 0:
        print('TB FAILED', r.returncode)
        return 1
    tx = open(outp, 'rb').read()
    img2 = open(imgout, 'rb').read()
    want = (f'mon> SECDIMG.BIN {len(fib_print)}\n'
            f'PROG.BIN 4096\n'
            f'FIB.BIN {len(fib)}\n'
            f'mon> 55\n'
            f'mon> ').encode()
    s_sz, s_ct = file_by_name(bytearray(img2), b'SECDIMG BIN')
    f_sz, f_ct = file_by_name(bytearray(img2), b'FIB     BIN')
    ok = (tx.startswith(b'55') and want in tx
          and b'FAULTS ' in tx[tx.index(want) + len(want):]
          and s_ct == fib_print and f_ct == fib)
    print('TX:', tx)
    print('TX match:', want in tx,
          'SECDIMG intact:', s_ct == fib_print,
          'FIB intact:', f_ct == fib)
    print('MONITOR RTL:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
