#!/bin/sh
# Tang Primer 25K (GW5A-25A) 向けに合成し、SRAM 転送用イメージ
# lcd_text.bin を作る。fs2bin.py は ~/workspace/tang/top.bin へ
# 固定で書くので、最後にコピーする。
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"

python3 gen_assets.py > /dev/null

# yosys が失敗すると古い .json が残って後段が掴む事故があるので先に消す
rm -f lcd_text.json lcd_text_pnr.json lcd_text.fs lcd_text.bin

yosys -p 'read_verilog lcd_text_top.v ili9341_text.v scr_parser.v uart.v font_rom.v splash_rom.v; synth_gowin -top top -json lcd_text.json'
test -s lcd_text.json

nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=lcd_text.cst --json lcd_text.json --write lcd_text_pnr.json \
    > nextpnr.log 2>&1
grep -E "Device utilisation|LUT4|DFF|BSRAM|Max frequency" nextpnr.log | head -20 || true

gowin_pack -d GW5A-25A -o lcd_text.fs lcd_text_pnr.json

python3 ~/workspace/tang/fs2bin.py lcd_text.fs
cp ~/workspace/tang/top.bin lcd_text.bin
md5sum lcd_text.bin
