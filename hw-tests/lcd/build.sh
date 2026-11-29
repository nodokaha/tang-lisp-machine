#!/bin/sh
# Tang Primer 25K (GW5A-25A) 向けに合成し、SRAM 転送用イメージ lcd.bin を作る。
# fs2bin.py は ~/workspace/tang/top.bin へ固定で書くので、最後にコピーする。
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"

# yosys が失敗すると古い .json が残って後段が掴む事故があるので先に消す
rm -f lcd.json lcd_pnr.json lcd.fs lcd.bin

yosys -p 'read_verilog lcd_top.v ili9341.v; synth_gowin -top top -json lcd.json'
test -s lcd.json

nextpnr-himbaechel --device GW5A-LV25MG121NC1 --vopt family=GW5A-25A \
    --vopt cst=lcd.cst --json lcd.json --write lcd_pnr.json

gowin_pack -d GW5A-25A -o lcd.fs lcd_pnr.json

python3 ~/workspace/tang/fs2bin.py lcd.fs
cp ~/workspace/tang/top.bin lcd.bin
md5sum lcd.bin
