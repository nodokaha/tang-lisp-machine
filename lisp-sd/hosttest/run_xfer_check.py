#!/usr/bin/env python3
"""Xfer check: SDW7 chunk receiver (file data as Lisp forms).

Session D: on a fresh image, type SDWALL.LSP + SDW7.LSP as REPL
input, then run two generated transfer scripts -- a 3,000-byte
pseudo-random RAND.BIN (crosses the 2,048-byte host cluster
boundary) and SYS.LSP's content as SYST.LSP.  A second boot then
(dir)s, (load)s SYST.LSP, and checks (sys-marker); RAND.BIN is
verified byte-for-byte from the image.  Run after building
/tmp/lisp_host via make_host_sd.py.
"""

import pathlib
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).parent
CARD = HERE / "../card"
sys.path.insert(0, str(HERE))
from make_xfer import name83  # noqa: E402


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


def xfer_script(data, dotted):
    name = list(name83(dotted))
    lines = ["(recv-begin (quote (%s)) %d)"
             % (" ".join(map(str, name)), len(data))]
    for i in range(0, len(data), 48):
        lines.append("(rc1 (quote (%s)))"
                     % " ".join(map(str, data[i:i + 48])))
    lines.append("(recv-end)")
    return ("\n".join(lines) + "\n").encode()


regen()
payload = bytes((i * 37 + 11) % 256 for i in range(3000))
sysdata = (CARD / "SYS.LSP").read_bytes()
parts = [b"\n\n\n"]
parts.append((CARD / "SDWALL2.LSP").read_bytes())
parts.append(xfer_script(payload, "RAND.BIN"))
parts.append(xfer_script(sysdata, "SYST.LSP"))
parts.append(b"(print (quote xfer-done))\n")
out = run(b"".join(parts))
sys.stdout.write(out[-1500:])

failed = []


def check(name, ok):
    print(("PASS " if ok else "FAIL ") + "D: " + name)
    if not ok:
        failed.append(name)


check("xfer-done", "xfer-done" in out)
errlines = [l for l in out.splitlines() if "ERR" in l]
check("no ERR beyond blank/comment lines",
      all("unexpected end of input" in l for l in errlines))
check("no heap full", "heap full" not in out)
check("no unbalanced parens", "unbalanced" not in out)
check("no root stack full", "root stack full" not in out)

out = run(b"\n\n\n(dir)\n(load SYST.LSP)\n(print (sys-marker))\n")
sys.stdout.write(out[-800:])
dirline = next((l for l in out.splitlines()
                if l.startswith("(AUTOEXEC")), "")
check("dir lists RAND.BIN", "RAND.BIN" in dirline)
check("dir lists SYST.LSP", "SYST.LSP" in dirline)
check("sys-marker 777", "\n777\n" in out)

img = pathlib.Path("/tmp/fat32.img").read_bytes()
PART = 2048
bpb = img[PART * 512:(PART + 1) * 512]
spc = bpb[13]
rsvd = struct.unpack_from("<H", bpb, 14)[0]
nfats = bpb[16]
fatsz = struct.unpack_from("<I", bpb, 36)[0]
fat_begin = PART + rsvd
data_begin = fat_begin + nfats * fatsz


def fat_next(c):
    off = fat_begin * 512 + c * 4
    return struct.unpack_from("<I", img, off)[0] & 0x0FFFFFFF


def read_file(name11):
    root = data_begin * 512
    for i in range(0, 512 * spc, 32):
        e = img[root + i:root + i + 32]
        if e[0] == 0x00:
            break
        if e[:11] == name11:
            clu = (struct.unpack_from("<H", e, 20)[0] << 16) | \
                struct.unpack_from("<H", e, 26)[0]
            size = struct.unpack_from("<I", e, 28)[0]
            data = b""
            while 2 <= clu < 0x0FFFFFF8:
                start = (data_begin + (clu - 2) * spc) * 512
                data += img[start:start + spc * 512]
                clu = fat_next(clu)
            return data[:size]
    return None


check("RAND.BIN byte-exact", read_file(name83("RAND.BIN")) == payload)
check("SYST.LSP byte-exact", read_file(name83("SYST.LSP")) == sysdata)

print("FAILED:", failed if failed else "none")
sys.exit(1 if failed else 0)
