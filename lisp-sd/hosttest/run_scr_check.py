#!/usr/bin/env python3
"""Host check for SCR.LSP / SCRDEMO.LSP (F2 screen API).

Types both files into the host REPL (the SDWALL pattern),
then verifies:
  - demo1/demo2 flush the expected 40x15 text grid via the
    mock backend (the two screens differ only in attrs,
    which mock does not render, so the same text block must
    appear exactly twice)
  - scr-flush with the app backend emits frames that match
    SCREEN-PROTOCOL.md byte-for-byte, for the demo screen
    (selection attr on the FILES row) and for a small known
    grid (HELLO at 0,0; XY reversed at 38,14)
  - (bytes-length scr-gb) is 600
  - heap used cells from a final (dump) TLHP header
Regenerates the FAT image first.  Run after building
/tmp/lisp_host via make_host_sd.py.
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
    pathlib.Path("/tmp/scr_in.bin").write_bytes(stream)
    with open("/tmp/scr_in.bin", "rb") as fin, \
            open("/tmp/scr_out.bin", "wb") as fout:
        subprocess.run(["timeout", "120", "/tmp/lisp_host"],
                       stdin=fin, stdout=fout, timeout=150)
    return pathlib.Path("/tmp/scr_out.bin").read_bytes()


def blank_grid():
    return [[(32, 0)] * 40 for _ in range(15)]


def put(grid, x, y, codes, attr=0):
    for i, c in enumerate(codes):
        grid[y][x + i] = (c, attr)


def mock_text(grid):
    return "\n".join("".join(chr(c) for c, _ in row) for row in grid)


def frame(grid):
    out = ["#SCR# 40 15\n"]
    for row in grid:
        out.append("".join(f"{c:02x}" for c, _ in row) + "\n")
        out.append("".join(f"{a:02x}" for _, a in row) + "\n")
    out.append("#END#\n")
    return "".join(out)


TITLE = [84, 65, 78, 71, 76, 73, 83, 80, 32, 76, 65, 85, 78, 67, 72, 69, 82]
W = [87, 79, 82, 76, 68, 83]
F = [70, 73, 76, 69, 83]
I = [73, 50, 67, 32, 83, 67, 65, 78]
S = [83, 69, 84, 84, 73, 78, 71, 83]
R = [82, 69, 65, 68, 89]

demo = blank_grid()
put(demo, 2, 1, TITLE)
put(demo, 4, 3, W)
put(demo, 4, 4, F)
put(demo, 4, 5, I)
put(demo, 4, 6, S)
put(demo, 0, 14, R)
demo_mock = mock_text(demo)
# screen 2 state: selection moved from WORLDS to FILES
demo2 = [row[:] for row in demo]
put(demo2, 4, 4, F, attr=1)
demo_frame = frame(demo2)

small = blank_grid()
put(small, 0, 0, [72, 69, 76, 76, 79])
put(small, 38, 14, [88, 89], attr=1)
small_frame = frame(small)

regen()
parts = [b"\n\n\n",
         (CARD / "SCR.LSP").read_bytes(),
         (CARD / "SCRDEMO.LSP").read_bytes(),
         # Host-only artifact: the first peek on the UART status
         # address stashes (and thereby eats) one input byte --
         # the same stash noted in earlier sessions.  Spend it
         # on a sacrificial (pc 32) plus a blank line, before
         # the forms that matter.  Hardware reads a real
         # register and has no such artifact.
         b"(pc 32)\n",
         b"\n",
         b"(demo1)\n",
         b"(demo2)\n",
         b"(scr-backend (quote app))\n",
         b"(scr-flush)\n",
         b"(scr-clear)\n",
         b"(scr-put 0 0 (quote (72 69 76 76 79)))\n",
         b"(scr-puta 38 14 (quote (88 89)) 1)\n",
         b"(scr-flush)\n",
         b"(print (bytes-length scr-gb))\n",
         b"(dump)\n"]
out = b"".join(parts)
raw = run(out)
text = raw.decode("latin-1")

checks = []
checks.append(("mock demo grid text appears (demo1+demo2)",
               text.count(demo_mock) == 2))
checks.append(("app frame of demo screen byte-exact",
               demo_frame in text))
checks.append(("app frame of HELLO/XY grid byte-exact",
               small_frame in text))
checks.append(("(bytes-length scr-gb) = 600", "\n600\n" in text))
for bad in ("unbound variable", "heap full", "too deep",
            "arena full", "root stack full"):
    checks.append((f"no '{bad}'", bad not in text))

idx = raw.rfind(b"TLHP")
used = None
if idx >= 0:
    used = struct.unpack_from("<I", raw, idx + 8)[0]
checks.append(("dump TLHP found", used is not None))
if used is not None:
    checks.append((f"heap used {used} in (456, 2560)",
                   456 < used < 2560))

failed = []
for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + "scr: " + name)
    if not ok:
        failed.append(name)
print(f"heap used cells: {used}")
if failed:
    print("FAILED:", failed)
    sys.exit(1)
print("ALL OK")
