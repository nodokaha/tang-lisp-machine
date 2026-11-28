#!/usr/bin/env python3
"""Generate a Send-text transfer script for a card file.

The script writes the file onto the SD card through the SDW7
chunk receiver: the payload travels as Lisp forms over the
paced console path, so no byte can be lost the way raw UART
streaming loses them. Usage:

    make_xfer.py <source file> <NAME.EXT> <output script>

The target name is given in dotted form and converted to the
padded 11-byte FAT form the driver expects.
"""
import sys

CHUNK = 48  # bytes per (rc1 ...) form; keeps each line < 255


def name83(dotted):
    parts = dotted.upper().split(".")
    base = parts[0]
    ext = parts[1] if len(parts) > 1 else ""
    return (base.ljust(8) + ext.ljust(3)).encode("ascii")


def main():
    src, dotted, out = sys.argv[1], sys.argv[2], sys.argv[3]
    data = open(src, "rb").read()
    name = list(name83(dotted))
    lines = []
    lines.append("(recv-begin (quote (%s)) %d)"
                 % (" ".join(str(b) for b in name), len(data)))
    for i in range(0, len(data), CHUNK):
        chunk = data[i:i + CHUNK]
        lines.append("(rc1 (quote (%s)))"
                     % " ".join(str(b) for b in chunk))
    lines.append("(recv-end)")
    with open(out, "w") as f:
        f.write("\n".join(lines) + "\n")
    print("%s: %d bytes -> %d lines" % (out, len(data), len(lines)))


if __name__ == "__main__":
    main()
