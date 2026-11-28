import struct

SECTOR = 512
PART_LBA = 2048
PART_SECTORS = 30720          # 15 MB partition
SPC = 4                        # 2 KiB clusters
RESERVED = 32
NFATS = 2

# solve FAT size
fatsz = 1
for _ in range(100):
    data_secs = PART_SECTORS - RESERVED - NFATS * fatsz
    clusters = data_secs // SPC
    need = ((clusters + 2) * 4 + SECTOR - 1) // SECTOR
    if need == fatsz:
        break
    fatsz = need
data_secs = PART_SECTORS - RESERVED - NFATS * fatsz
clusters = data_secs // SPC
print("fatsz", fatsz, "clusters", clusters)

img = bytearray(SECTOR * (PART_LBA + PART_SECTORS))

def put_sec(lba, data):
    img[lba*SECTOR:(lba+1)*SECTOR] = data

# ---- MBR ----
mbr = bytearray(SECTOR)
mbr[0x1BE+0] = 0x00
mbr[0x1BE+4] = 0x0C                       # FAT32 LBA
struct.pack_into("<I", mbr, 0x1BE+8, PART_LBA)
struct.pack_into("<I", mbr, 0x1BE+12, PART_SECTORS)
mbr[510], mbr[511] = 0x55, 0xAA
put_sec(0, mbr)

# ---- BPB ----
bpb = bytearray(SECTOR)
bpb[0:3] = bytes([0xEB, 0x58, 0x90])
bpb[3:11] = b"mkdosfs "
struct.pack_into("<H", bpb, 11, SECTOR)   # bytes/sector
bpb[13] = SPC
struct.pack_into("<H", bpb, 14, RESERVED)
bpb[16] = NFATS
struct.pack_into("<H", bpb, 17, 0)        # root entries (FAT32: 0)
struct.pack_into("<H", bpb, 19, 0)        # totsec16
bpb[21] = 0xF8
struct.pack_into("<H", bpb, 22, 0)        # fatsz16
struct.pack_into("<H", bpb, 24, 63)
struct.pack_into("<H", bpb, 26, 255)
struct.pack_into("<I", bpb, 28, PART_LBA) # hidden
struct.pack_into("<I", bpb, 32, PART_SECTORS)
struct.pack_into("<I", bpb, 36, fatsz)
struct.pack_into("<I", bpb, 44, 2)        # root cluster
bpb[510], bpb[511] = 0x55, 0xAA
put_sec(PART_LBA, bpb)
put_sec(PART_LBA + 6, bpb)                # backup boot sector

fat_begin = PART_LBA + RESERVED
data_begin = fat_begin + NFATS * fatsz

# ---- FAT ----
fat = bytearray(fatsz * SECTOR)
def fat_set(i, v):
    struct.pack_into("<I", fat, i*4, v)
fat_set(0, 0xFFFFFFF8)
fat_set(1, 0xFFFFFFFF)
for c in (2, 3, 4):
    fat_set(c, 0x0FFFFFFF)
# HEAPIMG.BIN chain: clusters 5..10 (6 * 2 KiB = 12288 bytes)
for c in range(5, 10):
    fat_set(c, c + 1)
fat_set(10, 0x0FFFFFFF)
fat_set(11, 0x0FFFFFFF)   # CONFIG.LSP
fat_set(12, 0x0FFFFFFF)   # SYS.LSP
for c in (13, 14, 15, 16, 17, 18):
    fat_set(c, 0x0FFFFFFF)
fat_set(19, 0x0FFFFFFF)   # PRATT.LSP (PROG42 streaming test)
fat_set(20, 21)           # BIG.LSP chain: 20 -> 21 -> 22
fat_set(21, 22)
fat_set(22, 0x0FFFFFFF)
for f in range(NFATS):
    for s in range(fatsz):
        put_sec(fat_begin + f*fatsz + s, fat[s*SECTOR:(s+1)*SECTOR])

def clus_lba(c):
    return data_begin + (c - 2) * SPC

# ---- AUTOEXEC.LSP (cluster 3) ----
autoexec = (b"(define (fib n) (if (< n 2) n (+ (fib (- n 1)) (fib (- n 2)))))\r\n"
            b"(print (fib 10))\r\n"
            b"(define (count n acc) (if (= n 0) acc (count (- n 1) (+ acc 1))))\r\n"
            b"(print (count 2000 0))\r\n"
            b"(+ 40 2)\r\n")
buf = bytearray(SPC * SECTOR)
buf[:len(autoexec)] = autoexec
for s in range(SPC):
    put_sec(clus_lba(3) + s, buf[s*SECTOR:(s+1)*SECTOR])

# ---- DUMMY.TXT (cluster 4) ----
buf = bytearray(SPC * SECTOR)
buf[:5] = b"HELLO"
for s in range(SPC):
    put_sec(clus_lba(4) + s, buf[s*SECTOR:(s+1)*SECTOR])

# ---- CONFIG.LSP (cluster 11) / SYS.LSP (cluster 12) ----
import sys
config = b"(define MENU-TMO 2)\r\n"
if len(sys.argv) > 1 and sys.argv[1] == "bootdefault":
    config += b"(define BOOT-DEFAULT (quote W1.BIN))\r\n"
