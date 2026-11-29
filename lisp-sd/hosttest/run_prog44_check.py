#!/usr/bin/env python3
"""PROG44 acceptance checks (see lisp-sd/README.md, PROG44 section).

  (a) a code-only change keeps the layout fingerprint, and a world
      saved by build A restores under build B;
  (b) an NCELLS change changes the fingerprint, and build C
      rejects build A's world with "layout mismatch" while the
      REPL stays alive;
  (c) a one-byte corruption of the world file is rejected without
      a hang (checksum path);
  (c2) a checksum-preserving wild-pointer corruption (the W1.BIN
      accident shape) is rejected by heap validation, again with
      the REPL alive on a fresh environment.

Builds (all host, heap sections pinned like build_host.sh):
  A = /tmp/lisp_host (build via build_host.sh first)
  B = A + a one-character banner change (code-only)
  C = A with NCELLS 2560 -> 2048 (own two-pass fingerprint)
"""
import pathlib
import re
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).parent
IMG = "/tmp/fat32.img"
PIN = ("-Wl,--section-start=.heap.markbits=0x600000,"
       "--section-start=.heap.usedbits=0x602000,"
       "--section-start=.heap.bytes=0x604000,"
       "--section-start=.heap.symtab=0x608000,"
       "--section-start=.heap.roots=0x610000,"
       "--section-start=.heap.cells=0x620000")
GCC = ["gcc", "-O2", "-fno-builtin", "-no-pie"]

failed = []


def report(tag, checks):
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + tag + ": " + name)
        if not ok:
            failed.append(tag + ": " + name)


def regen():
    subprocess.run([sys.executable, str(HERE / "make_fat32_v2.py")],
                   check=True, cwd=HERE, capture_output=True)


def run(binary, stream, tag):
    pathlib.Path("/tmp/p44_in.bin").write_bytes(stream)
    try:
        with open("/tmp/p44_in.bin", "rb") as fin, \
                open("/tmp/p44_out.txt", "wb") as fout:
            subprocess.run([binary], stdin=fin, stdout=fout, timeout=120)
    except subprocess.TimeoutExpired:
        report(tag, [("session terminated (no hang)", False)])
        return ""
    return pathlib.Path("/tmp/p44_out.txt").read_text(errors="replace")


def gen_id(elf, header, src):
    subprocess.run([sys.executable, str(HERE / "../gen_layout_id.py"),
                    elf, "nm", src, "generate", header],
                   check=True, capture_output=True)


def verify_id(elf, header, src):
    r = subprocess.run([sys.executable, str(HERE / "../gen_layout_id.py"),
                        elf, "nm", src, "verify", header],
                       capture_output=True, text=True)
    return r.returncode == 0


# ---------- build B: code-only change, build A's fingerprint ------
src = pathlib.Path("/tmp/lisp_sd_host.c").read_text()
assert "a tiny Lisp" in src
src_b = src.replace("a tiny Lisp", "a tiny Lisp!")
pathlib.Path("/tmp/lisp_sd_host_b.c").write_text(src_b)
subprocess.run(GCC + [PIN, "-o", "/tmp/lisp_host_b", "/tmp/lisp_sd_host_b.c"],
               check=True, capture_output=True)
report("a", [("build B keeps build A's fingerprint",
              verify_id("/tmp/lisp_host_b", "/tmp/layout_id.h",
                        str(HERE / "../lisp_sd.c")))])

# ---------- build C: NCELLS 2048, its own fingerprint --------------
cdir = pathlib.Path("/tmp/p44c")
cdir.mkdir(exist_ok=True)
src_c = src.replace("#define NCELLS 2560", "#define NCELLS 2048")
assert src_c != src
(cdir / "lisp_sd_host_c.c").write_text(src_c)
(cdir / "layout_id.h").write_text("#define LAYOUT_ID 0u\n")
subprocess.run(GCC + [PIN, "-o", str(cdir / "pass1"),
                      str(cdir / "lisp_sd_host_c.c")],
               check=True, capture_output=True)
gen_id(str(cdir / "pass1"), str(cdir / "layout_id.h"),
       str(HERE / "../lisp_sd.c"))
subprocess.run(GCC + [PIN, "-o", str(cdir / "lisp_host_c"),
                      str(cdir / "lisp_sd_host_c.c")],
               check=True, capture_output=True)
