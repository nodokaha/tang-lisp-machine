#!/usr/bin/env python3
"""C3c-2: the full chain on the Verilator top (tb_chain.cpp).

The card model starts with a valid fib image in SECDIMG.BIN
(boot prints 55). The chain image is UART-loaded; the fib
program text follows with the *eof* sentinel. Afterwards the
card image must hold the on-machine-compiled fib image,
byte-identical to export_image's reference.

Run from the tang/ directory:  python3 secd/run_chain_tests.py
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
import run_chain_check as rcc
import run_sd_check

BUILD = os.path.join(HERE, 'build')
OBJ = os.path.join(BUILD, 'chainobj')
TB = os.path.join(OBJ, 'chain_tb')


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
              os.path.join(HERE, 'tb_chain.cpp'),
              '-o', 'chain_tb', '-Mdir', OBJ, '-Wno-fatal'])
    subprocess.run(cmd, check=True, env=env,
                   stdout=subprocess.DEVNULL)
    subprocess.run(['make', '-s', '-C', OBJ, '-f', 'Vtb_top.mk'],
                   check=True, env=env, stdout=subprocess.DEVNULL)


def main():
    build_tb()
    # reference: the fib program compiled by the Python chain
    expr = prog.transform(prog.parse_all(rcc.FIB_PROG))
    heap, regs = export_image.build(expr, [('PRINT',), ('STOP',)])
    ref_path = os.path.join(BUILD, 'chain_ref.bin')
    export_image.write_bin(heap, regs, ref_path)
    ref = open(ref_path, 'rb').read()

    # card image: run_sd_check geometry, with the OLD fib
    # image (TESTS[7] shape, 1184 bytes) in SECDIMG.BIN
    img = run_sd_check.build_image()
    import secd_sim
    heap7, regs7 = export_image.build(
        secd_sim.TESTS[7][1], [('PRINT',), ('STOP',)])
    old_path = os.path.join(BUILD, 'old_fib.bin')
    export_image.write_bin(heap7, regs7, old_path)
    old = open(old_path, 'rb').read()
    cbase = (run_sd_check.DATAB + (3 - 2) * run_sd_check.SPC) * 512
    img[cbase:cbase + len(old)] = old
    fat_path = os.path.join(BUILD, 'chain_fat.img')
    open(fat_path, 'wb').write(bytes(img))

    chain_bin = os.path.join(BUILD, 'chain_hw.bin')
    if not os.path.exists(chain_bin):
        code, cexpr = prog.compile_program_text(
            rcc.CHAIN_TEXT, [('STOP',)])
        heapc, regsc = export_image.build(cexpr, [('STOP',)])
        export_image.write_bin(heapc, regsc, chain_bin)
    inp_path = os.path.join(BUILD, 'chain_input.txt')
    open(inp_path, 'w').write(rcc.FIB_PROG + ' *eof*\n')
    out_path = os.path.join(BUILD, 'chain_out.txt')
    imgout_path = os.path.join(BUILD, 'chain_imgout.bin')
    # gap: the UART holds ONE byte (no FIFO) and the reader
    # stalls for long stretches (GC / paging) while reading, so
    # input bytes must be paced generously. At gap=100000 the
    # TF probe lost the first token's 'def' (read as "ine") and
    # the whole chain diverged downstream; gap=1000000 was
    # clean on the probe, the full chain gets 5000000 margin.
    r = subprocess.run([TB, chain_bin, inp_path, fat_path,
                        out_path, imgout_path, '5000000'],
                       capture_output=True, text=True,
                       timeout=7200)
    print(r.stdout[-500:])
    if r.returncode != 0:
        print('TB FAILED', r.returncode, r.stderr[-300:])
        return 1
    tx = open(out_path, 'rb').read()
    img2 = open(imgout_path, 'rb').read()
    size, content = run_sd_check.file_bytes(bytearray(img2))
    ok = (tx.startswith(b'55FAULTS 51 WB 0\n')
          and b'1080' in tx
          and size == len(ref) and content == ref)
    print('TX:', tx)
    print('written size:', size, 'ref size:', len(ref),
          'bytes match:', content == ref)
    print('CHAIN RTL:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
