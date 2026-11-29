#!/bin/sh
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"
rm -f scan2.json scan2_pnr.json scan2.fs scan2.bin
yosys -q -p 'read_verilog uart.v sdram_ctrl.v printer_scan2.v scan2_top.v; synth_gowin -top scan2_top -json scan2.json'
nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=sdram.cst --vopt i2c_as_gpio --vopt sspi_as_gpio --json scan2.json --write scan2_pnr.json \
    --report scan2_pnr_report.json
gowin_pack -d GW5A-25A --cpu_as_gpio --mspi_as_gpio --sspi_as_gpio --i2c_as_gpio --ready_as_gpio --done_as_gpio --reconfign_as_gpio -o scan2.fs scan2_pnr.json
python3 ../../fs2bin.py scan2.fs
cp ../../top.bin scan2.bin
md5sum scan2.bin
