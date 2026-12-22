#!/usr/bin/env python3
"""C3c-2b: the SD/FAT stack (sdstack.py) against the SPI card
model (sd_model.py), in the simulator.

Builds a small FAT32 image with an existing SECDIMG.BIN
(2 clusters, stale size), runs a program that mounts and
emit-bytes 600 known bytes, then checks the model image:
file content, directory size, and that emit-bytes returned
the total.

Run from the tang/ directory:  python3 secd/run_sd_check.py
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import golden
import prog
import sd_model
import sdstack

PART = 2048
SPC = 4
RES = 32
NFATS = 2
FATSZ = 100
FATB = PART + RES
DATAB = FATB + NFATS * FATSZ
NCLUST = 64


def build_image():
    total = DATAB + NCLUST * SPC
    img = bytearray(total * 512)
    # MBR: partition 1 at offset 446, LBA start at +8
    img[446] = 0x80
    img[446 + 4] = 0x0C
    struct.pack_into('<I', img, 446 + 8, PART)
    struct.pack_into('<I', img, 446 + 12, total - PART)
    img[510] = 0x55
    img[511] = 0xAA
    b = PART * 512
    struct.pack_into('<H', img, b + 11, 512)      # bytes/sector
    img[b + 13] = SPC
    struct.pack_into('<H', img, b + 14, RES)
    img[b + 16] = NFATS
    struct.pack_into('<I', img, b + 32, total - PART)
    struct.pack_into('<I', img, b + 36, FATSZ)
    struct.pack_into('<I', img, b + 44, 2)        # root cluster
    # FAT: cluster 2 = root dir (1 cluster), 3 -> 4 -> EOC
    for f in range(NFATS):
        base = (FATB + f * FATSZ) * 512
        struct.pack_into('<I', img, base + 0, 0x0FFFFFF8)
        struct.pack_into('<I', img, base + 4, 0x0FFFFFFF)
        struct.pack_into('<I', img, base + 8, 0x0FFFFFFF)
        struct.pack_into('<I', img, base + 12, 4)
        struct.pack_into('<I', img, base + 16, 0x0FFFFFFF)
    # root dir: SECDIMG.BIN at cluster 3, stale size 1184
    d = DATAB * 512
    img[d:d + 11] = b'SECDIMG BIN'
    img[d + 11] = 0x20
    struct.pack_into('<H', img, d + 26, 3)
    struct.pack_into('<I', img, d + 28, 1184)
    return img


def file_bytes(img):
    d = DATAB * 512
    size = struct.unpack_from('<I', img, d + 28)[0]
    cbase = (DATAB + (3 - 2) * SPC) * 512
    return size, bytes(img[cbase:cbase + size])


def main():
    img = build_image()
    card = sd_model.SDCard(img)
    data = bytes((i * 7 + 3) & 0xFF for i in range(600))
    src = '(' + ' '.join(str(x) for x in data) + ')'
    text = (sdstack.SD_TEXT +
            f"\n(set-car! SRC (quote {src}))\n"
            "(print (emit-bytes 600))\n")
    code, _ = prog.compile_program_text(text, [('STOP',)])
    m = golden.PrintSECD(code)
    m.sd_hook = card.exchange
    m.run(limit=2_000_000_000)
    size, content = file_bytes(card.img)
    ok = (m.printed == ['600'] and size == 600
          and content == data)
    print('printed:', m.printed)
    print('dir size:', size, 'content match:', content == data)
    print('SD STACK:', 'ALL PASS' if ok else 'FAIL')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
