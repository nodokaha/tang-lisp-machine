#!/bin/sh
# ピン配置スキャナ (lcd_scan_top) を合成し lcd_scan.bin を作る。
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"

rm -f lcd_scan.json lcd_scan_pnr.json lcd_scan.fs lcd_scan.bin

yosys -p 'read_verilog lcd_scan_top.v ili9341.v; synth_gowin -top top -json lcd_scan.json'
test -s lcd_scan.json

nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=lcd_scan.cst --json lcd_scan.json --write lcd_scan_pnr.json

gowin_pack -d GW5A-25A -o lcd_scan.fs lcd_scan_pnr.json

python3 ~/workspace/tang/fs2bin.py lcd_scan.fs
cp ~/workspace/tang/top.bin lcd_scan.bin
md5sum lcd_scan.bin
