#!/bin/sh
# Verilator シミュレーション: 初期化列・スプラッシュ描画・
# UART フレーム描画がゴールデンと一致するか検証する。
set -e
cd "$(dirname "$0")"
export PATH="$HOME/workspace/oss-cad/oss-cad-suite/bin:$PATH"
python3 gen_assets.py > /dev/null
rm -rf obj_dir
verilator --cc lcd_text_top.v ili9341_text.v scr_parser.v uart.v \
    font_rom.v splash_rom.v \
    --top-module top --exe tb_text.cpp \
    -GCYCLES_PER_MS=2 -GUART_DIV=20 -o text_tb -Mdir obj_dir -Wno-fatal
make -s -C obj_dir -f Vtop.mk
./obj_dir/text_tb
