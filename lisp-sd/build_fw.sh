#!/bin/sh
# PROG44 two-pass firmware build.
#
# Pass 1 links with a placeholder LAYOUT_ID; gen_layout_id.py then
# computes the real layout fingerprint from the pass-1 binary's
# symbol table (the heap regions are pinned by link.ld, so their
# addresses cannot move between passes); pass 2 relinks with the
# real fingerprint and the script verifies it matches.
#
# Then the usual flow: objcopy, byte lanes, yosys / nextpnr /
# gowin_pack (with the dual-purpose-pin release flags that are
# standing policy for every Tang build), fs2bin (SRAM image) and
# fs2flash (config-flash image).
set -e
cd "$(dirname "$0")"
export PATH=~/workspace/oss-cad/oss-cad-suite/bin:$PATH
GCC="riscv64-unknown-elf-gcc -march=rv32i -mabi=ilp32 -Os -fno-builtin -nostdlib -T link.ld"
NM=riscv64-unknown-elf-nm

echo '#define LAYOUT_ID 0u' > layout_id.h
$GCC crt0.S lisp_sd.c -o fw_pass1.elf
python3 gen_layout_id.py fw_pass1.elf $NM lisp_sd.c generate layout_id.h
$GCC crt0.S lisp_sd.c -o fw.elf
python3 gen_layout_id.py fw.elf $NM lisp_sd.c verify layout_id.h
rm -f fw_pass1.elf

riscv64-unknown-elf-objcopy -O binary fw.elf fw.bin
riscv64-unknown-elf-size fw.elf
python3 split_lanes.py

yosys -p 'read_verilog -DPICORV32_REGS=picorv32_regs_ff picorv32.v regs_ff.v soc.v; synth_gowin -top top -json soc.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
  --vopt cst=tang_sd.cst --vopt i2c_as_gpio --vopt sspi_as_gpio \
  --json soc.json --write soc_pnr.json
gowin_pack -d GW5A-25A \
  --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio \
  --ready_as_gpio --done_as_gpio --reconfign_as_gpio \
  -o soc.fs soc_pnr.json
python3 ../fs2bin.py soc.fs
cp ../top.bin soc.bin
python3 ../fs2flash.py soc.fs soc_flash.bin
md5sum soc.bin soc_flash.bin
