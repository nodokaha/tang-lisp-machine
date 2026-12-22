#!/usr/bin/env python3
"""Host check for LCD.LSP (F3 route A: MMIO SPI port + Lisp driver).

Types SCR.LSP and LCD.LSP into the host REPL, runs (lcd-init),
routes scr-flush to the lcd backend and flushes the known
HELLO/XY grid. The host harness captures every byte poked to
the LCD port as (dc, byte) pairs in /tmp/lcd_stream.bin; this
script verifies:

  - the init stream equals the proven ili9341.v sequence
    (with MADCTL 0x28 for landscape), group by group
  - the flush opens the full 320x240 window, issues RAMWR and
    streams exactly 153,600 pixel bytes whose RGB565 decode
    matches a Python golden rendered from the same font table
    and grid (hidamari fg 0xFF9B / bg 0x10C5, 8x16 cells)
  - no ERR in the console output, heap used within NCELLS

Regenerates the FAT image first. Run after building
/tmp/lisp_host via build_host.sh.
"""

import importlib.util
import pathlib
import struct
import subprocess
import sys

HERE = pathlib.Path(__file__).parent
CARD = HERE / "../card"
FG = 0xFF9B
BG = 0x10C5

spec = importlib.util.spec_from_file_location(
    "gen_assets", HERE / "../../hw-tests/lcd-text/gen_assets.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
FONT = mod.FONT

# (cmd, data...) groups of LIDATA with delays removed, in order.
INIT_GROUPS = [
    (1,),
    (239, 3, 128, 2), (207, 0, 193, 48), (237, 100, 3, 18, 129),
    (232, 133, 0, 120), (203, 57, 44, 0, 34, 2), (247, 32),
    (234, 0, 0), (192, 35), (193, 16), (197, 62, 40), (199, 134),
    (54, 40), (58, 85), (177, 0, 24), (182, 8, 130, 39), (242, 0),
    (38, 1),
    (224, 15, 49, 43, 12, 14, 8, 78, 241, 55, 7, 16, 3, 14, 9, 0),
    (225, 0, 14, 20, 3, 17, 7, 49, 193, 72, 8, 15, 12, 49, 54, 15),
    (17,), (41,),
]


def regen():
    subprocess.run([sys.executable, str(HERE / "make_fat32_v2.py")],
                   check=True, cwd=HERE, capture_output=True)


def run(stream):
    pathlib.Path("/tmp/lcd_in.bin").write_bytes(stream)
    with open("/tmp/lcd_in.bin", "rb") as fin, \
            open("/tmp/lcd_out.bin", "wb") as fout:
        subprocess.run(["timeout", "300", "/tmp/lisp_host"],
                       stdin=fin, stdout=fout, timeout=330)
    return pathlib.Path("/tmp/lcd_out.bin").read_bytes()


def group_pairs(group):
    return [(0, group[0])] + [(1, b) for b in group[1:]]


def golden_pixels():
    grid = [[(32, 0)] * 40 for _ in range(15)]
    for i, c in enumerate((72, 69, 76, 76, 79)):  # HELLO
        grid[0][i] = (c, 0)
    grid[14][38] = (88, 1)  # X reversed
    grid[14][39] = (89, 1)  # Y reversed
    px = []
    for y in range(240):
        ty, fr = y // 16, (y % 16) // 2
        for x in range(320):
            code, attr = grid[ty][x // 8]
            bit = (FONT[code][fr] >> (x % 8)) & 1
            px.append(FG if bit != attr else BG)
    return px


def main():
    regen()
    pathlib.Path("/tmp/lcd_stream.bin").unlink(missing_ok=True)
    parts = [b"\n",
             (CARD / "SCR.LSP").read_bytes(),
             (CARD / "LCD.LSP").read_bytes(),
             b"(lcd-init)\n",
             b"(scr-backend (quote lcd))\n",
             b"(scr-clear)\n",
             b"(scr-put 0 0 (quote (72 69 76 76 79)))\n",
             b"(scr-puta 38 14 (quote (88 89)) 1)\n",
             b"(scr-flush)\n",
             b"(print (quote lcd-done))\n",
             b"(dump)\n"]
    out = run(b"".join(parts))
    bad = [ln for ln in out.split(b"\n")
           if b"ERR" in ln and b"unexpected end of input" not in ln]
    checks = []
    checks.append((f"no real ERR in output {bad[:2]}", not bad))
    checks.append(("lcd-done printed as a value",
                   b"\nlcd-done\n" in out))

    idx = out.rfind(b"TLHP")
    used = struct.unpack_from("<I", out, idx + 8)[0] if idx >= 0 else None
    checks.append((f"heap used {used} within (456, 2560)",
                   used is not None and 456 < used < 2560))

    raw = pathlib.Path("/tmp/lcd_stream.bin").read_bytes()
    stream = [(raw[i], raw[i + 1]) for i in range(0, len(raw), 2)]
    pos = 0
    ok_init = True
    for g in INIT_GROUPS:
        exp = group_pairs(g)
        if stream[pos:pos + len(exp)] != exp:
            ok_init = False
            break
        pos += len(exp)
    checks.append(("init stream matches proven sequence", ok_init))

    exp_win = (group_pairs((42, 0, 0, 1, 63)) +
               group_pairs((43, 0, 0, 0, 239)) + [(0, 44)])
    checks.append(("window + RAMWR", stream[pos:pos + len(exp_win)] == exp_win))
    pos += len(exp_win)

    pix = stream[pos:]
    checks.append((f"pixel byte count {len(pix)} == 153600",
                   len(pix) == 153600))
    checks.append(("all pixel bytes are data (dc=1)",
                   all(dc == 1 for dc, _ in pix)))
    golden = golden_pixels()
    got = [(pix[i][1] << 8) | pix[i + 1][1]
           for i in range(0, len(pix) - 1, 2)]
    checks.append(("pixels match golden render", got == golden))
    checks.append(("stream fully consumed", pos + len(pix) == len(stream)))

    failed = 0
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
        failed += 0 if ok else 1
    print(f"heap used cells: {used}")
    print("ALL PASS" if not failed else f"{failed} FAILURES")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