buf = bytearray(SPC * SECTOR)
buf[:len(config)] = config
for s in range(SPC):
    put_sec(clus_lba(11) + s, buf[s*SECTOR:(s+1)*SECTOR])
import pathlib
syslsp = pathlib.Path("../card/SYS.LSP").read_bytes()
buf = bytearray(SPC * SECTOR)
buf[:len(syslsp)] = syslsp
for s in range(SPC):
    put_sec(clus_lba(12) + s, buf[s*SECTOR:(s+1)*SECTOR])

# ---- SDW1/2/3.LSP (clusters 13/14/15, if present) ----
sdw = {}
for ci, nm in ((13, "SDW1.LSP"), (14, "SDW2.LSP"), (15, "SDW3.LSP"),
               (16, "SDW4.LSP"), (17, "SDW5.LSP"), (18, "SDW6.LSP")):
    fp = pathlib.Path("../card") / nm
    data = fp.read_bytes() if fp.exists() else b""
    sdw[nm] = data
    buf = bytearray(SPC * SECTOR)
    buf[:len(data)] = data
    for s in range(SPC):
        put_sec(clus_lba(ci) + s, buf[s*SECTOR:(s+1)*SECTOR])

# ---- PRATT.LSP (cluster 19) / BIG.LSP (clusters 20-22) ----
# PROG42 streaming-load tests: PRATT.LSP (1,970 B) exceeds the old
# 1,279 B whole-file cap; BIG.LSP (~5 KB, checker + a 2,600-char
# comment + certs + checks) spans three clusters and many window
# refills, including refills inside the comment-skip loop.
pratt = pathlib.Path("../pratt.lsp").read_bytes()
buf = bytearray(SPC * SECTOR)
buf[:len(pratt)] = pratt
for s in range(SPC):
    put_sec(clus_lba(19) + s, buf[s*SECTOR:(s+1)*SECTOR])
biglsp = pratt + b";" + b"x" * 2600 + b"\r\n"
biglsp += b"(define cert97 (quote (97 5 ((2 5 (2)) (3 1 (3 2 ((2 1 (2)))))))))\r\n"
biglsp += b"(define cert257 (quote (257 3 ((2 8 (2))))))\r\n"
biglsp += b"(print (pratt? cert97))\r\n(print (pratt? cert257))\r\n"
biglsp += b"(define BIGVAL 4242)\r\n"
for ci in range(3):
    chunk = biglsp[ci*2048:(ci+1)*2048]
    buf = bytearray(SPC * SECTOR)
    buf[:len(chunk)] = chunk
    for s in range(SPC):
        put_sec(clus_lba(20 + ci) + s, buf[s*SECTOR:(s+1)*SECTOR])

# ---- root directory (cluster 2) ----
def entry(name11, attr, cluster, size, first=None):
    e = bytearray(32)
    e[0:11] = name11
    if first is not None:
        e[0] = first
    e[11] = attr
    struct.pack_into("<H", e, 20, (cluster >> 16) & 0xFFFF)
    struct.pack_into("<H", e, 26, cluster & 0xFFFF)
    struct.pack_into("<I", e, 28, size)
    return e

root = bytearray(SPC * SECTOR)
root[0:32] = entry(b"TANGLISP   ", 0x08, 0, 0)                    # volume label
lfn = bytearray(32)
lfn[0] = 0x41
for i, ch in enumerate("autoexec.lsp"):
    struct.pack_into("<H", lfn, 1 + i*2, ord(ch))
lfn[11] = 0x0F
root[32:64] = lfn                                                 # LFN (skip)
root[64:96] = entry(b"DELETED TXT", 0x20, 5, 123, first=0xE5)     # deleted (skip)
root[96:128] = entry(b"AUTOEXECLSP", 0x20, 3, len(autoexec))
root[128:160] = entry(b"DUMMY   TXT", 0x20, 4, 5)
root[160:192] = entry(b"HEAPIMG BIN", 0x20, 5, 12288)   # zero-filled clusters 5..10
root[192:224] = entry(b"CONFIG  LSP", 0x20, 11, len(config))
root[224:256] = entry(b"SYS     LSP", 0x20, 12, len(syslsp))
root[256:288] = entry(b"SDW1    LSP", 0x20, 13, len(sdw["SDW1.LSP"]))
root[288:320] = entry(b"SDW2    LSP", 0x20, 14, len(sdw["SDW2.LSP"]))
root[320:352] = entry(b"SDW3    LSP", 0x20, 15, len(sdw["SDW3.LSP"]))
root[352:384] = entry(b"SDW4    LSP", 0x20, 16, len(sdw["SDW4.LSP"]))
root[384:416] = entry(b"SDW5    LSP", 0x20, 17, len(sdw["SDW5.LSP"]))
root[416:448] = entry(b"SDW6    LSP", 0x20, 18, len(sdw["SDW6.LSP"]))
root[448:480] = entry(b"PRATT   LSP", 0x20, 19, len(pratt))
root[480:512] = entry(b"BIG     LSP", 0x20, 20, len(biglsp))
# rest zeros = end marker
for s in range(SPC):
    put_sec(clus_lba(2) + s, root[s*SECTOR:(s+1)*SECTOR])

open("/tmp/fat32.img", "wb").write(img)
print("image bytes", len(img), "fat_begin", fat_begin, "data_begin", data_begin)
