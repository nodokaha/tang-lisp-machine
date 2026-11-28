#!/usr/bin/env python3
"""Host regression driver for lisp_sd.c (PROG42 streaming reader).

Two sessions, because the heap (2,560 cells) cannot hold SYS +
PRATT + BIG + SDW1-6 at once -- that crowding predates PROG42:
  A: boot, SYS, streaming loads (PRATT.LSP 1,970 B over the old
     1,279 B cap; BIG.LSP ~5 KB across 3 clusters), deep recursion.
  B: SDW driver loads, (recv-file) create of LIB2.LSP verified
     byte-for-byte from the image, save/restore/delete-file.
Regenerates the FAT image before each session.
Run after building /tmp/lisp_host via make_host_sd.py.
"""

import pathlib
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).parent
CARD = HERE / "../card"


def regen():
    subprocess.run([sys.executable, str(HERE / "make_fat32_v2.py")],
                   check=True, cwd=HERE, capture_output=True)


def run(stream):
    # Feed and capture through files, not pipes: with pipes the
    # host UART emulation can spin (observed 2026-11-27), while
    # file redirection matches the standalone runs.
    pathlib.Path("/tmp/reg_in.bin").write_bytes(stream)
    with open("/tmp/reg_in.bin", "rb") as fin, \
            open("/tmp/reg_out.txt", "wb") as fout:
        subprocess.run(["timeout", "300", "/tmp/lisp_host"],
                       stdin=fin, stdout=fout, timeout=330)
    return pathlib.Path("/tmp/reg_out.txt").read_text(errors="replace")


def report(tag, out, checks):
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + tag + ": " + name)
    return [tag + ": " + n for n, ok in checks if not ok]


failed = []

# ---------------- session A ----------------
regen()
parts = [b"\n\n\n",
         b"(print (sys-marker))\n",
         b"(load PRATT.LSP)\n",
         b"(print (pratt? (quote (2))))\n",
         b"(load BIG.LSP)\n",
         b"(print BIGVAL)\n",
         b"(define (deep n) (if (= n 0) 0 (+ 1 (deep (- n 1)))))\n",
         b"(print (deep 50))\n",
         b"(print (deep 100))\n",
         b"(print (+ 1 2))\n",
         b"(print (quote done))\n"]
out = run(b"".join(parts))
sys.stdout.write(out[-1500:])
failed += report("A", out, [
    ("boot fib", "AUTOEXEC> 55" in out),
    ("boot count", "AUTOEXEC> 2000" in out),
    ("boot (+ 40 2)", "AUTOEXEC> 42" in out),
    ("sys-marker 777", "\n777\n" in out),
    ("pratt (2) is t", "\nt\n" in out),
    ("BIG.LSP inner prints",
     len([l for l in out.splitlines() if l == "t"]) >= 4),
    ("BIGVAL 4242", "4242" in out),
    ("deep 50", "\n50\n" in out),
    ("deep 100 errors", "ERR" in out),
    ("REPL alive after deep", "\n3\n" in out),
    ("done", "done" in out),
])

# ---------------- session B ----------------
regen()
syslsp = (CARD / "SYS.LSP").read_bytes()
parts = [b"\n\n\n"]
for i in range(1, 7):
    parts.append(f"(load SDW{i}.LSP)\n".encode())
name11 = [76, 73, 66, 50, 32, 32, 32, 32, 76, 83, 80]  # LIB2    LSP
parts.append(f"(recv-file (quote ({' '.join(map(str, name11))})) "
             f"{len(syslsp)})\n".encode())
parts.append(syslsp)
parts.append(b"(dir)\n")
parts.append(b"(save T1.BIN)\n")
parts.append(b"(restore T1.BIN)\n")
parts.append(b"(delete-file (quote T1.BIN))\n")
parts.append(b"(print (quote done))\n")
out = run(b"".join(parts))
sys.stdout.write(out[-1500:])
failed += report("B", out, [
    ("STORE-READY", "STORE-READY" in out),
    ("dir lists LIB2", "LIB2" in out),
    ("save ok", "save: heap image written" in out),
    ("restore ok", "restore: world restored" in out),
    ("done", "done" in out),
])

# LIB2.LSP content must be byte-for-byte the SYS.LSP payload.
img = pathlib.Path("/tmp/fat32.img").read_bytes()
PART = 2048
bpb = img[PART * 512:(PART + 1) * 512]
spc = bpb[13]
rsvd = struct.unpack_from("<H", bpb, 14)[0]
nfats = bpb[16]
fatsz = struct.unpack_from("<I", bpb, 36)[0]
fat_begin = PART + rsvd
data_begin = fat_begin + nfats * fatsz


def fat_entry(c):
    off = fat_begin * 512 + c * 4
    return struct.unpack_from("<I", img, off)[0] & 0x0FFFFFFF


def read_chain(first, size):
    data = bytearray()
    c = first
    while 2 <= c < 0x0FFFFFF8:
        lba = data_begin + (c - 2) * spc
        data += img[lba * 512:(lba + spc) * 512]
        c = fat_entry(c)
    return bytes(data[:size])


root = read_chain(2, spc * 512)
found = None
for i in range(0, len(root), 32):
    e = root[i:i + 32]
    if e[0] == 0:
        break
    if e[0] != 0xE5 and e[11] == 0x20 and e[0:4] == b"LIB2":
        clu = (struct.unpack_from("<H", e, 20)[0] << 16) | \
            struct.unpack_from("<H", e, 26)[0]
        size = struct.unpack_from("<I", e, 28)[0]
        found = read_chain(clu, size)
ok = found == syslsp
print(("PASS " if ok else "FAIL ") + "B: LIB2.LSP content byte-exact")
if not ok:
    failed.append("B: LIB2.LSP content byte-exact")

if failed:
    print("FAILED:", ", ".join(failed))
    raise SystemExit(1)
print("ALL PASS")
