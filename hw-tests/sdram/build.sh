#!/bin/sh
# Build sdram.bin (SRAM-loadable, bit-reversed) for Tang Primer 25K.
# Chain: yosys -> nextpnr-himbaechel -> gowin_pack -> fs2bin.py.
# fs2bin.py always writes ~/workspace/tang/top.bin; we copy it here.
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"

# remove stale outputs first (a failed yosys run must not leave a
# plausible-looking old .json/.fs behind)
rm -f sdram.json sdram_pnr.json sdram.fs sdram.bin

yosys -q -p 'read_verilog uart.v sdram_ctrl.v printer.v sdram_top.v; synth_gowin -top sdram_top -json sdram.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=sdram.cst --vopt i2c_as_gpio --vopt sspi_as_gpio --json sdram.json --write sdram_pnr.json \
    --report sdram_pnr_report.json
gowin_pack -d GW5A-25A --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio -o sdram.fs sdram_pnr.json
python3 ../../fs2bin.py sdram.fs
cp ../../top.bin sdram.bin
md5sum sdram.bin
ls -la sdram.bin
