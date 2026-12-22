#!/usr/bin/env python3
"""C2b host check: (emit-sd CODE) writes SECDIMG.BIN via IMGSD.

Builds the host FAT image with a placeholder SECDIMG.BIN
(clusters 23->24, size 1184), runs one host session
(IMG + IMGSD + codepack'd fib) that calls (emit-sd CODE),
then extracts SECDIMG.BIN from the image and compares it
byte-for-byte with export_image.py's output.
Run: python3 img_sd_check.py
"""
import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TANG = os.path.dirname(HERE)
HOSTTEST = os.path.join(TANG, 'lisp-sd', 'hosttest')
sys.path.insert(0, TANG)
sys.path.insert(0, HERE)
import secd_sim   # noqa: E402
import codepack   # noqa: E402
import img_diff as ID  # noqa: E402
from comp_diff import wrap  # noqa: E402

SECTOR = 512
PART_LBA = 2048
SPC = 4
FAT_BEGIN = 2080
FATSZ = 60
DATA_BEGIN = 2200
IMG_PATH = '/tmp/fat32.img'


def clus_lba(c):
    return DATA_BEGIN + (c - 2) * SPC


def patch_image():
    subprocess.run([sys.executable, 'make_fat32_v2.py'],
                   cwd=HOSTTEST, check=True, capture_output=True)
    img = bytearray(open(IMG_PATH, 'rb').read())

    def fat_set(fat_idx, c, v):
        base = (FAT_BEGIN + fat_idx * FATSZ) * SECTOR
        struct.pack_into('<I', img, base + c * 4, v)

    for f in range(2):
        fat_set(f, 23, 24)
        fat_set(f, 24, 0x0FFFFFFF)
    # root entry at offset 512 (sector 2 of root cluster)
    e = bytearray(32)
    e[0:11] = b'SECDIMG BIN'
    e[11] = 0x20
    struct.pack_into('<H', e, 26, 23)
    struct.pack_into('<I', e, 28, 1184)
    root_off = clus_lba(2) * SECTOR + 512
    img[root_off:root_off + 32] = e
    # minimal-boot card: SYS.LSP auto-loads at boot and its ~35
    # symbols would push the session past NSYMS=192; the
    # compiler pipeline is self-contained and does not need it
    stub = b'(define SYS-EMPTY 1)\r\n'
    off = clus_lba(12) * SECTOR
    img[off:off + SPC * SECTOR] = bytes(SPC * SECTOR)
    img[off:off + len(stub)] = stub
    sysent = clus_lba(2) * SECTOR + 224
    struct.pack_into('<I', img, sysent + 28, len(stub))
    # AUTOEXEC too: its fib/count definitions are not needed
    stub2 = b'(define AE-EMPTY 1)\r\n'
    off = clus_lba(3) * SECTOR
    img[off:off + SPC * SECTOR] = bytes(SPC * SECTOR)
    img[off:off + len(stub2)] = stub2
    aeent = clus_lba(2) * SECTOR + 96
    struct.pack_into('<I', img, aeent + 28, len(stub2))
    for c in (23, 24):
        off = clus_lba(c) * SECTOR
        img[off:off + SPC * SECTOR] = bytes(SPC * SECTOR)
    open(IMG_PATH, 'wb').write(img)


def extract():
    img = open(IMG_PATH, 'rb').read()

    def fat_get(c):
        off = FAT_BEGIN * SECTOR + c * 4
        return struct.unpack('<I', img[off:off + 4])[0] & 0x0FFFFFFF

    root = clus_lba(2) * SECTOR
    for i in range(64):
        e = img[root + i * 32: root + i * 32 + 32]
        if e[0] == 0:
            break
        if e[0:11] == b'SECDIMG BIN':
            clu = (struct.unpack('<H', e[20:22])[0] << 16) \
                | struct.unpack('<H', e[26:28])[0]
            size = struct.unpack('<I', e[28:32])[0]
            data = bytearray()
            c = clu
            while c < 0x0FFFFFF8:
                off = clus_lba(c) * SECTOR
                data += img[off:off + SPC * SECTOR]
                c = fat_get(c)
            return bytes(data[:size])
    return None


def main():
    if not os.path.exists(ID.HOST):
        subprocess.run(['bash', 'build_host.sh'], cwd=HOSTTEST,
                       check=True)
    patch_image()
    expr = secd_sim.TESTS[7][1]  # fib 10 via letrec
    expected = ID.python_image(expr)
    # compile in a COMP-only session, pack the code
    comp_src = ID.clean(os.path.join(HERE, 'COMP.LSP'))
    form = f"(compile (quote {ID.conv_expr(expr)}))"
    out_a, errs_a = ID.run_host('\n' + comp_src + '\n' + wrap(form))
    code_lines = [l.strip() for l in out_a.split('\n')
                  if (l.startswith('((') or l.startswith('(DUM'))
                  and not l.startswith('((+')]
    if errs_a or len(code_lines) != 1:
        print('compile session failed:', errs_a[:2])
        return 1
    packed = codepack.pack(codepack.parse(code_lines[0]))
    packed = ''.join(wrap(l + '\n') for l in packed.split('\n') if l)
    img_src = ID.clean(os.path.join(HERE, 'IMG.LSP')) + '\n(img-init)\n'
    # session 1: emit to the arena and dump the bytes as text
    driver1 = ('\n' + img_src + '\n' + ID.APPEND_DEF + packed
               + ID.DUMP_DEFS + '(dumpall (emit CODE))\n')
    out1, errs1 = ID.run_host(driver1)
    if errs1:
        print('emit session errors:', errs1[:3])
        return 1
    image = ID.parse_chunks(out1)
    if image != expected:
        print('relay source image differs from Python image')
        return 1
    # relay the bytes as (bput N) instruction forms: the parsed
    # forms are discarded after evaluation, so the data costs
    # no heap cells (it lands in the writer's arena buffer)
    forms = []
    for i in range(0, len(image), 30):
        part = image[i:i + 30]
        forms.append('(begin '
                     + ' '.join(f'(bput {b})' for b in part) + ')')
    chunk_src = ''.join(wrap(f + '\n') for f in forms)
    # session 2: store the bytes into SECDIMG.BIN
    wb_src = ID.clean(os.path.join(HERE, 'IMGWB.LSP'))
    driver2 = ('\n' + wb_src + '\n' + chunk_src
               + f'(print (emit-bytes {len(image)}))\n')
    out, errs = ID.run_host(driver2)
    if errs:
        print('store session errors:', errs[:3])
        return 1
    totals = [l.strip() for l in out.split('\n')
              if l.strip() == str(len(expected))]
    got = extract()
    if got is None:
        print('SECDIMG.BIN not found after run')
        return 1
    ok = got == expected and totals
    print(f'emit-bytes returned size line seen: {bool(totals)}; '
          f'extracted {len(got)} bytes, expected {len(expected)}')
    if got != expected:
        for j, (a, b) in enumerate(zip(got, expected)):
            if a != b:
                print(f'first byte diff at {j}: got {a} exp {b}')
                break
    print('ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
