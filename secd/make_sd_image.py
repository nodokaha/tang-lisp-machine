#!/usr/bin/env python3
"""M2 検証用の FAT32 カードイメージ生成（実カードと同じ形状）。

実カードの形状（TangLisp の fat_mount 実測値）：
  パーティション開始 LBA 2048、spc=16、fat_begin=5304
  （= 2048 + reserved 3256）、nfats=2、fatsz=14756、
  data_begin=34816（= 5304 + 2*14756）、root_cluster=2。
SECDIMG.BIN（TLHS イメージ）をルートに置く。検証用に
ボリュームラベルと別ファイル（CONFIG.LSP）を前に置き、
名前の不一致スキップも踏ませる。

使い方: make_sd_image.py <tlhs.bin> <out.img> [--no-file|--corrupt]
"""
import struct
import sys

PART_LBA = 2048
RESERVED = 3256
NFATS = 2
FATSZ = 14756
SPC = 16
FAT_BEGIN = PART_LBA + RESERVED          # 5304
DATA_BEGIN = FAT_BEGIN + NFATS * FATSZ   # 34816
ROOT_CLU = 2
FILE_CLU = 3
TOTSEC_PART = 32800                       # パーティションのセクタ数
TOTAL_SEC = PART_LBA + TOTSEC_PART


def dirent(name83, attr, cluster, size):
    e = bytearray(32)
    e[0:11] = name83.encode('ascii')
    e[11] = attr
    struct.pack_into('<H', e, 20, (cluster >> 16) & 0xFFFF)
    struct.pack_into('<H', e, 26, cluster & 0xFFFF)
    struct.pack_into('<I', e, 28, size)
    return e


def main():
    tlhs_path, out_path = sys.argv[1], sys.argv[2]
    opts = sys.argv[3:]
    data = open(tlhs_path, 'rb').read()
    if '--corrupt' in opts:
        d = bytearray(data)
        d[600] ^= 0xFF          # ペイロード内を 1 バイト壊す
        data = bytes(d)
    assert len(data) <= SPC * 512

    img = bytearray(TOTAL_SEC * 512)

    # ---- MBR ----
    img[0x1BE + 4] = 0x0C                       # type: FAT32 LBA
    struct.pack_into('<I', img, 0x1C6, PART_LBA)
    struct.pack_into('<I', img, 0x1CA, TOTSEC_PART)
    img[510] = 0x55
    img[511] = 0xAA

    # ---- BPB ----
    b = PART_LBA * 512
    img[b:b + 3] = b'\xEB\x58\x90'
    img[b + 3:b + 11] = b'MSWIN4.1'
    struct.pack_into('<H', img, b + 11, 512)    # bytes/sector
    img[b + 13] = SPC
    struct.pack_into('<H', img, b + 14, RESERVED)
    img[b + 16] = NFATS
    img[b + 21] = 0xF8                          # media
    struct.pack_into('<H', img, b + 24, 63)
    struct.pack_into('<H', img, b + 26, 255)
    struct.pack_into('<I', img, b + 28, PART_LBA)   # hidden
    struct.pack_into('<I', img, b + 32, TOTSEC_PART)
    struct.pack_into('<I', img, b + 36, FATSZ)
    struct.pack_into('<I', img, b + 44, ROOT_CLU)
    struct.pack_into('<H', img, b + 48, 1)      # FSInfo
    struct.pack_into('<H', img, b + 50, 6)      # backup boot
    img[b + 64] = 0x80
    img[b + 66] = 0x29
    img[b + 71:b + 82] = b'SECD       '
    img[b + 82:b + 90] = b'FAT32   '
    img[b + 510] = 0x55
    img[b + 511] = 0xAA

    # ---- FAT（2 面とも） ----
    for f in range(NFATS):
        base = (FAT_BEGIN + f * FATSZ) * 512
        struct.pack_into('<I', img, base + 0, 0x0FFFFFF8)
        struct.pack_into('<I', img, base + 4, 0xFFFFFFFF)
        struct.pack_into('<I', img, base + 8, 0x0FFFFFFF)   # root
        struct.pack_into('<I', img, base + 12, 0x0FFFFFFF)  # file

    # ---- ルートディレクトリ ----
    root = DATA_BEGIN * 512
    img[root:root + 32] = dirent('SECD       ', 0x08, 0, 0)
    img[root + 32:root + 64] = dirent('CONFIG  LSP', 0x20, 0, 20)
    if '--no-file' not in opts:
        img[root + 64:root + 96] = dirent('SECDIMG BIN', 0x20,
                                          FILE_CLU, len(data))
    # 以後は 0x00（終端）

    # ---- ファイル本体 ----
    fpos = (DATA_BEGIN + (FILE_CLU - 2) * SPC) * 512
    img[fpos:fpos + len(data)] = data

    with open(out_path, 'wb') as fh:
        fh.write(img)
    print(f"wrote {out_path}: {len(img)} bytes, "
          f"SECDIMG.BIN {len(data)} bytes at cluster {FILE_CLU}")


if __name__ == '__main__':
    main()
