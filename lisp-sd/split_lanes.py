#!/usr/bin/env python3
"""Split fw.bin into the four byte lanes soc.v loads (fw0..3.hex),
zero-padded to the full 64K RAM. Lane k holds bytes k, k+4, ..."""
data = open("fw.bin", "rb").read()
data = data + bytes(65536 - len(data))
for lane in range(4):
    with open(f"fw{lane}.hex", "w") as f:
        for b in data[lane::4]:
            f.write(f"{b:02x}\n")
print(f"lanes written from fw.bin ({len(data)} bytes padded)")
