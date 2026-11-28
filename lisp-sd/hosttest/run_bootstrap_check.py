#!/usr/bin/env python3
"""Bootstrap check: SDWALL.LSP typed into the REPL (no (load)) must
give a working SD writer driver.

Session C for the PROG42 regression family: on a fresh image, feed
card/SDWALL.LSP as raw REPL input (the path the companion app's
"Send text" uses on a card that has no driver yet), then recv-file
a small library, (load) it back, and verify the stored bytes from
the image.  Run after building /tmp/lisp_host via make_host_sd.py.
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
    pathlib.Path("/tmp/reg_in.bin").write_bytes(stream)
    with open("/tmp/reg_in.bin", "rb") as fin, \
            open("/tmp/reg_out.txt", "wb") as fout:
        subprocess.run(["timeout", "300", "/tmp/lisp_host"],
                       stdin=fin, stdout=fout, timeout=330)
    return pathlib.Path("/tmp/reg_out.txt").read_text(errors="replace")


regen()
payload = b"(define (boot-marker) 4242)\n"
parts = [b"\n\n\n"]
parts.append((CARD / "SDWALL.LSP").read_bytes())
name11 = [76, 73, 66, 50, 32, 32, 32, 32, 76, 83, 80]  # LIB2    LSP
parts.append(f"(recv-file (quote ({' '.join(map(str, name11))})) "
             f"{len(payload)})\n".encode())
parts.append(payload)
parts.append(b"(print (quote done))\n")
out = run(b"".join(parts))
sys.stdout.write(out[-2000:])

failed = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + "C: " + name)
    if not ok:
        failed.append(name)


check("STORE-READY", "STORE-READY" in out)
check("done", "done" in out)
check("no heap full", "heap full" not in out)
check("no unbalanced parens", "unbalanced" not in out)
check("no root stack full", "root stack full" not in out)

# Second boot on the same image: the C side must see the stored
# file.  (In-session it cannot on the host: the Lisp SPI emulator
# and the C image-backed SDLOW only share writes at process exit.
# On hardware there is one card, so this split does not exist.)
out = run(b"\n\n\n(dir)\n(load LIB2.LSP)\n(print (boot-marker))\n")
sys.stdout.write(out[-800:])
dirline = next((l for l in out.splitlines() if l.startswith("(AUTOEXEC")), "")
check("dir lists LIB2.LSP", "LIB2.LSP" in dirline)
check("boot-marker 4242", "\n4242\n" in out)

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
check("LIB2.LSP content byte-exact", found == payload)

if failed:
    print("FAILED:", ", ".join(failed))
    raise SystemExit(1)
print("ALL PASS")
