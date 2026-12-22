#!/usr/bin/env python3
"""Relocate a pre-PROG44 TangLisp world to the PROG44 layout.

World files store raw pointers into the heap regions, so a world
saved by a firmware whose regions sat elsewhere cannot be restored
as-is (that was the W1.BIN accident; W1F.BIN was this conversion
done by hand). This tool generalizes that one-off: it rewrites
every pointer stored in the cells payload and the header's genv
from the old region bases to the PROG44 pinned bases, restamps
IMG_VERSION 13 and the target LAYOUT_ID (read from layout_id.h),
and recomputes the payload checksum.

Only same-shape migrations are supported: NCELLS/NSYMS and the
payload composition must be unchanged (true for PROG42/PROG43 ->
PROG44). Byte-array pointers are relocated into the pinned arena,
but their contents never were part of the image -- the standing
repair after restore still applies ((set! buf (make-bytes 512))
for the SD driver world).

Usage:
  relocate.py <in.bin> <out.bin> --from prog42|prog43
"""
import argparse
import re
import struct
import sys

# Region bases of the saving firmwares (from their nm tables,
# recorded in README.md) and of the PROG44 pinned layout (link.ld).
LAYOUTS = {
    "prog42": {"cells": 0x8AF0, "symtab": 0x6EF0, "bytes": 0x5B78},
    "prog43": {"cells": 0x8BD0, "symtab": 0x6FD0, "bytes": 0x5C58},
    "prog44": {"cells": 0xA000, "symtab": 0x8400, "bytes": 0x7C00},
}
NCELLS, NSYMS = 2560, 192
CELLS_BYTES = NCELLS * 8
SYMTAB_BYTES = NSYMS * 16
PAYLOAD = CELLS_BYTES + SYMTAB_BYTES + (NCELLS + 31) // 32 * 4


def relocate_val(w, old, new):
    if w == 0 or (w & 1):
        return w  # nil / fixnum
    tag = w & 7
    if tag == 0:
        base = w
        if not (old["cells"] <= base < old["cells"] + CELLS_BYTES):
            raise ValueError(f"cons pointer out of range: {w:#x}")
        return base - old["cells"] + new["cells"]
    if tag == 2:
        base = w & ~7
        if not (old["symtab"] <= base < old["symtab"] + SYMTAB_BYTES):
            raise ValueError(f"symbol pointer out of range: {w:#x}")
        return (base - old["symtab"] + new["symtab"]) | 2
    if tag == 4:
        base = w & ~7
        if not (old["bytes"] <= base < old["bytes"] + 528):
            raise ValueError(f"bytes pointer out of range: {w:#x}")
        return (base - old["bytes"] + new["bytes"]) | 4
    return w  # prim: index-based, layout-independent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--from", dest="old", required=True,
                    choices=["prog42", "prog43"])
    args = ap.parse_args()

    data = bytearray(open(args.src, "rb").read())
    if len(data) < 512 + PAYLOAD:
        sys.exit("relocate: file too small for a world image")
    if data[0:4] != b"TLHP":
        sys.exit("relocate: not a TLHP world")
    version, _used, _nsyms, genv, _ck, payload = \
        struct.unpack_from("<6I", data, 4)
    if payload != PAYLOAD:
        sys.exit(f"relocate: payload size {payload} != {PAYLOAD}; "
                 "only same-shape worlds can be relocated")

    old, new = LAYOUTS[args.old], LAYOUTS["prog44"]
    body = data[512:512 + PAYLOAD]
    words = struct.unpack(f"<{CELLS_BYTES // 4}I",
                          body[:CELLS_BYTES])
    out = [relocate_val(w, old, new) for w in words]
    data[512:512 + CELLS_BYTES] = struct.pack(f"<{len(out)}I", *out)
    struct.pack_into("<I", data, 16,
                     relocate_val(genv, old, new))

    lid_text = open("layout_id.h").read()
    lid = int(re.search(r"#define\s+LAYOUT_ID\s+0x([0-9a-f]+)u",
                        lid_text).group(1), 16)
    struct.pack_into("<I", data, 4, 13)      # IMG_VERSION
    struct.pack_into("<I", data, 28, lid)    # LAYOUT_ID
    cksum = sum(data[512:512 + PAYLOAD]) & 0xFFFFFFFF
    struct.pack_into("<I", data, 20, cksum)

    open(args.dst, "wb").write(bytes(data))
    print(f"relocated {args.src} ({args.old}, v{version}) -> "
          f"{args.dst} (prog44 layout, LAYOUT_ID {lid:#010x}, "
          f"checksum {cksum:#010x})")


if __name__ == "__main__":
    main()
