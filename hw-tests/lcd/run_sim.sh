#!/bin/sh
# Verilator シミュレーション: SPI バイト列が期待どおりか検証する。
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"
rm -rf obj_dir
verilator --cc lcd_top.v ili9341.v --top-module top --exe tb_lcd.cpp \
    -GCYCLES_PER_MS=10 -o lcd_tb -Mdir obj_dir -Wno-fatal
make -s -C obj_dir -f Vtop.mk
./obj_dir/lcd_tb