id_a = re.search(r"0x([0-9a-f]+)u",
                 pathlib.Path("/tmp/layout_id.h").read_text()).group(1)
id_c = re.search(r"0x([0-9a-f]+)u",
                 (cdir / "layout_id.h").read_text()).group(1)
report("b", [("NCELLS change changes the fingerprint", id_a != id_c)])

# ---------- (a) cross-restore A -> B -------------------------------
regen()
out = run("/tmp/lisp_host",
          b"\n\n\n(define probe 4242)\n(save T44.BIN)\n", "a-save")
report("a", [("world saved by build A", "heap image written" in out)])
out = run("/tmp/lisp_host_b",
          b"\n\n\n(restore T44.BIN)\n(print probe)\n"
          b"(print (sys-marker))\n(+ 1 2)\n", "a-restore")
report("a", [("build B restores build A's world",
              "world restored" in out),
             ("probe survives cross-restore", "\n4242\n" in out),
             ("SYS survives cross-restore", "\n777\n" in out),
             ("REPL alive after cross-restore", "\n3\n" in out)])

# ---------- (b) build C rejects the world --------------------------
out = run(str(cdir / "lisp_host_c"),
          b"\n\n\n(restore T44.BIN)\n(+ 1 2)\n", "b")
report("b", [("layout mismatch reported", "layout mismatch" in out),
             ("world not restored", "world restored" not in out),
             ("REPL alive after rejection", "\n3\n" in out)])

# ---------- helpers to locate / patch T44.BIN in the image ---------
PART_LBA, SPC, DATA_BEGIN = 2048, 4, 2200


def file_offset(name83):
    img = pathlib.Path(IMG).read_bytes()
    root = (DATA_BEGIN) * 512  # root dir = cluster 2
    for i in range(512):
        e = img[root + i * 32: root + i * 32 + 32]
        if e[0] == 0:
            break
        if e[:11] == name83:
            cluster = struct.unpack_from("<H", e, 26)[0]
            return (DATA_BEGIN + (cluster - 2) * SPC) * 512
    raise SystemExit("file not found in image: " + repr(name83))


def patch_image(offset, edits):
    img = bytearray(pathlib.Path(IMG).read_bytes())
    for rel, val in edits:
        img[offset + rel] = val
    pathlib.Path(IMG).write_bytes(bytes(img))


off = file_offset(b"T44     BIN")

# ---------- (c) one-byte payload corruption ------------------------
img = pathlib.Path(IMG).read_bytes()
orig = img[off + 600]
patch_image(off, [(600, orig ^ 0xFF)])
out = run("/tmp/lisp_host",
          b"\n\n\n(restore T44.BIN)\n(+ 1 2)\n", "c")
report("c", [("corrupted world rejected",
              "not a valid heap image" in out or "ignoring image" in out),
             ("world not restored", "world restored" not in out),
             ("REPL alive after rejection", "\n3\n" in out)])
patch_image(off, [(600, orig)])  # restore the byte

# ---------- (c2) wild pointer, checksum preserved ------------------
# Payload starts at file offset +512; cells[] comes first. Find a
# used-looking cells pointer (host cells pinned at 0x620000):
# byte2 == 0x62 and byte0 >= 0x20. Raise byte2 to 0x7F (+29) and
# lower byte0 by 29 so the byte-sum checksum is unchanged.
img = pathlib.Path(IMG).read_bytes()
hit = None
for o in range(512, 512 + 20480 - 4, 4):
    w = img[off + o: off + o + 4]
    if w[2] == 0x62 and w[1] == 0x00 and w[0] >= 0x20 and w[3] == 0x00:
        hit = o
        break
assert hit is not None, "no cells pointer found to corrupt"
b0 = img[off + hit]
patch_image(off, [(hit, b0 - 29), (hit + 2, 0x7F)])
out = run("/tmp/lisp_host",
          b"\n\n\n(restore T44.BIN)\n(+ 1 2)\n", "c2")
report("c2", [("wild-pointer world rejected by validation",
               "invalid world" in out),
              ("world not restored", "world restored" not in out),
              ("REPL alive on a fresh env", "\n3\n" in out)])

print("FAILED:", failed if failed else "none")
sys.exit(1 if failed else 0)
