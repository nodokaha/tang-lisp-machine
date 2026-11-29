#!/bin/sh
# Build scan.bin (address-aliasing scanner, SRAM-loadable).
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"
rm -f scan.json scan_pnr.json scan.fs scan.bin
yosys -q -p 'read_verilog uart.v sdram_ctrl.v printer_scan.v scan_top.v; synth_gowin -top scan_top -json scan.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=sdram.cst --vopt i2c_as_gpio --vopt sspi_as_gpio --json scan.json --write scan_pnr.json \
    --report scan_pnr_report.json
gowin_pack -d GW5A-25A --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio -o scan.fs scan_pnr.json
python3 ../../fs2bin.py scan.fs
cp ../../top.bin scan.bin
md5sum scan.bin
