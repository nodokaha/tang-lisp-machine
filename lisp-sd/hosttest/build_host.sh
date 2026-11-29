#!/bin/sh
# Host build with the PROG44 two-pass layout fingerprint.
# The heap sections are pinned with --section-start (the host
# analogue of link.ld's fixed addresses) so a code-only change
# cannot move them, exactly as on the firmware.
set -e
cd "$(dirname "$0")"
PIN="-Wl,--section-start=.heap.markbits=0x600000,--section-start=.heap.usedbits=0x602000,--section-start=.heap.bytes=0x604000,--section-start=.heap.symtab=0x608000,--section-start=.heap.roots=0x610000,--section-start=.heap.cells=0x620000"
python3 make_host_sd.py
echo '#define LAYOUT_ID 0u' > /tmp/layout_id.h
gcc -O2 -fno-builtin -no-pie $PIN -o /tmp/lisp_host_pass1 /tmp/lisp_sd_host.c
python3 ../gen_layout_id.py /tmp/lisp_host_pass1 nm ../lisp_sd.c generate /tmp/layout_id.h
gcc -O2 -fno-builtin -no-pie $PIN -o /tmp/lisp_host /tmp/lisp_sd_host.c
python3 ../gen_layout_id.py /tmp/lisp_host nm ../lisp_sd.c verify /tmp/layout_id.h
rm -f /tmp/lisp_host_pass1
echo "host build OK"
